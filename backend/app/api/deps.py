"""Shared FastAPI dependencies for API routers."""

from __future__ import annotations

from fastapi import Depends, HTTPException
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import User
from app.db.session import get_session_factory
from app.llm.connection import REJECTED, configured, fingerprint
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient


def get_db_session_factory() -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency returning the async session maker (overridable in tests)."""
    return get_session_factory()


def get_llm_ledger(
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    settings: Settings = Depends(configured),
) -> LlmBudgetLedger:
    """Return the fail-closed LLM budget ledger bound to the active session factory."""
    return LlmBudgetLedger(session_factory=session_factory, settings=settings)


def get_llm_client(
    settings: Settings = Depends(configured),
    user: User = Depends(get_current_user),
    factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    ledger: LlmBudgetLedger = Depends(get_llm_ledger),
) -> OpenAICompatClient:
    """Return a configured OpenAI-compatible LLM client."""

    async def rejected() -> None:
        # Do not invalidate a new connection saved while the request was in flight.
        async with factory.begin() as session:
            await session.execute(
                update(User)
                .where(User.id == user.id, User.provider_ciphertext == user.provider_ciphertext)
                .values(rejected_provider=fingerprint(settings))
            )
        raise HTTPException(428, REJECTED)

    return OpenAICompatClient(settings=settings, ledger=ledger, on_rejection=rejected)
