import asyncio
import os

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.db import database_url, engine
from app.main import app
from app.seed import seed
from app.worker import heartbeat


def get(path: str) -> httpx.Response:
    async def request() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.get(path)

    return asyncio.run(request())


def test_target(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "invalid")
    monkeypatch.delenv("FORGEPILOT_CONTAINER", raising=False)
    monkeypatch.setenv("FORGEPILOT_MODE", "demo")
    monkeypatch.setenv("FORGEPILOT_REHEARSAL", "1")
    assert database_url().port == 55434
    monkeypatch.setenv("FORGEPILOT_MODE", "production")
    with pytest.raises(RuntimeError):
        database_url()
    monkeypatch.delenv("FORGEPILOT_REHEARSAL")
    url = database_url()
    assert (url.host, url.port, url.database, url.username) == (
        "127.0.0.1",
        55432,
        "forgepilot",
        "forgepilot",
    )
    monkeypatch.setenv("FORGEPILOT_CONTAINER", "1")
    assert database_url().host == "postgres"
    monkeypatch.delenv("FORGEPILOT_PASSWORD")
    with pytest.raises(RuntimeError):
        database_url()


def test_production_seed_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORGEPILOT_MODE", "production")
    with pytest.raises(RuntimeError):
        seed()


def test_database_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def offline() -> None:
        raise OperationalError(None, None, Exception("private detail"))

    monkeypatch.setattr(engine, "connect", offline)
    assert get("/api/health/live").status_code == 200
    response = get("/api/health/ready")
    assert response.status_code == 503
    assert "private detail" not in response.text


@pytest.mark.skipif(os.getenv("FORGEPILOT_MODE") != "demo", reason="isolated demo only")
def test_real_postgres() -> None:
    seed()
    seed()
    heartbeat()
    response = get("/api/health/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "revision": "0014",
        "worker": True,
        "workspace": "示范工厂",
        "roles": ["管理员", "计划员", "查看者"],
    }
