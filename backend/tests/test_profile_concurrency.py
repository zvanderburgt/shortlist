"""Concurrent profile creation and disclosure settings on synthetic accounts."""

import asyncio
import os
import uuid

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import Settings
from app.db.models import CandidateProfile, User
from tests.conftest import _make_client_for_user

PROFILE = "/api/profile"


async def test_stale_or_unversioned_form_cannot_restore_disclosure(test_env):
    factory, owner, _, cfg = test_env
    async with _make_client_for_user(factory, owner, cfg) as client:
        original = (await client.get(PROFILE)).raise_for_status().json()
        limits = {"resume_sources": [], "resume_contact": ""}
        save = await client.put(
            PROFILE, json={"version": original["version"], "preferences": limits}
        )
        assert save.raise_for_status().json()["version"] == original["version"] + 1
        original["preferences"]["target_roles"] = ["Engineer"]
        for form in [
            original,
            {"preferences": original["preferences"]},
            {"preferences": {"resume_sources": None}},
            {"preferences": {"resume_contact": None}},
            {"version": original["version"], "preferences": {"target_roles": ["Engineer"]}},
        ]:
            assert (await client.put(PROFILE, json=form)).status_code == 409
        assert (await client.get(PROFILE)).json() == save.json()

        # A legacy search-only client leaves both disclosure settings untouched.
        saved = await client.put(PROFILE, json={"preferences": {"target_roles": ["Engineer"]}})
        prefs = saved.raise_for_status().json()["preferences"]
        assert prefs["resume_sources"] == [] and prefs["resume_contact"] == ""
        clear = await client.put(
            PROFILE,
            json={
                "version": saved.json()["version"],
                "preferences": {"resume_sources": None, "resume_contact": None},
            },
        )
        prefs = clear.raise_for_status().json()["preferences"]
        assert prefs["resume_sources"] is None and prefs["resume_contact"] is None


async def _check_overlap(factory, owner, cfg):
    async with _make_client_for_user(factory, owner, cfg) as client:
        loads = await asyncio.gather(*(client.get(PROFILE) for _ in range(4)))
        snapshots = [r.raise_for_status().json() for r in loads]
        assert all(snapshot == snapshots[0] for snapshot in snapshots)
        assert snapshots[0]["version"] == 1

        async with factory() as db:
            profiles = await db.scalars(
                select(CandidateProfile).where(CandidateProfile.user_id == owner.id)
            )
            assert str(profiles.one().id) == snapshots[0]["id"]

        saves = await asyncio.gather(
            *(
                client.put(PROFILE, json={"version": 1, "preferences": {"resume_sources": sources}})
                for sources in ([], ["manual"])
            )
        )
        assert sorted(r.status_code for r in saves) == [200, 409]
        saved = next(r.json() for r in saves if r.is_success)
        assert saved["version"] == 2
        assert (await client.get(PROFILE)).json() == saved


@pytest.mark.parametrize("test_env", ["concurrent"], indirect=True)
async def test_profile_creation_and_edit_overlap(test_env):
    factory, owner, _, cfg = test_env
    await _check_overlap(factory, owner, cfg)


async def test_postgres_profile_creation_and_edit_overlap():
    url = os.environ.get("SHORTLIST_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Requires a migrated PostgreSQL test database")
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    owner = User(id=uuid.uuid4(), email=f"profile-{uuid.uuid4()}@example.test")
    try:
        async with factory.begin() as db:
            db.add(owner)
        await asyncio.wait_for(_check_overlap(factory, owner, Settings(_env_file=None)), 20)
    finally:
        async with factory.begin() as db:
            await db.execute(delete(User).where(User.id == owner.id))
        await engine.dispose()
