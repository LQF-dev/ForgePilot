"""Trace two scheduling runs and a blocked decision, entirely in memory."""

from typing import Any

from app.scheduling.demo import example
from app.scheduling.inputs import freeze

from .machine import Command, Machine, Rejected
from .models import Task


def display(task: Task, label: str) -> Task:
    s = task.state
    selected = (
        s.candidate_ids.index(s.selected_candidate_id) + 1 if s.selected_candidate_id else None
    )
    print(
        f"r{task.revision:2}  {task.stage.value:16} {task.status.value:10} {label}  输入 {s.input_id}  成功轮次 {s.generation}  选择 {selected or '—'}"
    )
    return task


def main() -> None:
    machine = Machine()

    def user(t: Task, action: str, **args: Any) -> Task:
        cmd = Command.model_validate(
            dict(task_id=t.id, expected_revision=t.revision, action=action, **args)
        )
        return display(machine.resume(cmd), action)

    def solve(t: Task) -> Task:
        t = user(t, "generate", confirmed=True)
        assert t.state.pending
        t = display(machine.run(t.id, t.revision, t.state.pending.operation_id), "generation_ready")
        for i, cid in enumerate(t.state.candidate_ids, 1):
            c = machine.candidate(t.id, cid)
            print(
                f"    候选 {i} {c.strategies} 完成 {c.metrics.produced} 件，缺口 {c.metrics.gaps}"
            )
        return t

    first = machine.bind(freeze("2027-01", 1, example()))
    task = display(machine.start(input_id=first), "start")
    task = solve(task)
    cid = task.state.candidate_ids[1]
    task = user(task, "select", candidate_id=cid)
    display(machine.restore(task.id), "restore")
    try:
        user(task, "confirm", candidate_id=cid, confirmed=True)
    except Rejected as exc:
        print(f"    已拦截：{exc}。仍为 r{machine.restore(task.id).revision}")
    second = machine.bind(freeze("2027-01", 2, example(250)))
    task = user(task, "adjust_input", input_id=second)
    task = solve(task)
    cid = task.state.candidate_ids[0]
    task = user(task, "select", candidate_id=cid)
    task = user(task, "confirm", candidate_id=cid, confirmed=True)
    user(task, "finish")
    print("演示结束。所有任务和计划引用仅保存在本次进程内。")


if __name__ == "__main__":
    main()
