"""Create the project database only inside this checkout's local cluster."""

from pathlib import Path

from sqlalchemy import create_engine

from app.db import database_url

if __name__ == "__main__":
    url = database_url()
    if url.host != "127.0.0.1":
        raise RuntimeError("Local mode only")
    engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        path = Path(conn.exec_driver_sql("SHOW data_directory").scalar_one())
        if path.resolve() != Path("../.local/pgdata").resolve():
            raise RuntimeError("Refusing a different PostgreSQL cluster")
        if not conn.exec_driver_sql(
            "SELECT 1 FROM pg_database WHERE datname='forgepilot'"
        ).scalar():
            conn.exec_driver_sql("CREATE DATABASE forgepilot")
