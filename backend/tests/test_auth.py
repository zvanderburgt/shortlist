"""Unit tests for Phase 1 authentication dependencies."""

from __future__ import annotations

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.models import User
from app.db.seed import DEFAULT_USER_EMAIL, DEFAULT_USER_ID
from app.db.session import get_db
from app.main import create_app


def _make_mock_session_with_user(existing_user: User | None) -> AsyncMock:
    session = AsyncMock(spec=AsyncSession)
    result = MagicMock()
    result.scalar_one_or_none.return_value = existing_user
    session.execute.return_value = result
    session.add = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    return session


async def test_trusted_network_returns_existing_default_user() -> None:
    existing = User(id=DEFAULT_USER_ID, email=DEFAULT_USER_EMAIL, password_hash=None)
    session = _make_mock_session_with_user(existing)
    cfg = Settings(_env_file=None, auth_mode="trusted_network")

    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: cfg

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/me")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(DEFAULT_USER_ID),
        "email": DEFAULT_USER_EMAIL,
        "auth_mode": "trusted_network",
    }
    session.add.assert_not_called()


async def test_trusted_network_seeds_default_user_when_missing() -> None:
    session = _make_mock_session_with_user(None)
    cfg = Settings(_env_file=None, auth_mode="trusted_network")

    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: cfg

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/me")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(DEFAULT_USER_ID),
        "email": DEFAULT_USER_EMAIL,
        "auth_mode": "trusted_network",
    }
    session.add.assert_called_once()
    session.commit.assert_awaited_once()


@pytest.mark.parametrize(
    ("headers", "cookies", "expected_status"),
    [
        ({}, {}, 401),
        ({"X-Shortlist-Passcode": "wrong"}, {}, 401),
        ({"X-Shortlist-Passcode": "secret-pass"}, {}, 200),
        ({}, {"shortlist_passcode": "secret-pass"}, 200),
    ],
)
async def test_passcode_mode_gate(
    headers: dict[str, str],
    cookies: dict[str, str],
    expected_status: int,
) -> None:
    existing = User(id=DEFAULT_USER_ID, email=DEFAULT_USER_EMAIL, password_hash=None)
    session = _make_mock_session_with_user(existing)
    cfg = Settings(_env_file=None, auth_mode="passcode", app_passcode="secret-pass")

    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: cfg

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", cookies=cookies
    ) as client:
        response = await client.get("/api/me", headers=headers)

    assert response.status_code == expected_status


async def test_passcode_mode_without_configured_passcode_returns_503() -> None:
    session = _make_mock_session_with_user(None)
    cfg = Settings(_env_file=None, auth_mode="passcode", app_passcode=None)

    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: cfg

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/me")

    assert response.status_code == 503
