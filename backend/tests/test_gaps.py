from datetime import UTC, datetime, timedelta

from pydantic import HttpUrl
from sqlalchemy import select

from app.db.models import ListingGap, ProfileClaim
from app.jobs.criteria import SOFTWARE
from app.jobs.discovery import store_board
from app.jobs.ranking import rank
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG
from tests.conftest import _make_client_for_user

API = "/api/sources/gaps"


async def test_gap_history_and_current_evidence(test_env):
    factory, owner, other, settings = test_env
    board, second = CATALOG[:2]
    job = ManualJob(
        title="Software Developer",
        company="Pine",
        description="Kotlin AWS",
        url=board.url + "/jobs/1",
    )
    another = job.model_copy(update={"url": HttpUrl(board.url + "/jobs/2"), "description": "AWS"})
    denied = job.model_copy(
        update={"title": "Senior Developer", "url": HttpUrl(board.url + "/jobs/3")}
    )
    async with factory.begin() as db:
        await store_board(db, owner.id, board, {"1": job, "2": another, "3": denied})
        await db.flush()
        await store_board(db, owner.id, second, {"4": job})
        for person, verified in [(owner, False), (other, True)]:
            db.add(
                ProfileClaim(
                    user_id=person.id,
                    claim_text="Cloud tools",
                    category="skill",
                    employer_or_context="Pine",
                    verified_by_user=verified,
                )
            )
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, other, settings) as stranger,
    ):
        profile = {
            "preferences": {"criteria": SOFTWARE.model_dump()},
            "skill_aliases": {"AWS": ["Cloud tools"]},
        }
        assert (await client.put("/api/profile", json=profile)).is_success
        for _ in range(3):
            await rank(factory, owner.id)

        async def report(**kwargs):
            result = await client.get(API, params=kwargs)
            assert result.is_success, result.text
            return result.json()["items"]

        original = await report()
        assert [(x["skill"], x["count"]) for x in original] == [("AWS", 2), ("Kotlin", 1)]
        assert (await stranger.get(API)).json()["items"] == []
        assert await report(still_missing=True) == original
        assert (await client.get("/api/digests")).json()["preview"]["gaps"][0] == {
            "skill": "AWS",
            "count": 2,
        }
        today = datetime.now(UTC).date()
        assert await report(start=today, end=today, limit=1) == original[:1]
        assert not await report(start=today + timedelta(days=1))
        assert (
            await client.get(API, params={"start": "2026-02-02", "end": "2026-02-01"})
        ).status_code == 422
        async with factory.begin() as db:
            claim = await db.scalar(select(ProfileClaim).where(ProfileClaim.user_id == owner.id))
            claim.verified_by_user = True
            for _ in range(3):
                for source in (board, second):
                    await store_board(db, owner.id, source, {})
        profile["preferences"]["criteria"]["gaps"] = [{"name": "AWS", "pattern": "different"}]
        await client.put("/api/profile", json=profile)
        await rank(factory, owner.id)
        assert await report() == original
        assert await report(still_missing=True) == original[1:]
        async with factory.begin() as db:
            (await db.get(ProfileClaim, claim.id)).verified_by_user = False
            await store_board(
                db, owner.id, board, {"1": job.model_copy(update={"description": "different"})}
            )
        await rank(factory, owner.id)
        assert await report(still_missing=True) == await report()
        async with factory() as db:
            rows = list(await db.scalars(select(ListingGap)))
            assert len(rows) == 3 and all(row.pattern != "different" for row in rows)
            assert all(row.first_observed_at <= row.last_observed_at for row in rows)


async def test_counts_are_not_limited_by_examples_or_result_limit(test_env):
    factory, owner, _, settings = test_env
    board = CATALOG[0]
    jobs = {
        str(i): ManualJob(
            title="Developer",
            company="Lake",
            description="AWS Kotlin" if i == 0 else "AWS",
            url=board.url + f"/jobs/{i}",
        )
        for i in range(5)
    }
    async with factory.begin() as db:
        await store_board(db, owner.id, board, jobs)
    async with _make_client_for_user(factory, owner, settings) as client:
        await client.put("/api/profile", json={"preferences": {"criteria": SOFTWARE.model_dump()}})
        await rank(factory, owner.id)
        items = (await client.get(API, params={"limit": 1})).json()["items"]
        assert len(items) == 1 and items[0]["skill"] == "AWS"
        assert items[0]["count"] == 5
        assert len(items[0]["examples"]) == 3


async def test_learning_goals_are_private_and_do_not_change_evidence(test_env):
    factory, owner, other, settings = test_env
    board = CATALOG[0]
    job = ManualJob(title="Developer", company="Lake", description="AWS", url=board.url + "/jobs/1")
    async with factory.begin() as db:
        await store_board(db, owner.id, board, {"1": job})
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, other, settings) as stranger,
    ):
        await client.put("/api/profile", json={"preferences": {"criteria": SOFTWARE.model_dump()}})
        await rank(factory, owner.id)
        goal = {"skill": "aws", "enabled": True}
        path = API + "/goal"
        assert (await stranger.put(path, json=goal)).status_code == 404
        expected = [{"skill": "AWS", "key": "aws"}]
        for _ in range(2):
            assert (await client.put(path, json=goal)).json() == expected
        assert (await stranger.get(API)).json()["goals"] == []
        assert (await client.get("/api/claims")).json() == []
        data = (await client.get(API, params={"still_missing": True})).json()
        assert data["items"][0]["skill"] == "AWS" and data["goals"] == expected
        assert "goals" not in (await client.get("/api/digests")).text
        assert (await client.delete("/api/sources/listings?confirm=all")).is_success
        assert (await client.get(API)).json() == {"goals": expected, "items": []}
        assert (await client.put(path, json={**goal, "enabled": False})).json() == []
        assert (await client.get(API)).json()["goals"] == []
