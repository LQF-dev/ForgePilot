"""Chat proposals are read-only until the owner approves a fixed pair of references."""

import time

from test_navigation import login
from test_reports import confirm
from test_schedule_assistant import ask
from test_task_store import URL, comparison, counts

from app.reports import worker
from app.reports.assistant import offline, resolve

ROOT = "/api/v1/reports"


def endpoint(card):
    return "/api/v1/turns/" + card["id"] + "/report"


def body(card):
    return {
        k: card["report"][k] for k in ("target", "baseline", "format", "provider", "head", "main")
    }


def drain(api, r):
    for _ in range(100):
        job = worker.claim("chat", r["task_id"])
        if job:
            worker.execute(job)
        worker.merge(r["task_id"])
        d = api.get(ROOT + "/chat/runs/" + r["id"]).json()
        if d["status"] != "running":
            return d
        time.sleep(0.1)
    raise AssertionError("Report not completed")


def test_formal_compare_and_follow_up(turn, other_turn):
    a = login(turn)
    old = confirm(a, comparison(a, turn), turn)
    t = comparison(a, turn)
    latest = confirm(a, t, turn, replace=True)
    before = counts(t["id"])
    c = ask(a, turn, "生成2027年1月排程报告，与上一版对比，导出Excel和PDF")
    assert c["report"]["target"] == latest["plan_id"] and c["report"]["baseline"] == old["plan_id"]
    assert c["tool_events"][0]["name"] == "propose_report"
    assert counts(t["id"]) == before
    args = body(c)
    assert login(other_turn).post(endpoint(c), json=args).status_code == 404
    assert a.post(endpoint(c), json={**args, "head": 2}).status_code == 409
    assert a.post(endpoint(c), json={**args, "baseline": args["target"]}).status_code == 409
    r = a.post(endpoint(c), json=args).raise_for_status().json()
    assert not r["independent"] and r["baseline"]["plan_version"] == 1
    assert a.post(endpoint(c), json=args).json()["id"] == r["id"]
    assert a.post(endpoint(c), json={**args, "format": "pdf"}).status_code == 409
    d = drain(a, r)
    assert d["status"] == "completed" and d["analysis"]["comparison"]
    assert a.get(URL + "/" + t["id"]).json()["stage"] == "report_exported"
    for q, action in [
        ("查看报告进度", "inspect"),
        ("下载PDF", "download"),
        ("只重试 PDF", "retry"),
    ]:
        follow = ask(a, turn, q)
        assert follow["report"]["rid"] == r["id"] and follow["report"]["action"] == action
    assert login(other_turn).get(ROOT + "/chat/runs/" + r["id"]).status_code == 404
    assert login(other_turn).get(ROOT + "/chat/runs").json() == []
    assert a.get(ROOT + "/" + r["id"] + "/files/pdf").content.startswith(b"%PDF")
    rerun = ask(a, turn, "导出2027年1月正式报告 Excel")
    assert not rerun["report"]["main"]
    second = a.post(endpoint(rerun), json=body(rerun)).raise_for_status().json()
    assert second["independent"] and drain(a, second)["status"] == "completed"
    assert len(a.get(URL + "/" + t["id"] + "/jobs").json()) == 3
    assert a.get(ROOT).json()["total"] == 1


def test_candidate_keeps_state(turn):
    a = login(turn)
    t = comparison(a, turn)
    before = counts(t["id"])
    c = ask(a, turn, "导出2027年1月候选方案 A 的 Excel 报告")
    assert c["report"]["format"] == "xlsx" and c["report"]["target"].endswith(
        t["state"]["candidate_ids"][0]
    )
    r = a.post(endpoint(c), json=body(c)).raise_for_status().json()
    d = drain(a, r)
    assert d["independent"] and d["status"] == "completed"
    assert [s["step"] for s in d["steps"]] == ["analysis", "xlsx"]
    assert counts(t["id"]) == before and a.get(URL + "/" + t["id"]).json() == t
    assert a.get(ROOT).json()["total"] == 0
    assert a.get(ROOT + "/" + r["id"]).status_code == 404
    assert a.get(ROOT + "/" + r["id"] + "/files/xlsx").content.startswith(b"PK")
    assert not ask(a, turn, "不要生成报告")["report"]
    assert ask(a, turn, "查看报告进度")["report"]["rid"] == r["id"]


def test_unresolved_and_guards(turn):
    a = login(turn)
    c = ask(a, turn, "生成2027年1月排程报告，和上一版比较，用AI分析摘要")
    assert not c["report"]["target"] and c["report"]["provider"] == "deepseek"
    assert len(a.get(ROOT + "/chat/runs").json()) == 0
    q = "2027年1月 v2 与 v1 对比报告"
    options = [
        {"month": "2027-01", "version": i, "key": str(i), "current": i == 3, "task_id": str(i)}
        for i in (1, 2, 3)
    ]
    target, base = resolve(options, q, offline(q), None)
    assert target["version"] == 2 and base["version"] == 1


def test_tool_output_is_only_a_proposal(turn, monkeypatch):
    import json

    from app import providers

    monkeypatch.setattr(providers, "models", lambda: {"deepseek": "test-model", "demo": "demo"})
    monkeypatch.setattr("app.chat.models", providers.models)

    def model(*args, **kwargs):
        assert kwargs["reporting"] and len(args[2]) == 1
        args[4].calls[0] = {
            "name": "propose_report",
            "args": json.dumps({"action": "create", "source": "formal", "format": "pdf"}),
        }
        return iter([])

    monkeypatch.setattr(providers, "request_stream", model)
    a = login(turn)
    c = ask(a, turn, "做一份报告", provider="deepseek")
    assert c["report"]["format"] == "pdf" and not c["report"]["rid"]
    assert a.get(ROOT + "/chat/runs").json() == []
    assert ask(a, turn, "查看排程进度")["report"] is None


def test_missing_previous_and_single_baseline():
    options = [
        {"month": "2027-01", "version": i, "key": str(i), "current": i == 3, "task_id": str(i)}
        for i in (1, 2, 3)
    ]
    for q in ["做一月份报告，和 v1 对比", "生成2027年1月报告，以v1为基准对比v3"]:
        target, base = resolve(options, q, offline(q), None)
        assert target["version"] == 3 and base["version"] == 1
    q = "生成2027年1月报告，和上一版比较"
    assert resolve(options[2:], q, offline(q), None)[1] is None


def test_retry_independent_from_chat(turn, monkeypatch):
    from contextlib import contextmanager

    from sqlalchemy import text

    from app.planning.jobs import transaction
    from app.planning.store import Store
    from app.reports import chat
    from app.reports.jobs import download

    a = login(turn)
    t = comparison(a, turn)
    card = ask(a, turn, "导出2027年1月候选方案 A 的 Excel 和 PDF 报告")
    with transaction() as conn:

        @contextmanager
        def isolated():
            with conn.begin_nested():
                yield conn

        @contextmanager
        def session(request, *, write):
            with conn.begin_nested():
                yield Store(conn, str(turn), write=write)

        monkeypatch.setattr(worker, "transaction", isolated)
        monkeypatch.setattr(chat, "session", session)
        result = a.post(endpoint(card), json=body(card)).raise_for_status().json()
        rid = result["id"]
        for _ in range(2):
            assert worker.execute(worker.claim("local", t["id"]))
        store = Store(conn, str(turn))
        original = download(store, rid, "xlsx")
        for _ in range(3):
            j = worker.claim("local", t["id"])
            assert j["step"] == "pdf" and worker.settle(j)
            conn.execute(
                text("UPDATE report_job SET available_at=now() WHERE report_id=:r AND step='pdf'"),
                {"r": rid},
            )
        failed = chat.state(store, rid)
        assert failed["status"] == "failed"
        path = endpoint(card) + "/" + rid + "/retry"
        args = {"format": "pdf", "attempts": failed["attempts"], "revision": failed["revision"]}
        assert a.post(path, json=args).raise_for_status().json()["status"] == "running"
        job = worker.claim("retry", t["id"])
        assert job["step"] == "pdf" and worker.execute(job)
        assert download(store, rid, "xlsx") == original
        assert chat.state(store, rid)["status"] == "completed"
        assert not worker.merge(t["id"])
