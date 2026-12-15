"""Idempotent database seeding helpers for Phase 1."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User

DEFAULT_USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
DEFAULT_USER_EMAIL = "default@local"


async def ensure_default_user(
    session: AsyncSession,
    email: str = DEFAULT_USER_EMAIL,
) -> User:
    """Return the default local user, creating it idempotently if absent."""
    result = await session.execute(select(User).where(User.email == email))
    existing = result.scalar_one_or_none()
    if existing is not None:
        return existing

    user = User(
        id=DEFAULT_USER_ID if email == DEFAULT_USER_EMAIL else uuid.uuid4(),
        email=email,
        password_hash=None,
    )
    session.add(user)
    try:
        await session.commit()
        await session.refresh(user)
        return user
    except IntegrityError:
        await session.rollback()
        retry = await session.execute(select(User).where(User.email == email))
        return retry.scalar_one()
