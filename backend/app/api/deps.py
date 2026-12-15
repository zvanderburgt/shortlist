"""Shared FastAPI dependencies for API routers."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db.session import get_session_factory
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient


def get_db_session_factory() -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency returning the async session maker (overridable in tests)."""
    return get_session_factory()


def get_llm_ledger(
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    settings: Settings = Depends(get_settings),
) -> LlmBudgetLedger:
    """Return the fail-closed LLM budget ledger bound to the active session factory."""
    return LlmBudgetLedger(session_factory=session_factory, settings=settings)


def get_llm_client(
    settings: Settings = Depends(get_settings),
    ledger: LlmBudgetLedger = Depends(get_llm_ledger),
) -> OpenAICompatClient:
    """Return a configured OpenAI-compatible LLM client."""
    return OpenAICompatClient(settings=settings, ledger=ledger)
