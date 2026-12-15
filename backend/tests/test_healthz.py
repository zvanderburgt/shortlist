"""Unit tests for GET /api/healthz."""

from __future__ import annotations

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.config import Settings, get_settings
from app.db.session import get_db
from app.main import create_app


async def test_healthz_ok_with_healthy_db() -> None:
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = AsyncMock()
    cfg = Settings(_env_file=None, auth_mode="trusted_network")

    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: cfg

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/healthz")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert body["auth_mode"] == "trusted_network"
    assert body["database"] == "ok"
    assert "timestamp" in body
    session.execute.assert_awaited_once()


async def test_healthz_degraded_when_db_fails() -> None:
    session = AsyncMock(spec=AsyncSession)
    session.execute.side_effect = RuntimeError("connection refused")
    cfg = Settings(_env_file=None, auth_mode="trusted_network")

    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: cfg

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/healthz")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["version"] == __version__
    assert body["database"] == "error"
