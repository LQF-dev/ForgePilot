import os

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext

from app.db import engine, verify_target
from app.seed import seed


def current_revision() -> str:
    with engine.connect() as conn:
        verify_target(conn)
        return MigrationContext.configure(conn).get_current_revision() or "base"


if __name__ == "__main__":
    before = current_revision()
    print(f"ForgePilot database: {engine.url.host}:{engine.url.port}/{engine.url.database}")
    command.upgrade(Config("alembic.ini"), "head")
    after = current_revision()
    if before == after:
        print(f"Alembic: {after} (head) - already up to date.")
    else:
        print(f"Alembic: upgraded {before} -> {after} (head).")
    if os.getenv("FORGEPILOT_MODE") == "demo":
        seed()
        print("Demo data initialized or already present.")
    print("ForgePilot database ready.")
