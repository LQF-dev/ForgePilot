"""Short database transactions bracket generation. Never hold a lock across HTTP."""

import logging
import time
from typing import Any
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy import text

from app.db import engine, verify_target
from app.events import emit
from app.inputs.drafts import card
from app.navigation import AwaitPage
from app.providers import stream


# 只有10条历史记录 会不会太少了？TODO
def claim() -> tuple[UUID, str, str, list[dict[str, str]], dict[str, Any] | None] | None:
    with engine.begin() as conn:
        verify_target(conn)
        stale = conn.execute(
            text("""UPDATE chat_turn SET status='failed',error='生成中断，请重新提问'
          WHERE status='streaming' AND updated_at<now()-interval '4 minutes' RETURNING id,error""")
        )
        for expired in stale:
            emit(conn, expired.id, "turn.done", {"status": "failed", "error": expired.error})
        row = conn.execute(
            text("""SELECT * FROM chat_turn WHERE status='queued'
           ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1""")
        ).first()
        if not row:
            return None
        conn.execute(text("UPDATE chat_turn SET status='streaming' WHERE id=:t"), {"t": row.id})
        emit(conn, row.id, "status", {"status": "streaming"})
        history = conn.execute(
            text("""SELECT question,answer FROM chat_turn WHERE conversation_id=:c
           AND status='completed' ORDER BY created_at DESC LIMIT 10"""),
            {"c": row.conversation_id},
        )
        messages = [{"role": "user", "content": row.question}]
        remaining = 16000 - len(row.question)
        for previous in history:
            remaining -= len(previous.question) + len(previous.answer)
            if remaining < 0:
                break
            messages[:0] = [
                {"role": "user", "content": previous.question},
                {"role": "assistant", "content": previous.answer},
            ]
        return row.id, row.provider, row.model, messages, row.page_context


def run_one() -> bool:
    job = claim()
    if not job:
        return False
    tid, provider, model, messages, context = job
    usage: dict[str, int] = {}
    error = None
    size = 0
    start = time.monotonic()
    try:
        for delta in stream(provider, model, messages, usage, tid, context):
            size += len(delta)
            if size > 32000:
                raise OverflowError
            with engine.begin() as conn:
                changed = conn.execute(
                    text("""UPDATE chat_turn SET answer=answer||:delta,
                  first_ms=coalesce(first_ms,cast(extract(epoch from (now()-created_at))*1000 as int))
                  WHERE id=:t AND status='streaming'"""),
                    {"delta": delta, "t": tid},
                )
                if not changed.rowcount:
                    return True
                emit(conn, tid, "delta", {"text": delta})
        if not size:
            error = "模型没有返回可显示的内容"
    except AwaitPage:
        return True
    except HTTPException:
        error = "工具授权或资源检查未通过，请刷新权限后重新发起"
    except ValueError:
        error = "工具参数或模型响应无效，请核对月份、编号和日期后重试"
    except httpx.HTTPStatusError as exc:
        error = f"模型服务返回 HTTP {exc.response.status_code}，请检查密钥、模型或额度"
    except OverflowError:
        error = "输出达到上限或被服务商截断"
    except (TimeoutError, httpx.TimeoutException):
        error = "模型响应超时"
    except (httpx.HTTPError, KeyError, TypeError, AttributeError):
        error = "模型连接或响应异常，请检查配置后重试"
    status = "failed" if error else "completed"
    with engine.begin() as conn:
        row = conn.execute(
            text("""UPDATE chat_turn SET status=:s,error=:error,tokens=:tokens
          WHERE id=:t AND status='streaming' RETURNING first_ms,schedule,report"""),
            {"t": tid, "s": status, "error": error, "tokens": usage.get("total")},
        ).first()
        if row:
            emit(
                conn,
                tid,
                "turn.done",
                {
                    "status": status,
                    "error": error,
                    "tokens": usage.get("total"),
                    "first_ms": row.first_ms,
                    "report": row.report if status == "completed" else None,
                    "schedule": row.schedule if status == "completed" else None,
                    "draft": card(conn, tid) if status == "completed" else None,
                },
            )
            logging.getLogger(__name__).info(
                "trace_id=%s turn=%s provider=%s status=%s seconds=%.2f",
                tid,
                tid,
                provider,
                status,
                time.monotonic() - start,
            )
    return True
