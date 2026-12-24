import os

from sqlalchemy import text

from app.db import engine, verify_target
from app.inputs.samples import seed_inputs


def seed() -> None:
    if os.getenv("FORGEPILOT_MODE") != "demo":
        raise RuntimeError("Demo seed disabled outside demo mode")
    with engine.begin() as conn:
        verify_target(conn)
        conn.execute(
            text("INSERT INTO workspace VALUES ('demo', '示范工厂') ON CONFLICT DO NOTHING")
        )
        conn.execute(
            text("""INSERT INTO workspace_role VALUES ('demo', :code, :label)
                             ON CONFLICT DO NOTHING"""),
            [
                {"code": code, "label": label}
                for code, label in [
                    ("viewer", "查看者"),
                    ("planner", "计划员"),
                    ("admin", "管理员"),
                ]
            ],
        )

        for space in conn.execute(
            text("SELECT id FROM workspace WHERE NOT inputs_seeded ORDER BY id")
        ).scalars():
            seed_inputs(conn, space)


if __name__ == "__main__":
    seed()
