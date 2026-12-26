"""Regression for overlapping Experience reads and opportunity checks on PostgreSQL."""

import asyncio
import os
import uuid

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import CandidateProfile, User
from app.jobs import extraction, opportunity, ranking
from app.resume import documents


async def test_opportunity_and_editor_take_locks_in_same_order(monkeypatch):
    url = os.getenv("SHORTLIST_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Requires a migrated PostgreSQL test database")
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    uid = uuid.uuid4()
    config = extraction.DiscoveryScoring(mode="fast", opportunity_review=True)
    locked, reviewing = asyncio.Event(), asyncio.Event()
    owner_lock, current = documents.owner_lock, ranking.current

    async def pause_before_owner(db, owner):
        locked.set()
        await reviewing.wait()
        await owner_lock(db, owner)

    async def before_profile(*args, **kwargs):
        reviewing.set()
        return await current(*args, **kwargs)

    async def workspace():
        async with factory.begin() as db:
            await documents.workspace(db, uid)

    async def review():
        await locked.wait()
        async with factory.begin() as db:
            assert await opportunity.active(db, uid, config, ctx, None) is not None

    try:
        async with factory.begin() as db:
            db.add(
                User(id=uid, email=f"{uid}@test.invalid", matching=config.model_dump(mode="json"))
            )
            await db.flush()
            db.add(CandidateProfile(user_id=uid))
        async with factory() as db:
            ctx = await ranking.context(db, uid)
        monkeypatch.setattr(documents, "owner_lock", pause_before_owner)
        monkeypatch.setattr(ranking, "current", before_profile)
        # Previously, at this barrier the editor held the profile and the worker
        # held the owner. Both transactions must now finish without a retry.
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            group.create_task(workspace())
            group.create_task(review())
    finally:
        async with factory.begin() as db:
            await db.execute(delete(User).where(User.id == uid))
        await engine.dispose()
