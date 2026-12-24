from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_db_session_factory, get_llm_client
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import Base, User
from app.db.session import get_db
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient
from app.main import create_app


@pytest.fixture
async def test_env(
    request,
) -> AsyncIterator[tuple[async_sessionmaker[AsyncSession], User, User, Settings]]:
    # In-memory SQLite shares a connection, so a rollback in one concurrent
    # session can undo another session's transaction. Use separate connections
    # when exercising overlapping worker and foreground requests.
    database = ":memory:"
    if getattr(request, "param", None) == "concurrent":
        database = request.getfixturevalue("tmp_path") / "concurrent.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{database}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    user_a = User(id=uuid.uuid4(), email="alice@local", password_hash=None)
    user_b = User(id=uuid.uuid4(), email="bob@local", password_hash=None)
    async with factory() as session:
        session.add_all([user_a, user_b])
        await session.commit()

    settings = Settings(
        _env_file=None,
        auth_mode="trusted_network",
        llm_base_url="https://opencode.example/inference/go/openai/v1",
        llm_api_key="sk-synthetic-test-key",
        llm_fast_model="gpt-4o-mini",
        llm_max_retries=0,
        max_daily_requests=50,
        max_daily_tokens=100_000,
    )
    try:
        yield factory, user_a, user_b, settings
    finally:
        await engine.dispose()


def _make_client_for_user(
    factory: async_sessionmaker[AsyncSession],
    user: User,
    settings: Settings,
) -> httpx.AsyncClient:
    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    async def no_sleep(_seconds: float) -> None:
        return None

    ledger = LlmBudgetLedger(factory, settings)
    llm_client = OpenAICompatClient(settings, ledger, sleep_fn=no_sleep)

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_db_session_factory] = lambda: factory
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_llm_client] = lambda: llm_client

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    )


@pytest.fixture
def workspace(test_env, tmp_path):
    factory, user, _, cfg = test_env
    cfg.default_user_email = user.email
    cfg.llm_api_key = ""
    cfg.max_daily_requests = 0
    cfg.provider_key_dir = tmp_path
    cfg.app_master_key = ""

    async def db():
        async with factory() as session:
            yield session

    def new():
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: cfg
        app.dependency_overrides[get_db_session_factory] = lambda: factory
        app.dependency_overrides[get_db] = db
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    return new, cfg
