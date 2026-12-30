"""Offline tests for BYOK Google Jobs (JSearch) ingestion, secrets and expiry."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
import respx
from sqlalchemy import select

from app.db.models import DiscoveryRun, Listing, User
from app.jobs import search as search_api
from app.jobs.boards import BoardError, Boards
from app.jobs.discovery import check_sources, utc
from app.jobs.sources import Board, Preferences, SavedSearch
from tests.conftest import _make_client_for_user

LONG_DESC = (
    "We are hiring a Full-Stack Software Engineer in Ontario to build Python, FastAPI, "
    "PostgreSQL, React and TypeScript services. You will design APIs, write automated tests, "
    "review pull requests, operate Docker deployments, improve query performance, collaborate "
    "with product teams and mentor peers across production systems. " * 2
)


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr("app.jobs.boards.check_host", AsyncMock())
    monkeypatch.setattr("app.jobs.boards.asyncio.sleep", AsyncMock())


async def test_search_key_seal_unseal_and_owner_isolation(test_env):
    factory, owner, other, settings = test_env
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, other, settings) as second,
    ):
        assert (await client.get("/api/sources")).json()["search_key"] is False
        saved = await client.put("/api/sources/search-key", json={"api_key": "secret-rapid-123"})
        assert saved.status_code == 200
        assert saved.json() == {"search_key": True}
        assert "secret-rapid-123" not in saved.text
        assert (await client.get("/api/sources")).json()["search_key"] is True
        assert (await second.get("/api/sources")).json()["search_key"] is False

        async with factory() as db:
            u1 = await db.get(User, owner.id)
            u2 = await db.get(User, other.id)
            assert search_api.unseal(settings, u1) == "secret-rapid-123"
            u2.search_secret = u1.search_secret
            with pytest.raises(ValueError, match="Wrong owner"):
                search_api.unseal(settings, u2)

        cleared = await client.delete("/api/sources/search-key")
        assert cleared.status_code == 200 and cleared.json() == {"search_key": False}
        assert (await client.get("/api/sources")).json()["search_key"] is False


async def test_stale_tabs_cannot_activate_saved_searches(test_env):
    factory, owner, _, settings = test_env
    url = "/api/sources"
    draft = Preferences(searches=[SavedSearch(query="Reporter")]).model_dump()
    key = {"api_key": "example-key", "version": 0}
    async with _make_client_for_user(factory, owner, settings) as client:
        (await client.put(url, json=draft)).raise_for_status()
        assert (await client.put(url + "/search-key", json=key)).status_code == 409
        current = (await client.get(url)).json()
        assert not current["search_key"]
        paused = current["preferences"]
        key["version"] = paused["version"]
        (await client.put(url + "/search-key", json=key)).raise_for_status()
        paused["searches"].append({"query": "Editor"})
        assert (await client.put(url, json=paused)).status_code == 409
        assert (await client.get(url)).json()["preferences"]["searches"] == draft["searches"]


async def test_jsearch_skips_robots_hashes_ids_and_uses_expiry(test_env, offline):
    factory, owner, _, settings = test_env
    ctx = {"factory": factory, "settings": settings}
    saved_search = SavedSearch(query="software developer Toronto", country="ca")
    gh = Board(name="Example", url="https://job-boards.greenhouse.io/example")
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        respx.mock(assert_all_called=False) as mock,
    ):
        assert (
            await client.put("/api/sources/search-key", json={"api_key": "super-secret-key"})
        ).is_success
        prefs = Preferences(version=1, followed_only=True, followed=[gh], searches=[saved_search])
        assert (await client.put("/api/sources", json=prefs.model_dump())).is_success

        # Robots must NEVER be requested for jsearch.p.rapidapi.com.
        robots = mock.get("https://jsearch.p.rapidapi.com/robots.txt").respond(
            200, text="User-agent: *\nDisallow: /"
        )
        jsearch = mock.get(saved_search.url.replace("/search?", "/search-v2?")).respond(
            200,
            json={
                "data": {
                    "jobs": [
                        {
                            "job_id": "opaque+id/with=base64==" + "x" * 200,
                            "job_title": "Full-Stack Developer",
                            "employer_name": "Example",
                            "job_description": LONG_DESC,
                            "job_apply_link": "https://job-boards.greenhouse.io/example/jobs/77",
                            "job_city": "Toronto",
                            "job_state": "ON",
                            "job_country": "CA",
                            "job_is_remote": False,
                            "job_posted_at_datetime_utc": "2026-04-01T12:00:00.000Z",
                            "job_publisher": "LinkedIn",
                            "job_min_salary": 100000,
                            "job_max_salary": 130000,
                            "job_salary_currency": "CAD",
                            "job_salary_period": "YEAR",
                        },
                        {
                            "job_id": "short-snippet",
                            "job_title": "Truncated",
                            "employer_name": "Snippet Co",
                            "job_description": "Too short snippet.",
                            "job_apply_link": "https://example.com/jobs/1",
                        },
                    ]
                }
            },
        )
        mock.get("https://boards-api.greenhouse.io/robots.txt").respond(404)
        mock.get("https://boards-api.greenhouse.io/v1/boards/example/jobs?content=true").respond(
            200,
            json={
                "jobs": [
                    {
                        "id": 77,
                        "title": "Full-Stack Developer",
                        "location": {"name": "Toronto"},
                        "content": LONG_DESC,
                    }
                ]
            },
        )

        run_id = (await client.post("/api/sources/runs")).json()["id"]
        await check_sources(ctx, run_id)

        assert robots.call_count == 0
        assert jsearch.call_count == 1
        sent = jsearch.calls.last.request
        assert sent.url.path == "/search-v2"
        assert sent.headers["x-rapidapi-key"] == "super-secret-key"
        assert "super-secret-key" not in str(sent.url)

        async with factory() as db:
            run = await db.get(DiscoveryRun, uuid.UUID(run_id))
            assert run.status == "completed"
            assert "super-secret-key" not in str(run.report)
            board, search = run.report["results"]
            assert board["origin"] == "followed"
            assert search["origin"] == "search"
            assert search["incomplete"] == 1 and search["skipped"] == 0
            rows = list(await db.scalars(select(Listing)))
            assert len(rows) == 2
            # Grouped into ONE duplicate group via matching canonical_url_hash!
            assert len({r.group_id for r in rows}) == 1
            assert sum(run.report["coverage"].values()) == 1
            js_row = next(r for r in rows if r.board_url == saved_search.url)
            assert len(js_row.external_id) == 40
            assert js_row.source_metadata == {
                "publisher": "LinkedIn",
                "search_query": "software developer Toronto",
            }
            assert js_row.expires_at is not None
            assert utc(js_row.expires_at) > datetime.now(UTC) + timedelta(days=13)

        # Second run returning empty data NEVER ages misses on search slices.
        jsearch.respond(200, json={"data": {"jobs": []}})
        run_id2 = (await client.post("/api/sources/runs")).json()["id"]
        await check_sources(ctx, run_id2)
        async with factory() as db:
            js_row = await db.scalar(select(Listing).where(Listing.board_url == saved_search.url))
            assert js_row.misses == 0

        # Source filter returns Google Jobs cleanly.
        filtered = (await client.get("/api/sources/listings?source=Google+Jobs")).json()
        assert filtered["total"] == 1
        assert filtered["items"][0]["source"] == "Google Jobs"
        assert filtered["items"][0]["links"] == [
            {"source": "Google Jobs", "url": "https://job-boards.greenhouse.io/example/jobs/77"}
        ]


async def test_jsearch_auth_error_never_leaks_key(offline):
    reader = Boards()
    saved_search = SavedSearch(query="python", country="ca")
    async with respx.mock() as mock:
        mock.get(saved_search.url.replace("/search?", "/search-v2?")).respond(
            403, text="Forbidden: bad-secret-xyz"
        )
        with pytest.raises(BoardError) as exc:
            await search_api.fetch_search(reader, saved_search, "bad-secret-xyz")
        assert str(exc.value) == "auth_failed"
        assert "bad-secret-xyz" not in str(exc.value)


@pytest.mark.parametrize("payload", [{"data": []}, {"data": {}}, {"data": {"jobs": None}}])
def test_jsearch_rejects_missing_job_list(payload):
    with pytest.raises(BoardError, match="invalid_response"):
        search_api.parse_search(SavedSearch(query="python"), payload)
