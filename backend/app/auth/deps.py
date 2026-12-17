"""Authentication for the single-owner workspace."""

from __future__ import annotations

import hmac

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.models import User
from app.db.seed import ensure_default_user
from app.db.session import get_db

PASSCODE_COOKIE_NAME = "shortlist_passcode"
PASSCODE_HEADER_NAME = "X-Shortlist-Passcode"


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    """Resolve the active user based on configured AUTH_MODE.

    - trusted_network: Tailscale/localhost-only deployment; auto-seeds and returns default@local.
    - passcode: legacy .env passcode gate.
    - password: Argon2id login with revocable HTTPS sessions.
    """
    if settings.auth_mode == "password":
        request.app.state.sessions.require(request)
        return await ensure_default_user(db, email=settings.default_user_email)

    if settings.auth_mode == "trusted_network":
        return await ensure_default_user(db, email=settings.default_user_email)

    if settings.auth_mode == "passcode":
        expected = settings.app_passcode
        if not expected:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AUTH_MODE=passcode requires APP_PASSCODE to be set.",
            )
        provided = (
            request.headers.get(PASSCODE_HEADER_NAME)
            or request.cookies.get(PASSCODE_COOKIE_NAME)
            or ""
        )
        if not provided or not hmac.compare_digest(provided, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing passcode.",
            )
        return await ensure_default_user(db, email=settings.default_user_email)

    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=f"Unsupported AUTH_MODE: {settings.auth_mode}",
    )
