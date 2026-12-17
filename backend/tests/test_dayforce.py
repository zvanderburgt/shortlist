"""Synthetic careers API fixtures. No live board or DNS requests."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from sqlalchemy import select

from app.db.models import Listing
from app.jobs import dayforce
from app.jobs.boards import BoardError, Boards, public_client
from app.jobs.discovery import check_sources, selected, store_board
from app.jobs.ranking import rank
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG, Board, Preferences
from tests.conftest import _make_client_for_user

BASE = "https://jobs.dayforcehcm.com"
BOARD = Board(name="Example", url=BASE + "/en-CA/sample/careers")
SEARCH = BASE + "/api/geo/sample/jobposting/search"
ROW = {
    "jobPostingId": 42,
    "jobReqId": 15,
    "jobTitle": "Developer",
    "jobDescription": "&lt;p&gt;C# &amp; React&lt;/p&gt;<script>hidden()</script>",
    "postingLocations": "[{'isoCountryCode':'ca','city': None}]",
    "postingStartTimestampUTC": "2026-01-01T23:30:00-05:00",
    "postingExpiryTimestampUTC": "2099-01-02T04:30:00Z",
    "hasVirtualLocation": True,
}


@pytest.fixture
def careers(monkeypatch):
    monkeypatch.setattr("app.jobs.boards.check_host", AsyncMock())
    monkeypatch.setattr("app.jobs.boards.asyncio.sleep", AsyncMock())
    with respx.mock(assert_all_called=False) as mock:
        mock.get(BASE + "/robots.txt", name="robots").respond(404)
        mock.get(BOARD.url, name="root").respond(
            200, headers={"Set-Cookie": "visit=board; Path=/", "ETag": "shell"}
        )
        mock.get(BASE + "/api/auth/csrf", name="csrf").respond(200, json={"csrfToken": "abc"})
        mock.post(SEARCH, name="search")
        yield mock


def test_board_identity_and_selection():
    assert BOARD not in selected(Preferences())
    assert not any("dayforcehcm" in b.url for b in CATALOG)
    assert selected(Preferences(followed=[BOARD], followed_only=True)) == [BOARD]
    assert not selected(Preferences(followed=[BOARD], followed_only=True, disabled=["Dayforce"]))
    assert Board(name="Example", url=BOARD.url + "/jobs/42/?ref=test") == BOARD
    for url in [
        BASE + "/en-US/test",
        BASE + "/en-US/../test",
        BASE + "/en-US/test/%2f",
        BASE + "/en-US/test/main/jobs/../42",
        BASE + ".example.org/en-US/test/main",
        BASE + "@example.org/en-US/test/main",
        BASE + "/en-US/" + "a" * 120 + "/" + "b" * 120,
    ]:
        with pytest.raises(ValueError):
            Board(name="Bad", url=url)


def test_location_evidence_and_normalization():
    key, job = dayforce.normalize(BOARD, ROW)
    assert key == "42" and str(job.url) == BOARD.url + "/jobs/42"
    assert job.location == "Canada" and job.work_mode is None and job.canada_eligible is None
    assert job.description == "C# & React"
    assert str(job.posted_at) == "2026-01-02"
    assert job.expires_at == datetime(2099, 1, 2, 4, 30, tzinfo=UTC)
    assert job.source_metadata == {
        "virtual": True,
        "countries": ["CA"],
        "confirm_location": True,
        "requisition_id": "15",
        "evergreen": False,
    }
    ManualJob.model_validate(job.model_dump(mode="json"))
    for raw in ["broken", "[bad()]", "[]" * 20000, [], None, [None]]:
        _, unknown = dayforce.normalize(BOARD, dict(ROW, postingLocations=raw))
        assert unknown.location is None and unknown.source_metadata["confirm_location"]
    _, local = dayforce.normalize(
        BOARD, dict(ROW, postingLocations=[{"city": "Elmira", "isoCountryCode": "CA"}])
    )
    assert local.location == "Elmira" and not local.source_metadata["confirm_location"]


def page(*ids, count=3):
    return httpx.Response(
        200,
        json={
            "jobPostings": [dict(ROW, jobPostingId=i) for i in ids],
            "maxCount": count,
        },
    )


async def test_pagination_and_cookie_isolation(careers):
    careers["search"].mock(side_effect=[page(1, 2), page(3), page(1, 2), page(2)])
    reader = Boards()
    async with public_client() as client:
        jobs, skipped, tags = await reader.fetch(client, 1, BOARD)
        assert list(jobs) == ["1", "2", "3"] and skipped == 0 and tags == {}
        with pytest.raises(BoardError, match="incomplete_pagination"):
            await reader.fetch(client, 2, BOARD)
        assert not client.cookies
    assert all("cookie" not in call.request.headers for call in careers["root"].calls)
    for call, offset in zip(careers["search"].calls, [0, 2, 0, 2], strict=True):
        assert call.request.headers["cookie"] == "visit=board"
        assert call.request.headers["x-csrf-token"] == "abc"
        assert json.loads(call.request.content) == {
            "clientNamespace": "sample",
            "jobBoardCode": "careers",
            "cultureCode": "en-CA",
            "distanceUnit": 0,
            "exactLocationOnly": False,
            "paginationStart": offset,
        }


@pytest.mark.parametrize(
    ("status", "reason", "calls"),
    [
        (403, "http_403", 2),
        (429, "rate_limited", 1),
        (302, "redirect_blocked", 1),
    ],
)
async def test_safe_errors(careers, status, reason, calls):
    careers["search"].respond(status, text="private response")
    async with public_client() as client:
        with pytest.raises(BoardError, match=f"^{reason}$"):
            await Boards().fetch(client, 1, BOARD)
    assert careers["root"].call_count == calls == careers["search"].call_count
    assert all("cookie" not in call.request.headers for call in careers["root"].calls)


async def test_robots_and_csrf(careers):
    careers["robots"].respond(200, text="User-agent: *\nDisallow: /api/geo/")
    async with public_client() as client:
        with pytest.raises(BoardError, match="robots_disallowed"):
            await Boards().fetch(client, 1, BOARD)
        careers["csrf"].respond(200, json={})
        with pytest.raises(BoardError, match="invalid_csrf"):
            await Boards().fetch(client, 1, BOARD)
    assert not careers["search"].called


async def test_partial_snapshots_do_not_age(test_env, careers):
    factory, owner, _, settings = test_env
    ctx = {"factory": factory}
    careers["search"].mock(
        side_effect=[
            page(42, count=1),
            page(1),
            page(),
            page(1),
            page(2, count=2),
            page(1, 1, 2),
            page(None, 1, 2),
            page(count=0),
        ]
    )
    async with _make_client_for_user(factory, owner, settings) as client:
        prefs = Preferences(followed=[BOARD], followed_only=True)
        assert (await client.put("/api/sources", json=prefs.model_dump())).is_success
        for expected in [0, 0, 0, 0, 0, 1]:
            uid = (await client.post("/api/sources/runs")).json()["id"]
            await check_sources(ctx, uid)
            async with factory() as db:
                assert (
                    await db.scalar(select(Listing.misses).where(Listing.external_id == "42"))
                    == expected
                )


async def test_expiry_across_views_and_reopening(test_env):
    factory, owner, _, settings = test_env
    now = datetime.now(UTC)

    async def save(expiry):
        key, job = dayforce.normalize(
            BOARD,
            dict(ROW, postingExpiryTimestampUTC=expiry.isoformat(), postingStartTimestampUTC=None),
        )
        async with factory.begin() as db:
            await store_board(db, owner.id, BOARD, {key: job})
        return (await rank(factory, owner.id))["count"]

    path = "/api/sources/listings"
    async with _make_client_for_user(factory, owner, settings) as client:
        assert await save(now + timedelta(days=1)) == 1
        item = (await client.get(path + "?source=Dayforce")).json()["items"][0]
        assert item["source_metadata"]["confirm_location"]
        assert "source_metadata" not in item["posting"]
        assert await save(now - timedelta(seconds=1)) == 0
        assert not (await client.get(path)).json()["items"]
        assert (await client.get("/api/sources/matching")).json()["config"]["mode"] == "off"
        assert (await client.get("/api/digests")).json()["preview"]["matches"] == 0
        await client.put(f"{path}/{item['id']}/review", json={"state": "saved"})
        saved = (await client.get(path + "?view=saved")).json()["items"][0]
        assert saved["expired"] and saved["links"] == []
        assert await save(now + timedelta(days=1)) == 1
        reopened = (await client.get(path + "?view=saved")).json()["items"][0]
        assert not reopened["expired"] and reopened["id"] == item["id"]


async def test_reference_board_size_and_renewed_session(careers):
    batches = [page(*range(start, min(start + 25, 120)), count=120) for start in range(0, 120, 25)]
    careers["search"].mock(side_effect=[httpx.Response(403), *batches])
    async with public_client() as client:
        jobs, skipped, _ = await Boards().fetch(client, 1, BOARD)
    assert not skipped and len(jobs) == 120
    assert careers["csrf"].call_count == 2
    assert [json.loads(c.request.content)["paginationStart"] for c in careers["search"].calls] == [
        0,
        0,
        25,
        50,
        75,
        100,
    ]


@pytest.mark.parametrize("finish", ["complete", "changed_total", "removed"])
async def test_worker_resumes_private_snapshot_after_restart(
    test_env, careers, monkeypatch, finish
):
    from uuid import UUID

    from app.db.models import DiscoveryRun

    factory, owner, _, settings = test_env
    async with factory.begin() as db:
        await store_board(db, owner.id, BOARD, {"42": dayforce.normalize(BOARD, ROW)[1]})
    careers["search"].mock(
        side_effect=[
            page(1, 2),
            page(3, count=3 if finish == "complete" else 4),
        ]
    )
    # Advance the worker slice clock without modifying the event loop clock.
    from types import SimpleNamespace
    from unittest.mock import Mock

    monkeypatch.setattr(dayforce, "time", SimpleNamespace(monotonic=Mock(side_effect=[0, 15, 20])))
    async with _make_client_for_user(factory, owner, settings) as client:
        prefs = Preferences(followed=[BOARD], followed_only=True)
        saved = (await client.put("/api/sources", json=prefs.model_dump())).json()["preferences"]
        uid = (await client.post("/api/sources/runs")).json()["id"]
        await check_sources({"factory": factory}, uid)
        async with factory() as db:
            run = await db.get(DiscoveryRun, UUID(uid))
            assert run.status == "queued" and run.attempts == 0 and not run.report["results"]
            assert list(await db.scalars(select(Listing.misses))) == [0]
            progress = await db.scalar(select(DiscoveryRun.dayforce_progress))
            assert progress["offset"] == 2 and "csrfToken" not in json.dumps(progress)
            assert "visit=board" not in json.dumps(progress)
            assert "jobDescription" not in json.dumps(progress)
        monkeypatch.setattr("app.api.sources.worker_status", AsyncMock(return_value="online"))
        history = await client.get("/api/sources/runs")
        assert "dayforce_progress" not in history.text and "C#" not in history.text
        if finish == "removed":
            await client.put("/api/sources", json=saved | {"followed": []})
        await check_sources({"factory": factory}, uid)
    offsets = [
        json.loads(call.request.content)["paginationStart"] for call in careers["search"].calls
    ]
    assert offsets == ([0] if finish == "removed" else [0, 2])
    async with factory() as db:
        assert await db.scalar(select(DiscoveryRun.dayforce_progress)) is None
        jobs = {r.external_id: r for r in await db.scalars(select(Listing))}
        if finish == "complete":
            assert set(jobs) == {"1", "2", "3", "42"} and jobs["42"].misses == 1
            assert jobs["1"].posting == dayforce.normalize(BOARD, dict(ROW, jobPostingId=1))[
                1
            ].model_dump(mode="json", exclude_none=True)
            assert jobs["1"].source_metadata == jobs["3"].source_metadata
            assert jobs["1"].expires_at == jobs["3"].expires_at
        else:
            assert set(jobs) == {"42"} and jobs["42"].misses == 0
