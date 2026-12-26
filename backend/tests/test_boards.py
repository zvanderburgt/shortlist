import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
import respx
from sqlalchemy import select

from app import worker
from app.db.models import DiscoveryRun, Listing
from app.jobs.boards import BoardError, Boards, parse, public_client
from app.jobs.discovery import check_sources, selected, store_board, utc
from app.jobs.sources import Board, Preferences
from tests.conftest import _make_client_for_user

GH = Board(name="Example", url="https://job-boards.greenhouse.io/example")
LEVER = Board(name="Shop", url="https://jobs.lever.co/shop")
ASHBY = Board(name="Firm", url="https://jobs.ashbyhq.com/firm")
WORKABLE = Board(name="Studio", url="https://apply.workable.com/studio")
ROW = {
    "id": 7,
    "title": "Welder",
    "location": {"name": "Toronto"},
    "content": "&lt;p&gt;Read plans&lt;/p&gt;<script>unsafe</script>",
}
ROOT = "https://boards-api.greenhouse.io"
JOBS = ROOT + "/v1/boards/example/jobs?content=true"


def test_public_contracts():
    jobs, skipped = parse(GH, {"jobs": [ROW, dict(ROW, id=8), {}, dict(ROW, id="../bad")]})
    assert skipped == 2 and len(jobs) == 2
    assert jobs["7"].description == "Read plans"
    assert str(jobs["7"].url) == GH.url + "/jobs/7"
    jobs, _ = parse(
        LEVER,
        [
            {
                "id": "abc",
                "text": "Driver",
                "categories": {"location": "Elmira"},
                "descriptionPlain": "Drive",
                "lists": [{"text": "Qualifications", "content": "<li>G</li>"}],
                "additionalPlain": "Evenings",
                "workplaceType": "on-site",
            }
        ],
    )
    assert jobs["abc"].description == "Drive Qualifications G Evenings"
    assert jobs["abc"].work_mode == "onsite"
    ash = {
        "id": "def",
        "title": "Manager",
        "descriptionPlain": "Lead",
        "workplaceType": "Hybrid",
        "isListed": True,
        "jobUrl": "http://localhost/",
    }
    jobs, _ = parse(ASHBY, {"jobs": [ash, dict(ash, id="hidden", isListed=False)]})
    assert list(jobs) == ["def"] and jobs["def"].work_mode == "hybrid"
    assert str(jobs["def"].url) == ASHBY.url + "/def"
    workable_row = {
        "shortcode": "AB12CD",
        "title": "Backend Engineer",
        "city": "Toronto",
        "state": "Ontario",
        "country": "Canada",
        "telecommuting": True,
        "description": "<p>Build APIs</p><script>bad()</script>",
    }
    jobs, skipped = parse(WORKABLE, {"jobs": [workable_row, {"shortcode": "../bad"}]})
    assert skipped == 1 and list(jobs) == ["AB12CD"]
    assert jobs["AB12CD"].location == "Toronto, Ontario, Canada"
    assert jobs["AB12CD"].description == "Build APIs"
    assert jobs["AB12CD"].work_mode == "remote"
    assert str(jobs["AB12CD"].url) == WORKABLE.url + "/j/AB12CD"
    jobs, _ = parse(WORKABLE, {"jobs": [dict(workable_row, workplaceType="Hybrid")]})
    assert jobs["AB12CD"].work_mode == "hybrid"
    assert selected(
        Preferences(
            followed_only=True,
            followed=[GH, LEVER, ASHBY, WORKABLE],
            disabled=["Greenhouse", "Ashby", "Workable"],
        )
    ) == [LEVER]


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr("app.jobs.boards.check_host", AsyncMock())
    monkeypatch.setattr("app.jobs.boards.asyncio.sleep", AsyncMock())


@pytest.mark.parametrize(
    "status,reason",
    [
        (302, "redirect_blocked"),
        (429, "rate_limited"),
        (500, "http_500"),
        (200, "invalid_response"),
    ],
)
async def test_no_redirect_or_busy_retry(offline, status, reason):
    reader = Boards()
    async with respx.mock() as mock, public_client() as client:
        mock.get(ROOT + "/robots.txt").respond(404)
        route = mock.get(JOBS).respond(
            status, json={}, headers={"Location": "http://127.0.0.1/private", "Retry-After": "900"}
        )
        with pytest.raises(BoardError, match=reason):
            await reader.fetch(client, 1, GH)
        if status == 429:
            with pytest.raises(BoardError, match=reason):
                await reader.fetch(client, 1, GH)
        assert route.call_count == 1 and len(mock.calls) == 2


async def test_robots_and_response_cap(offline, monkeypatch):
    async with respx.mock() as mock, public_client() as client:
        robots = mock.get(ROOT + "/robots.txt").respond(200, text="User-agent: *\nDisallow: /v1/")
        with pytest.raises(BoardError, match="robots_disallowed"):
            await Boards().fetch(client, 1, GH)
        assert len(mock.calls) == 1
        robots.respond(404)
        monkeypatch.setattr("app.jobs.boards.MAX_BYTES", 8)
        mock.get(JOBS).respond(200, text="x" * 9)
        with pytest.raises(BoardError, match="response_too_large"):
            await Boards().fetch(client, 1, GH)


async def test_repeat_sightings_restore_misses_and_keep_provider_only_edits(test_env):
    factory, owner, *_ = test_env
    jobs, _ = parse(GH, {"jobs": [ROW]})
    async with factory.begin() as db:
        await store_board(db, owner.id, GH, jobs)
    async with factory.begin() as db:
        for _ in range(3):
            await store_board(db, owner.id, GH, {})
        assert await db.scalar(select(Listing.misses)) == 3
        await store_board(db, owner.id, GH, jobs)
        assert await db.scalar(select(Listing.misses)) == 0
    expiry = datetime.now(UTC) + timedelta(days=2)
    original = jobs["7"]
    for field, value in (
        ("source_metadata", {"confirm_location": True}),
        ("expires_at", expiry),
        ("description_blocks", "Read\nplans"),
    ):
        jobs["7"] = jobs["7"].model_copy(update={field: value})
        async with factory.begin() as db:
            await store_board(db, owner.id, GH, jobs)
            item = await db.scalar(select(Listing))
            assert item.posting == original.model_dump(mode="json", exclude_none=True)
            saved = getattr(item, field)
            assert (utc(saved) if field == "expires_at" else saved) == value


async def test_worker_jobs_share_cooldowns_and_only_reuse_live_snapshots(
    test_env, offline, monkeypatch
):
    factory, owner, _, settings = test_env
    monkeypatch.setattr(worker, "get_session_factory", lambda: factory)
    ctx = {}
    await worker.startup(ctx)
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        prefs = Preferences(followed_only=True, followed=[GH])
        assert (await client.put("/api/sources", json=prefs.model_dump())).is_success
        robots = mock.get(ROOT + "/robots.txt").respond(404)
        gh = mock.get(JOBS).respond(200, json={"jobs": [ROW]}, headers={"ETag": "v1"})

        async def scan():
            uid = (await client.post("/api/sources/runs")).json()["id"]
            await check_sources({**ctx, "job_id": uid}, uid)
            async with factory() as db:
                run = await db.get(DiscoveryRun, uuid.UUID(uid))
                return run.report["results"][0]

        assert (await scan())["new"] == 1
        gh.respond(304)
        assert (await scan())["seen"] == 1
        assert gh.calls.last.request.headers["if-none-match"] == "v1"
        assert (await client.delete("/api/sources/listings?confirm=all")).is_success
        gh.respond(200, json={"jobs": [ROW]}, headers={"ETag": "v1"})
        assert (await scan())["new"] == 1
        assert "if-none-match" not in gh.calls.last.request.headers
        gh.respond(429, headers={"Retry-After": "900"})
        assert (await scan())["error"] == "rate_limited"
        assert (await scan())["error"] == "rate_limited"
        assert gh.call_count == 4 and robots.call_count == 1


async def test_partial_run_and_inbox(test_env, offline):
    factory, owner, other, settings = test_env
    ctx = {"factory": factory}
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, other, settings) as second,
        respx.mock() as mock,
    ):
        prefs = Preferences(followed_only=True, followed=[GH, LEVER])
        assert (await client.put("/api/sources", json=prefs.model_dump())).is_success
        mock.get(ROOT + "/robots.txt").respond(200, text="User-agent: *\nAllow: /")
        gh = mock.get(JOBS).respond(200, json={"jobs": [ROW]}, headers={"ETag": "v1"})
        mock.get("https://api.lever.co/robots.txt").respond(404)
        mock.get("https://api.lever.co/v0/postings/shop?mode=json").respond(503)
        url = "/api/sources/listings"
        for index in range(3):
            if index == 1:
                gh.respond(304)
            if index == 2:
                gh.respond(200, json={"jobs": [dict(ROW, title="Senior Welder")]})
            uid = (await client.post("/api/sources/runs")).json()["id"]
            await check_sources(ctx, uid)
            if index == 1:
                assert gh.calls.last.request.headers["if-none-match"] == "v1"
            async with factory() as db:
                run = await db.get(DiscoveryRun, uuid.UUID(uid))
                assert run.status == "partial"
                assert run.report["new"] == int(index == 0) and run.report["seen"] == 1
                assert run.report["results"][1]["error"] == "http_503"
        assert not (await second.get(url)).json()["items"]
        assert not (await client.get(url + "?q=Ottawa")).json()["items"]
        data = (await client.get(url + "?q=WELDER+toronto")).json()
        assert len(data["items"]) == 1 and not data["more"]
        assert data["items"][0]["posting"]["title"] == "Senior Welder"
        await client.put("/api/profile", json={"preferences": {"blocked_companies": ["Example"]}})
        scored = await client.post("/api/jobs/manual", json=data["items"][0]["posting"])
        assert scored.status_code == 201
        assert scored.json()["score"]["filter_reason"] == "blocked_company"
        assert not (await client.get(url)).json()["items"]
        assert len((await client.get("/api/jobs")).json()) == 1
