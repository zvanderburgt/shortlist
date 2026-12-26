"""Offline contract tests for Workday, Recruitee, Pinpoint and dynamic workspace filters."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import respx
from sqlalchemy import select

from app.db.models import DiscoveryRun, Listing
from app.jobs import workday
from app.jobs.boards import BoardError, Boards, parse, public_client
from app.jobs.discovery import check_sources
from app.jobs.sources import Board, Preferences
from tests.conftest import _make_client_for_user

WD_HOST = "acme.wd5.myworkdayjobs.com"
WD_BOARD = Board(name="Acme", url=f"https://{WD_HOST}/External?q=software")
WD_CXS = f"https://{WD_HOST}/wday/cxs/acme/External"
RECRUITEE = Board(name="North", url="https://north.recruitee.com")
PINPOINT = Board(name="Pine", url="https://pine.pinpointhq.com")


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr("app.jobs.boards.check_host", AsyncMock())
    monkeypatch.setattr("app.jobs.boards.asyncio.sleep", AsyncMock())


def test_recruitee_and_pinpoint_parsing():
    jobs, skipped = parse(
        RECRUITEE,
        {
            "offers": [
                {
                    "id": 101,
                    "slug": "backend-eng",
                    "title": "Backend Engineer",
                    "description": "<p>Build Python APIs.</p><script>x()</script>",
                    "requirements": "<ul><li>PostgreSQL</li></ul>",
                    "city": "Toronto",
                    "state_name": "Ontario",
                    "country": "Canada",
                    "remote": True,
                    "published_at": "2026-04-01T10:00:00Z",
                    "careers_url": "https://north.recruitee.com/o/backend-eng",
                    "min_salary": 110000,
                    "max_salary": 135000,
                    "currency": "CAD",
                    "salary_period": "yearly",
                },
                {
                    "id": 102,
                    "slug": "../evil",
                    "title": "Bad Link",
                    "description": "No valid same-host link",
                    "careers_url": "https://evil.example.com/phish",
                },
            ]
        },
    )
    assert skipped == 1 and list(jobs) == ["101"]
    job = jobs["101"]
    assert job.description == "Build Python APIs. PostgreSQL"
    assert job.work_mode == "remote"
    assert job.location == "Toronto, Ontario, Canada"
    assert job.salary_min == 110000 and job.salary_currency == "CAD" and job.salary_period == "year"
    assert str(job.url) == "https://north.recruitee.com/o/backend-eng"

    p_jobs, p_skipped = parse(
        PINPOINT,
        {
            "data": [
                {
                    "id": "p-9",
                    "title": "Platform Engineer",
                    "description": "<p>Run services.</p>",
                    "key_responsibilities": "<p>Own reliability.</p>",
                    "skills_knowledge_expertise": "<p>Linux and Docker.</p>",
                    "benefits": "<p>Health plan.</p>",
                    "location": {"name": "Waterloo, ON"},
                    "workplace_type": "hybrid",
                    "created_at": "2026-04-02T00:00:00Z",
                    "deadline_at": "2099-05-01T00:00:00Z",
                    "url": "https://pine.pinpointhq.com/en/postings/p-9",
                    "compensation_minimum": 120000,
                    "compensation_maximum": 140000,
                    "compensation_currency": "CAD",
                    "compensation_frequency": "annually",
                    "compensation_visible": True,
                }
            ]
        },
    )
    assert p_skipped == 0 and list(p_jobs) == ["p-9"]
    p_job = p_jobs["p-9"]
    assert "Own reliability." in p_job.description and "Linux and Docker." in p_job.description
    assert p_job.work_mode == "hybrid"
    assert p_job.expires_at == datetime(2099, 5, 1, 0, 0, tzinfo=UTC)
    assert p_job.salary_min == 120000 and p_job.salary_period == "year"


async def test_workday_limits_repeated_pages_and_429(offline):
    reader = Boards()
    async with respx.mock() as mock, public_client() as client:
        mock.get(f"https://{WD_HOST}/robots.txt").respond(200, text="User-agent: *\nAllow: /")
        jobs_route = mock.post(f"{WD_CXS}/jobs").respond(
            200, json={"total": 101, "jobPostings": []}
        )
        with pytest.raises(BoardError, match="board_too_large"):
            await reader.fetch(client, 1, WD_BOARD)

        # Repeated trailing page stops cleanly; invalid externalPath is skipped.
        row1 = {
            "title": "Engineer",
            "externalPath": "/job/Toronto/Engineer_JR1",
            "locationsText": "Toronto, ON",
        }
        bad = {"title": "Bad", "externalPath": "/admin/../secret"}
        jobs_route.side_effect = [
            respx.MockResponse(200, json={"total": 3, "jobPostings": [row1, bad]}),
            respx.MockResponse(200, json={"total": 3, "jobPostings": [row1]}),
        ]
        detail_route = mock.get(f"{WD_CXS}/job/Toronto/Engineer_JR1").respond(
            200,
            json={
                "jobPostingInfo": {
                    "title": "Software Engineer",
                    "jobDescription": "<p>Build backend systems in Python and SQL.</p>",
                    "startDate": "2026-04-03",
                    "location": "Toronto, ON",
                    "remoteType": "Hybrid",
                    "jobReqId": "JR1",
                    "country": {"alpha2Code": "CA"},
                    "externalUrl": f"https://{WD_HOST}/External/job/Toronto/Engineer_JR1",
                }
            },
        )
        jobs, skipped, tags = await reader.fetch(client, 1, WD_BOARD)
        assert skipped == 1 and tags == {} and list(jobs) == ["Engineer_JR1"]
        assert jobs["Engineer_JR1"].work_mode == "hybrid"
        assert str(jobs["Engineer_JR1"].posted_at) == "2026-04-03"
        assert detail_route.call_count == 1

        # 429 during detail fetch propagates rate_limited.
        jobs_route.side_effect = None
        jobs_route.respond(200, json={"total": 1, "jobPostings": [row1]})
        detail_route.respond(429, headers={"Retry-After": "120"})
        with pytest.raises(BoardError, match="rate_limited"):
            await reader.fetch(client, 1, WD_BOARD)


async def test_workday_only_ages_after_verified_complete_snapshots(test_env, offline):
    factory, owner, _, settings = test_env
    ctx = {"factory": factory}
    rows = [{"externalPath": f"/job/Toronto/Developer_{i}"} for i in range(4)]

    def page(total, items):
        return respx.MockResponse(200, json={"total": total, "jobPostings": items})

    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        prefs = Preferences(followed_only=True, followed=[WD_BOARD])
        assert (await client.put("/api/sources", json=prefs.model_dump())).is_success
        mock.get(f"https://{WD_HOST}/robots.txt").respond(404)
        listing = mock.post(f"{WD_CXS}/jobs")
        for row in rows:
            mock.get(WD_CXS + row["externalPath"]).respond(
                200,
                json={"jobPostingInfo": {"title": "Developer", "jobDescription": "Build APIs"}},
            )

        async def scan(*pages):
            listing.side_effect = list(pages)
            uid = (await client.post("/api/sources/runs")).json()["id"]
            await check_sources(ctx, uid)
            async with factory() as db:
                run = await db.get(DiscoveryRun, uuid.UUID(uid))
                saved = await db.scalars(select(Listing).order_by(Listing.external_id))
                return run, saved.all()

        run, saved = await scan(page(4, rows))
        assert run.status == "completed" and len(saved) == 4
        original = saved[-1].last_seen_at
        for pages in (
            [page(4, rows[:2]), page(4, [])],
            [page(4, rows[:2]), page(4, rows[:2])],
            [page(4, rows[:2]), page(4, rows[1:3])],
            [page(4, rows[:2]), page(4, rows[2:3]), page(4, [])],
            [page(3, rows[:2]), page(4, rows[2:3])],
        ):
            previous = saved[0].last_seen_at
            run, saved = await scan(*pages)
            result = run.report["results"][0]
            assert run.status == "partial" and result["skipped"] > 0
            assert result["expired"] == 0 and saved[0].last_seen_at > previous
            assert saved[-1].last_seen_at == original and saved[-1].misses == 0
        for misses in range(1, 4):
            run, saved = await scan(page(3, rows[:3]))
            assert run.status == "completed" and saved[-1].misses == misses
            assert run.report["results"][0]["expired"] == int(misses == 3)


@pytest.mark.parametrize("fail_resume", [False, True])
async def test_workday_known_skip_continuation_and_workspace_filters(
    test_env, offline, monkeypatch, fail_resume
):
    factory, owner, _, settings = test_env
    ctx = {"factory": factory}
    rows = [
        {
            "title": f"Dev {i}",
            "externalPath": f"/job/Toronto/Dev_{i}",
            "locationsText": "Toronto, ON",
        }
        for i in (1, 2)
    ]
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        prefs = Preferences(
            followed_only=True, followed=[WD_BOARD, RECRUITEE, PINPOINT]
        )
        assert (await client.put("/api/sources", json=prefs.model_dump())).is_success

        mock.get(f"https://{WD_HOST}/robots.txt").respond(404)
        wd_list = mock.post(f"{WD_CXS}/jobs").respond(
            200, json={"total": 2, "jobPostings": rows}
        )
        d1 = mock.get(f"{WD_CXS}/job/Toronto/Dev_1").respond(
            200,
            json={
                "jobPostingInfo": {
                    "title": "Dev 1",
                    "jobDescription": "Full backend role working on Python APIs.",
                    "startDate": "2026-04-01",
                    "location": "Toronto, ON",
                }
            },
        )
        d2 = mock.get(f"{WD_CXS}/job/Toronto/Dev_2").respond(
            200,
            json={
                "jobPostingInfo": {
                    "title": "Dev 2",
                    "jobDescription": "Full frontend role working on React and TypeScript.",
                    "startDate": "2026-04-02",
                    "location": "Toronto, ON",
                }
            },
        )
        mock.get("https://north.recruitee.com/robots.txt").respond(404)
        mock.get("https://north.recruitee.com/api/offers/").respond(
            200,
            json={
                "offers": [
                    {
                        "id": 9,
                        "slug": "ops",
                        "title": "Ops Engineer",
                        "description": "Manage Postgres and Linux clusters.",
                        "careers_url": "https://north.recruitee.com/o/ops",
                    }
                ]
            },
        )
        mock.get("https://pine.pinpointhq.com/robots.txt").respond(404)
        mock.get("https://pine.pinpointhq.com/postings.json").respond(
            200,
            json={
                "data": [
                    {
                        "id": "p1",
                        "title": "QA Engineer",
                        "description": "Write automated integration tests.",
                        "url": "https://pine.pinpointhq.com/en/postings/p1",
                    }
                ]
            },
        )

        # Force deadline after 1st detail fetch to verify continuation without a new column.
        clock = iter([0.0, 0.0, 20.0, 0.0, 0.0, 1.0])
        monkeypatch.setattr(workday, "time", SimpleNamespace(monotonic=lambda: next(clock, 0.0)))

        run_id = (await client.post("/api/sources/runs")).json()["id"]
        await check_sources(ctx, run_id)
        async with factory() as db:
            run = await db.get(DiscoveryRun, uuid.UUID(run_id))
            assert run.status == "queued"
            stored = list(
                await db.scalars(
                    select(Listing.external_id).where(Listing.board_url == WD_BOARD.url)
                )
            )
            assert stored == ["Dev_1"]

        # A failed second slice must still credit Dev_1 to this board.
        if fail_resume:
            d2.respond(500)
        await check_sources(ctx, run_id)
        async with factory() as db:
            run = await db.get(DiscoveryRun, uuid.UUID(run_id))
            assert run.status == ("partial" if fail_resume else "completed")
            assert run.report["results"][0]["new"] == (1 if fail_resume else 2)
            assert sum(row["new"] for row in run.report["results"]) == run.report["new"]
            assert d1.call_count == 1 and d2.call_count == 1
        if fail_resume:
            return

        # Next run: both IDs are known -> zero detail calls!
        run_id2 = (await client.post("/api/sources/runs")).json()["id"]
        await check_sources(ctx, run_id2)
        assert d1.call_count == 1 and d2.call_count == 1 and wd_list.call_count >= 3

        # Workspace SQL source filter works for every dynamic subdomain ATS.
        for source, expected in [("Workday", 2), ("Recruitee", 1), ("Pinpoint", 1)]:
            res = (await client.get(f"/api/sources/listings?source={source}")).json()
            assert res["total"] == expected
            assert all(item["source"] == source for item in res["items"])
