from datetime import UTC, datetime, timedelta

import respx
from pydantic import HttpUrl
from sqlalchemy import update

from app.db.models import DiscoveryRun, Job, Listing
from app.jobs.discovery import store_board
from app.jobs.feeds import FEEDS
from app.jobs.ranking import rank
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG, Board, SavedSearch
from tests.conftest import _make_client_for_user

URL = "/api/sources/coverage"


async def test_local_clerk_coverage_uses_groups_and_linked_outcomes(test_env):
    factory, user, other, settings = test_env
    board = Board(name="Local clinic", url="https://jobs.lever.co/clinic")
    search = SavedSearch(query="private search", country="ca")
    clerk = ManualJob(
        title="Records Clerk",
        company="Hospital",
        location="Toronto",
        work_mode="onsite",
        description="Private intake instructions",
        url="https://hospital.example/jobs/1",
    )
    clinic = clerk.model_copy(
        update={
            "company": "Clinic",
            "url": HttpUrl("https://clinic.example/jobs/1"),
            "work_mode": "hybrid",
        }
    )
    remote = clerk.model_copy(
        update={
            "company": "Office",
            "url": HttpUrl("https://office.example/jobs/2"),
            "work_mode": "remote",
        }
    )
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as mock:
        result = await client.put(
            "/api/profile",
            json={
                "preferences": {
                    "target_roles": ["Records Clerk"],
                    "target_locations": ["Toronto"],
                    "work_modes": ["hybrid", "onsite"],
                }
            },
        )
        assert result.is_success
        for source, jobs in [
            (CATALOG[0], {"a": clerk}),
            (board, {"b": clinic}),
            (FEEDS[0], {"c": remote}),
            (search, {"d": clerk, "e": clinic}),
        ]:
            async with factory.begin() as db:
                await store_board(db, user.id, source, jobs)
        assert (await client.get(URL)).json()["sources"]["all"]["unassessed"] == 3
        await rank(factory, user.id, settings)
        async with factory.begin() as db:
            for owner, job in [(user, clinic), (other, clerk), (user, None), (other, None)]:
                db.add(
                    Job(
                        user_id=owner.id,
                        title="Clerk",
                        company="Clinic",
                        normalized_company="clinic",
                        description_plain="Private",
                        canonical_url_hash=job.identity() if job else "paste",
                        source_url=str(job.url) if job else None,
                        outcomes={"applied": "2025-01-01"},
                    )
                )
        response = await client.get(URL)
        assert (
            "Private" not in response.text
            and "private" not in response.text
            and "2025-01" not in response.text
        )
        assert response.json()["pasted"] == 1
        sources = response.json()["sources"]
        assert sources["all"] == dict(
            groups=3,
            unassessed=0,
            eligible=2,
            outside=1,
            copies=4,
            modes={"hybrid": 1, "onsite": 1},
            locations=[["Toronto", 2]],
            outcomes={"applied": 1},
        )
        assert sources["search"]["eligible"] == 2 and sources["search"]["outside"] == 1
        assert sources["catalog"]["outside"] == 0 and not sources["catalog"]["outcomes"]
        assert sources["followed"]["outside"] == 1
        assert sources["feed"]["eligible"] == 0
        # An older catalog copy keeps the entire group out of the new-jobs metric.
        async with factory.begin() as db:
            await db.execute(
                update(Listing)
                .where(Listing.external_id == "a")
                .values(first_seen_at=datetime.now(UTC) - timedelta(days=31))
            )
        assert (await client.get(URL)).json()["sources"]["search"]["eligible"] == 1
        assert not mock.calls


async def test_complete_searches_require_reported_assessments(test_env, workspace):
    factory, user, other, _ = test_env
    new, _ = workspace
    now = datetime.now(UTC)
    result = {"source": "Google Jobs", "seen": 5, "skipped": 0, "incomplete": 0}
    empty = {"eligible": 0, "filtered": 5, "unassessed": 0}

    def run(
        coverage=empty, item=result, status="completed", owner=user, finished=now, trigger="manual"
    ):
        return DiscoveryRun(
            user_id=owner.id,
            status=status,
            trigger=trigger,
            queued_at=finished,
            finished_at=finished,
            report={"boards": 1, "results": [item], "coverage": coverage},
        )

    async with new() as client:
        assert (await client.get(URL)).json()["runs"] == dict(complete=0, empty=None, searches=None)
        async with factory.begin() as db:
            db.add_all(
                [
                    run(),
                    run({"eligible": 1, "unassessed": 0}),
                    run(None),
                    run({}),
                    run({"eligible": 0, "unassessed": 1}),
                    run(item=result | {"incomplete": 2}),
                    run(item={"source": "Google Jobs", "seen": 5, "skipped": 0}),
                    run(status="partial"),
                    run(item={"source": "Google Jobs", "error": "failed"}),
                    run(item={"excluded": True}),
                    run(trigger="ranking"),
                    run(owner=other),
                    run(finished=now - timedelta(days=31)),
                ]
            )
        assert (await client.get(URL)).json()["runs"] == dict(complete=2, empty=1, searches=8)
