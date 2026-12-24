from datetime import UTC, datetime, timedelta
from itertools import product

import pytest
from pydantic import ValidationError

from app.planning.machine import Command, Machine, Rejected
from app.planning.models import Failure, Operation, Stage, State, Status, Task
from app.scheduling.demo import example
from app.scheduling.inputs import freeze
from app.scheduling.strategies import STRATEGIES
from app.scheduling.validation import Allocation

NOW = datetime(2027, 1, 1, tzinfo=UTC)


def send(m, t, a, **kw):
    return m.resume(Command(task_id=t.id, expected_revision=t.revision, action=a, **kw))


def run(m, t):
    return m.run(t.id, t.revision, t.state.pending.operation_id)


def ready(m, trial=False):
    ref = m.bind(freeze("2027-01", 1, example()), simulation=trial)
    return run(m, send(m, m.start(input_id=ref), "generate", confirmed=True))


def selected(m, trial=False):
    t = ready(m, trial)
    return send(m, t, "select", candidate_id=t.state.candidate_ids[-1])


def confirm(m, t, **kw):
    return send(
        m,
        t,
        "confirm",
        confirmed=True,
        candidate_id=t.state.selected_candidate_id,
        accept_gap=True,
        **kw,
    )


@pytest.mark.parametrize(("stage", "status"), list(product(Stage, Status)))
def test_cross_product(stage, status):
    # Expected combinations are independent of the implementation's LEGAL map.
    i = list(Stage).index(stage)
    permitted = (
        {"waiting", "running", "failed", "cancelled", "expired"},
        {"waiting", "running", "failed", "cancelled", "expired"},
        {"waiting", "running", "failed", "completed"},
        {"completed"},
    )[i]
    state = {"month": "2027-01", "input_id": "v1", "generation": int(i > 0)}
    if i:
        state["candidate_ids"] = ("c1",)
    if i >= 2:
        state.update(selected_candidate_id="c1", plan_id="p1")
    if i == 3:
        state["report_id"] = "report"
    op = Operation(
        kind=("generate", "regenerate", "export", "export")[i],
        operation_id="job",
        generation=2 if i == 1 else 1,
    )
    if status == Status.RUNNING:
        state["pending"] = op
    if status == Status.FAILED:
        state["last_error"] = Failure(operation=op, code="failed", retryable=True)

    def build():
        return Task(
            id="t", revision=1, updated_at=NOW, stage=stage, status=status, state=State(**state)
        )

    if status.value in permitted:
        assert build().status == status
    else:
        with pytest.raises(ValidationError):
            build()


@pytest.mark.parametrize(
    "patch",
    [
        {"generation": 0},
        {"candidate_ids": ()},
        {"selected_candidate_id": "old"},
        {"plan_id": "fake"},
        {"report_id": "fake"},
        {"schema_version": 2},
        {"input_id": None},
        {"strategies": ("unknown",)},
        {"candidate_ids": ("c1", "c1")},
        {"failed_strategies": ("unknown",)},
        {"pending": Operation(kind="generate", operation_id="x", generation=1)},
    ],
)
def test_corrupt_snapshot(patch):
    t = selected(Machine())
    raw = t.model_dump()
    raw["state"].update(patch)
    with pytest.raises(ValidationError):
        Task.model_validate(raw)


def test_missing_input():
    m = Machine()
    t = m.start()
    assert m.allowed_actions(t.id) == {"update_input", "cancel"}
    with pytest.raises(Rejected):
        send(m, t, "generate", confirmed=True)
    empty = example()
    for r in empty["demand"]:
        r["quantity"] = 0
    t = send(m, t, "update_input", input_id=m.bind(freeze("2027-01", 1, empty)))
    assert "generate" not in m.allowed_actions(t.id)
    t = send(m, t, "update_input", input_id=m.bind(freeze("2027-01", 2, example())))
    assert "generate" in m.allowed_actions(t.id)
    with pytest.raises(Rejected):
        send(m, t, "generate")
    assert m.restore(t.id) == t


def test_demo_flow():
    m = Machine()
    t = selected(m)
    assert t.revision == 4 and t.state.generation == 1
    assert Task.model_validate_json(t.model_dump_json()) == m.restore(t.id) == m.restore(t.id)
    assert m.candidate(t.id, t.state.selected_candidate_id).metrics.gaps["C"] == 100
    ref = m.bind(freeze("2027-01", 2, example(250)))
    with pytest.raises(Rejected):
        confirm(m, t)
    adjusted = send(m, t, "adjust_input", input_id=ref)
    assert adjusted.state.generation == 1 and not adjusted.state.candidate_ids
    with pytest.raises(Rejected):
        m.candidate(t.id, t.state.selected_candidate_id)
    new = run(m, send(m, adjusted, "generate", confirmed=True))
    assert new.state.generation == 2
    cid = new.state.candidate_ids[0]
    new = send(m, new, "select", candidate_id=cid)
    saved = send(m, new, "confirm", confirmed=True, candidate_id=cid)
    assert saved.revision == 9 and saved.state.plan_id and saved.stage == Stage.PLAN_CONFIRMED
    with pytest.raises(Rejected):
        confirm(m, new)
    with pytest.raises(Rejected):
        send(m, saved, "cancel")
    done = send(m, saved, "finish")
    assert not m.allowed_actions(done.id)
    child = m.fork(done.id)
    assert child.parent_id == done.id and not child.state.plan_id and child.revision == 1
    assert m.restore(t.id) == done


@pytest.mark.parametrize(
    ("action", "args"),
    [
        ("confirm", {"confirmed": True}),
        ("confirm", {"candidate_id": "other", "confirmed": True}),
        ("select", {"candidate_id": "other"}),
        ("regenerate", {}),
        ("finish", {}),
        ("retry", {}),
        ("retry_strategy", {"strategy": "balanced"}),
        ("adjust_input", {}),
        ("cancel", {"confirmed": True}),
        ("confirm", {"candidate_id": "selected", "confirmed": True}),
        ("confirm", {"candidate_id": "selected", "accept_gap": True}),
    ],
)
def test_illegal_is_atomic(action, args):
    m = Machine()
    t = selected(m)
    if args.get("candidate_id") == "selected":
        args = {**args, "candidate_id": t.state.selected_candidate_id}
    with pytest.raises(Rejected):
        send(m, t, action, **args)
    assert m.restore(t.id) == t


def test_trial_and_replacement():
    m = Machine()
    trial = selected(m, True)
    with pytest.raises(Rejected):
        confirm(m, trial)
    a, b = selected(m), selected(m)
    saved = confirm(m, a)
    with pytest.raises(Rejected):
        confirm(m, b, accept_replacement=True)
    b = send(m, b, "select", candidate_id=b.state.selected_candidate_id)
    assert b.state.expected_plan_id == saved.state.plan_id
    with pytest.raises(Rejected):
        confirm(m, b)
    assert confirm(m, b, accept_replacement=True).state.plan_id != saved.state.plan_id


def test_retry_cancel_and_late():
    m = Machine()
    t = selected(m)
    running = send(m, t, "regenerate", confirmed=True)
    op = running.state.pending
    assert m.allowed_actions(t.id) == {"cancel"}
    with pytest.raises(Rejected):
        send(m, running, "regenerate", confirmed=True)
    failed = m.operation_failed(t.id, running.revision, op.operation_id, "TIMEOUT")
    assert failed.state.candidate_ids == t.state.candidate_ids
    assert failed.state.last_error.operation == op and not failed.state.pending
    retry = send(m, failed, "retry")
    assert retry.state.pending.attempt == 2 and retry.state.pending.generation == 2
    with pytest.raises(Rejected):
        m.run(t.id, retry.revision, op.operation_id)
    cancelled = send(m, retry, "cancel")
    with pytest.raises(Rejected):
        run(m, retry)
    assert m.restore(t.id) == cancelled and not m.allowed_actions(t.id)


def test_failure_and_dismiss(monkeypatch):
    m = Machine()
    t = selected(m)
    running = send(m, t, "regenerate", confirmed=True)
    failed = m.operation_failed(
        t.id, running.revision, running.state.pending.operation_id, "INVALID", retryable=False
    )
    assert "retry" not in m.allowed_actions(t.id)
    dismissed = send(m, failed, "dismiss_error")
    assert dismissed.state == t.state
    for name in STRATEGIES:
        monkeypatch.setitem(STRATEGIES, name, lambda data: ())
    failed = run(m, send(m, dismissed, "regenerate", confirmed=True))
    assert failed.status == Status.FAILED and failed.state.generation == 1


@pytest.mark.parametrize("name", ["priority_first", "balanced"])
def test_partial_success(monkeypatch, name):
    m = Machine()
    with monkeypatch.context() as p:
        p.setitem(STRATEGIES, name, lambda d: (Allocation(d.days[0], "L1", "C", 1),))
        t = ready(m)
    assert t.state.failed_strategies == (name,)
    result = run(m, send(m, t, "retry_strategy", strategy=name))
    assert not result.state.failed_strategies
    assert result.state.generation == 1 and len(result.state.candidate_ids) == 2
    assert set(t.state.candidate_ids) <= set(result.state.candidate_ids)
    assert {s for c in result.state.candidate_ids for s in m.candidate(t.id, c).strategies} == set(
        STRATEGIES
    )


def test_expire():
    now = NOW
    m = Machine(lambda: now)
    t = selected(m)
    end = NOW + timedelta(days=7)
    with pytest.raises(Rejected):
        m.expire(t.id, t.revision, end)
    now = end
    with pytest.raises(Rejected):
        m.expire(t.id, t.revision, end - timedelta(days=1))
    assert m.expire(t.id, t.revision, end).status == Status.EXPIRED
    assert not m.allowed_actions(t.id)


@pytest.mark.parametrize(
    "args",
    [
        {"action": "generation_ready"},
        {"action": "confirm", "confirmed": "yes"},
        {"action": "select", "plan_id": "forged"},
    ],
)
def test_no_user_callbacks(args):
    with pytest.raises(ValidationError):
        Command(task_id="t", expected_revision=1, **args)


def test_regenerate_and_stale_selection():
    m = Machine()
    old = selected(m)
    new = run(m, send(m, old, "regenerate", confirmed=True))
    assert new.state.generation == 2 and not new.state.selected_candidate_id
    assert not set(old.state.candidate_ids) & set(new.state.candidate_ids)
    with pytest.raises(Rejected):
        send(m, new, "select", candidate_id=old.state.selected_candidate_id)
    with pytest.raises(Rejected, match="先选择"):
        confirm(m, new)
    assert m.restore(old.id) == new


def test_missing_reference():
    m = Machine()
    t = selected(m)
    del m._rows[t.id, t.state.selected_candidate_id]
    assert "confirm" not in m.allowed_actions(t.id)
    with pytest.raises(Rejected, match="引用缺失"):
        confirm(m, t)


def test_cancellation_while_computing(monkeypatch):
    from app.planning import machine

    m = Machine()
    t = send(
        m, m.start(input_id=m.bind(freeze("2027-01", 1, example()))), "generate", confirmed=True
    )
    real = machine.schedule

    def interrupted(*args):
        send(m, t, "cancel")
        return real(*args)

    monkeypatch.setattr(machine, "schedule", interrupted)
    with pytest.raises(Rejected):
        run(m, t)
    assert m.restore(t.id).status == Status.CANCELLED
    assert not m.restore(t.id).state.candidate_ids
