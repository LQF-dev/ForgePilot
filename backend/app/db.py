import os

from sqlalchemy import URL, create_engine
from sqlalchemy.engine import Connection


def database_url() -> URL:
    password = os.environ.get("FORGEPILOT_PASSWORD")
    if not password or len(password) < 20:
        raise RuntimeError("Generate a dedicated FORGEPILOT_PASSWORD first.")
    container = os.getenv("FORGEPILOT_CONTAINER") == "1"
    rehearsal = os.getenv("FORGEPILOT_REHEARSAL") == "1"
    if rehearsal and (container or os.getenv("FORGEPILOT_MODE") != "demo"):
        raise RuntimeError("Release rehearsal requires a local demo")
    return URL.create(
        "postgresql+psycopg",
        username="forgepilot",
        password=password,
        host="postgres" if container else "127.0.0.1",
        port=5432 if container else (55434 if rehearsal else 55432),
        database="forgepilot",
    )


engine = create_engine(database_url(), pool_pre_ping=True, connect_args={"connect_timeout": 3})


def verify_target(conn: Connection) -> None:
    if conn.exec_driver_sql("SELECT current_database(),current_user").one() != (
        "forgepilot",
        "forgepilot",
    ):
        raise RuntimeError("Unexpected PostgreSQL database or role")
    if conn.engine.url.host == "127.0.0.1":
        from pathlib import Path

        expected = Path(__file__).resolve().parents[2] / ".local" / "pgdata"
        actual = Path(conn.exec_driver_sql("SHOW data_directory").scalar_one())
        if actual.resolve() != expected.resolve():
            raise RuntimeError("Refusing another PostgreSQL cluster")
