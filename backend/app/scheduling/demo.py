"""Run with python -m app.scheduling.demo from backend/. No credentials needed."""

from typing import Any

from .engine import schedule
from .inputs import freeze
from .strategies import rebalance
from .validation import Allocation, validate


def example(l1: int = 200) -> dict[str, list[dict[str, Any]]]:
    return {
        "demand": [
            {"code": "A", "quantity": 300},
            {"code": "B", "quantity": 300},
            {"code": "C", "quantity": 200},
        ],
        "capacity": [
            {"code": "L1", "daily_capacity": l1, "products": ["A", "B"]},
            {"code": "L2", "daily_capacity": 150, "products": ["B", "C"]},
        ],
        "calendar": [
            {"work_date": f"2027-01-{d:02}", "is_working": d in (4, 5)} for d in range(1, 32)
        ],
        "priority": [
            {"code": "A", "priority": "medium"},
            {"code": "B", "priority": "high"},
            {"code": "C", "priority": "low"},
        ],
    }


def main() -> None:
    labels = {"demand_first": "需求优先", "priority_first": "优先级优先", "balanced": "均衡生产"}
    for version, limit in enumerate((200, 250), 1):
        data = freeze("2027-01", version, example(limit))
        run = schedule(data)
        print(f"\nv{version}  L1 每天 {limit} 件  总需求 {run.demand} 件  产能 {run.capacity} 件")
        for c in run.candidates:
            print(" + ".join(labels[s] for s in c.strategies))
            for r in c.rows:
                print(f"  {r.day}  {r.line}  {r.product}  {r.quantity:>3} 件")
            m = c.metrics
            print(
                f"  完成 {m.produced} 件  满足率 {m.fulfillment_pct}%  利用率 {m.utilization_pct}%  极差 {m.spread} 件"
            )
            for reason in m.reasons.values():
                print(" ", reason)
    data = freeze("2027-01", 1, example())
    rows = (Allocation(data.days[0], "L1", "A", 200),)
    print("\n单独练习均衡调整，仅取一段明细")
    for title, detail in (("调整前", rows), ("调整后", rebalance(data, rows))):
        metrics = validate(data, detail)
        print(title, list(metrics.daily.values()), "极差", metrics.spread)


if __name__ == "__main__":
    main()
