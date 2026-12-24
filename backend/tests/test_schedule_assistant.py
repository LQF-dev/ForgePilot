import json
from contextlib import nullcontext
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from test_navigation import login
from test_task_store import URL, advance

from app.db import engine
from app.planning.dispatch import run_pending
from app.providers import stream


def ask(api, cid, q, ref=None, provider="demo"):
    path = f"/api/v1/conversations/{cid}/turns"
    with engine.begin() as c:
        c.execute(text("UPDATE chat_turn SET status='completed' WHERE id=:c"), {"c": cid})
        # Commit as streaming so a live development Worker cannot claim the test request.
        with patch("app.chat.engine") as module_engine:
            module_engine.begin.return_value = nullcontext(c)
            sent = api.post(
                path,
                json={"question": q, "provider": provider, "schedule_ref": ref},
                headers={"Idempotency-Key": str(uuid4())},
            )
        assert sent.status_code == 202, sent.text
        tid = sent.json()["id"]
        c.execute(text("UPDATE chat_turn SET status='streaming' WHERE id=:t"), {"t": tid})
    answer = "".join(stream(provider, "test-model", [{"role": "user", "content": q}], {}, tid))
    with engine.begin() as c:
        c.execute(
            text("UPDATE chat_turn SET status='completed',answer=:a WHERE id=:t"),
            {"a": answer, "t": tid},
        )
    return api.get(path).json()[-1]


def decide(api, turn, action="run", rev=None, status=200):
    result = api.post(
        "/api/v1/turns/" + turn["id"] + "/schedule",
        json={
            "action": action,
            "expected_revision": turn["schedule"]["revision"] if rev is None else rev,
        },
    )
    assert result.status_code == status, result.text
    return result.json()


def finish(api, receipt):
    tid = receipt["task_id"]
    run_pending(tid)
    return api.get(URL + "/" + tid).json()


def test_trial_save_and_fork(turn, other_turn):
    api = login(turn)
    card = ask(api, turn, "把2027年1月产品A需求改为350件再试算")
    assert card["schedule"], card["answer"]
    draft = card["draft"]
    assert draft["changes"][0]["before"]["quantity"] == 473
    assert (
        api.post(
            "/api/v1/input-drafts/" + draft["id"] + "/decision",
            json={"action": "confirm", "base_version": 1},
        ).status_code
        == 404
    )
    decide(login(other_turn), card, "trial", status=404)
    first = decide(api, card, "trial")
    assert first == decide(api, card, "trial")
    t = finish(api, first)
    assert t["state"]["simulation"] and t["trial_draft"]["id"] == draft["id"]
    assert t["current_input_id"] == "2027-01-v1"
    assert len(api.get("/api/v1/input-versions/2027-01").json()) == 1
    chosen = advance(api, t, turn, "select", candidate_id=t["state"]["candidate_ids"][0])
    assert "confirm" not in chosen["allowed_actions"]
    decide(api, card, "apply", 3, 409)
    saved = decide(api, card, "apply", 4)
    assert saved == decide(api, card, "apply", 4)
    t = finish(api, saved)
    assert t["revision"] == 7 and t["state"]["input_id"] == "2027-01-v2"
    assert not t["state"]["simulation"] and not t["state"]["selected_candidate_id"]
    assert api.get(URL + "/" + t["id"] + "?revision=3").json()["state"]["simulation"]
    assert ask(api, turn, "选择方案 A")["schedule"]["candidate"] == t["state"]["candidate_ids"][0]
    review = ask(api, turn, "确认正式计划")
    decide(api, review, status=409)
    assert not api.get(URL + "/" + t["id"]).json()["state"]["plan_id"]
    branch = decide(api, ask(api, turn, "从 r7 创建分支"))
    child = api.get(URL + "/" + branch["task_id"]).json()
    assert child["parent_id"] == t["id"] and child["revision"] == 1
    assert not child["state"]["candidate_ids"]


def test_schedule_conflict(turn):
    api = login(turn)
    t = finish(api, decide(api, ask(api, turn, "生成2027年1月生产计划")))
    old = ask(api, turn, "重新生成计划")
    advance(api, t, turn, "select", candidate_id=t["state"]["candidate_ids"][0])
    decide(api, old, status=409)
    assert ask(api, turn, "查看排程", {"id": t["id"], "revision": 3})["schedule"] is None
    new = ask(api, turn, "把L1日产能改为250件并重新排程")
    assert new["schedule"], new["answer"]
    decide(api, new, "discard")
    decide(api, new, "apply", status=409)


def test_schedule_model(turn, monkeypatch):
    from app import providers

    monkeypatch.setattr(providers, "models", lambda: {"deepseek": "test-model"})
    monkeypatch.setattr("app.chat.models", providers.models)

    def model(*args, **kwargs):
        assert kwargs["scheduling"]
        args[4].calls[0] = {"name": "propose_schedule", "args": json.dumps({"action": "trial"})}
        return iter([])

    monkeypatch.setattr(providers, "request_stream", model)
    api = login(turn)
    card = ask(api, turn, "试算2027年1月", provider="deepseek")
    assert card["schedule"]["action"] == "trial"
    assert not api.get(URL).json()


def test_batch_inputs_and_version_race(turn):
    api = login(turn)
    old = ask(api, turn, "试算2027年1月")
    group = ask(
        api,
        turn,
        "2027年1月产品A需求改为350件，L1日产能改为250件，产品A优先级改为高，6日改为开工再试算",
    )
    assert not group["schedule"] and not group["draft"]
    group = ask(api, turn, "把2027年1月产品A需求改为350件再试算")
    assert len(group["draft"]["changes"]) == 1
    saved = decide(api, group, "apply")
    assert saved == decide(api, group, "apply")
    t = finish(api, saved)
    assert t["state"]["input_id"] == "2027-01-v2"
    assert len(api.get("/api/v1/input-versions/2027-01").json()) == 2
    decide(api, old, status=409)
    assert len(api.get(URL).json()) == 1
    assert not ask(api, turn, "不要重新生成计划")["schedule"]


def test_rollback_and_private_fork(turn):
    api = login(turn)
    bad = ask(api, turn, "2027年1月4日改为休息，5日改为休息再试算")
    assert not bad["schedule"] and not bad["draft"]
    assert len(api.get("/api/v1/input-versions/2027-01").json()) == 1
    assert not api.get(URL).json()
    parent = finish(api, decide(api, ask(api, turn, "试算2027年1月")))
    child = decide(api, ask(api, turn, "从 r3 创建分支"))
    t = api.get(URL + "/" + child["task_id"]).json()
    assert t["parent_id"] == parent["id"] and not t["state"]["input_id"]
    synced = finish(api, decide(api, ask(api, turn, "刷新约束并重算")))
    assert synced["state"]["input_id"] == "2027-01-v1"
    assert api.get(URL + "/" + parent["id"]).json()["state"]["simulation"]
