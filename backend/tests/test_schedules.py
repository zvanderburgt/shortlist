"""Independent cursors, stable checkpoints and overlapping discovery requests."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.db.models import (
    CandidateProfile,
    DiscoveryRun,
    Listing,
    PendingTarget,
    SourceSchedule,
    User,
)
from app.jobs import discovery
from app.jobs.discovery import check_sources, dispatch, pending, store_board
from app.jobs.feeds import FEEDS
from app.jobs.schemas import ManualJob
from app.jobs.sources import Board, SavedSearch, Schedule
from tests.conftest import _make_client_for_user

API = "/api/sources"
A = Board(name="A", url="https://jobs.lever.co/a")
B = Board(name="B", url="https://jobs.lever.co/b")
C = Board(name="C", url="https://jobs.ashbyhq.com/c")
ON = dict(enabled=True, at="09:00", recurrence="weekdays", timezone="America/Toronto")
NOW = datetime(2026, 12, 16, 15, tzinfo=UTC)


def test_weekdays_across_dst():
    schedule = Schedule(**ON)
    assert schedule.next_after(datetime(2026, 3, 6, 14, tzinfo=UTC)) == datetime(
        2026, 3, 9, 13, tzinfo=UTC
    )
    assert schedule.next_after(datetime(2026, 11, 1, 1, tzinfo=UTC)) == datetime(
        2026, 11, 2, 14, tzinfo=UTC
    )


async def configure(client, overrides, boards=(A, B, C), **extra):
    body = dict(followed_only=True, followed=[b.model_dump() for b in boards], overrides=overrides)
    result = await client.put(API, json=body | extra)
    assert result.is_success, result.text
    return result.json()["preferences"]


async def set_due(factory, owner, *targets):
    async with factory.begin() as db:
        user = await db.get(User, owner.id)
        user.next_discovery_at = NOW - timedelta(days=6) if None in targets else None
        for row in await db.scalars(
            select(SourceSchedule).where(SourceSchedule.user_id == owner.id)
        ):
            row.next_at = (
                NOW - timedelta(days=6)
                if row.target in targets
                else NOW + timedelta(days=1)
                if row.enabled
                else None
            )


async def test_precedence_scope_and_inheritance(test_env, monkeypatch):
    factory, owner, other, settings = test_env
    monkeypatch.setattr("app.api.sources.worker_status", AsyncMock(return_value="offline"))
    fetch = AsyncMock(return_value=({}, 0, {}))
    monkeypatch.setattr("app.jobs.boards.Boards.fetch", fetch)
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, other, settings) as second,
    ):
        for bad in [{"unknown": ON}, {A.url: ON}, {"Lever": dict(ON, recurrence="weekly")}]:
            assert (await client.put(API, json={"overrides": bad})).status_code == 422
        prefs = await configure(
            client, {"Lever": ON, A.url: {"enabled": False}, "Ashby": ON}, schedule=ON
        )
        assert (await client.get(API)).json()["preferences"] == prefs
        assert not (await second.get(API)).json()["preferences"]["overrides"]
        assert not (await second.get(API + "/runs")).json()["cursors"]
        await set_due(factory, owner, None, "Lever")
        async with factory.begin() as db:
            await store_board(
                db,
                owner.id,
                A,
                {"1": ManualJob(title="Job", company="A", description="test", url=A.url + "/1")},
            )
            [(uid, _)] = await pending(db, NOW)
            assert (await db.get(DiscoveryRun, uid)).report["targets"] == [B.url]
        await check_sources({"factory": factory}, str(uid))
        assert [call.args[-1] for call in fetch.await_args_list] == [B]
        async with factory.begin() as db:
            assert (await db.scalar(select(Listing))).misses == 0
            assert not await pending(db, NOW)
        activity = (await client.get(API + "/runs")).json()
        assert activity["cursors"][A.url] is None
        assert datetime.fromisoformat(activity["cursors"]["Lever"]) == datetime(
            2026, 12, 17, 14, tzinfo=UTC
        )
        del prefs["overrides"][A.url]
        prefs = (await client.put(API, json=prefs)).json()["preferences"]
        assert (await client.get(API + "/runs")).json()["cursors"]["Lever"] == activity["cursors"][
            "Lever"
        ]
        await set_due(factory, owner, "Lever", "Ashby", None)
        async with factory.begin() as db:
            [(uid, _)] = await pending(db, NOW)
            assert (await db.get(DiscoveryRun, uid)).report["targets"] == [A.url, B.url, C.url]
        prefs["disabled"] = ["Ashby"]
        prefs["followed"] = [B.model_dump()]
        assert (await client.put(API, json=prefs)).is_success
        await check_sources({"factory": factory}, str(uid))
        assert [call.args[-1] for call in fetch.await_args_list] == [B, B]


@pytest.mark.parametrize("trigger", ["manual", "ranking"])
async def test_durable_overlap_and_queue_loss(test_env, monkeypatch, trigger):
    factory, owner, _, settings = test_env
    fetch = AsyncMock(return_value=({}, 0, {}))
    monkeypatch.setattr("app.jobs.boards.Boards.fetch", fetch)
    ctx = {"factory": factory, "redis": AsyncMock()}
    async with _make_client_for_user(factory, owner, settings) as client:
        await configure(client, {"Lever": ON, B.url: {"enabled": False}})
        await set_due(factory, owner, "Lever")
        async with factory.begin() as db:
            run = await discovery.queue_run(db, await db.get(User, owner.id), trigger, NOW)
            run.status = "running"
            run.started_at = NOW
            run.attempts = 1
        for _ in range(2):
            async with factory.begin() as db:
                assert not await pending(db, NOW)
                assert list(await db.scalars(select(PendingTarget.target))) == [A.url]
        async with factory.begin() as db:
            (await db.get(DiscoveryRun, run.id)).status = "queued"
        await check_sources(ctx, str(run.id))
        assert fetch.await_count == (0 if trigger == "ranking" else 3)
        fetch.reset_mock()
        # Use the fixed clock for the cursor, then simulate Redis loss after DB commit.
        async with factory.begin() as db:
            [(uid, attempt)] = await pending(db, NOW)
            assert attempt == 0 and (await db.get(DiscoveryRun, uid)).report["targets"] == [A.url]
            assert not await db.scalar(select(PendingTarget))
            (await db.get(SourceSchedule, (owner.id, "Lever"))).next_at = datetime.now(
                UTC
            ) + timedelta(days=1)
        ctx["redis"].enqueue_job.side_effect = OSError("lost")
        with pytest.raises(OSError):
            await dispatch(ctx)
        ctx["redis"].enqueue_job.side_effect = None
        await dispatch(ctx)
        ctx["redis"].enqueue_job.assert_awaited_with(
            "check_sources", str(uid), _job_id=f"check:{uid}:0"
        )
        await check_sources(ctx, str(uid))
        assert [call.args[-1] for call in fetch.await_args_list] == [A]


async def test_resume_by_url_and_feed_schedule(test_env, monkeypatch):
    factory, owner, _, settings = test_env
    feed = FEEDS[0]
    monkeypatch.setattr(discovery, "CATALOG", [A, B, C])
    async with _make_client_for_user(factory, owner, settings) as client:
        await configure(client, {"Lever": ON, feed.name: ON}, boards=(), followed_only=False)
        await set_due(factory, owner, "Lever", feed.name)
        async with factory.begin() as db:
            [(uid, _)] = await pending(db, NOW)
            assert (await db.get(DiscoveryRun, uid)).report["targets"] == [A.url, B.url, feed.url]
        calls = []

        async def fetch(client, owner, board):
            calls.append(board.url)
            if len(calls) == 2:
                raise RuntimeError("simulated interruption")
            return {}, 0, {}

        reader = discovery.Boards()
        monkeypatch.setattr(reader, "fetch", fetch)
        ctx = {"factory": factory, "boards": reader}
        with pytest.raises(RuntimeError, match="simulated"):
            await check_sources(ctx, str(uid))
        monkeypatch.setattr(discovery, "CATALOG", [C, B, A])
        async with factory.begin() as db:
            row = await db.get(DiscoveryRun, uid)
            assert [result["target"] for result in row.report["results"]] == [A.url]
            assert await pending(
                db,
                row.started_at.replace(tzinfo=UTC) + timedelta(seconds=discovery.JOB_TIMEOUT + 35),
            ) == [(uid, 1)]
        await check_sources(ctx, str(uid))
        assert calls == [A.url, B.url, B.url, feed.url]


async def test_feed_schedule_uses_current_profile(test_env, monkeypatch):
    factory, owner, _, settings = test_env
    monkeypatch.setattr("app.api.sources.worker_status", AsyncMock(return_value="offline"))
    feed = FEEDS[0]
    async with _make_client_for_user(factory, owner, settings) as client:
        await configure(client, {feed.name: ON}, boards=(), followed_only=False)
        assert (await client.get(API + "/runs")).json()["next_at"]
        async with factory.begin() as db:
            db.add(
                CandidateProfile(
                    user_id=owner.id, version=1, preferences_json={"canada_remote_ok": False}
                )
            )
        activity = (await client.get(API + "/runs")).json()
        assert activity["next_at"] is None and activity["cursors"][feed.name]
        await set_due(factory, owner, feed.name)
        async with factory.begin() as db:
            assert not await pending(db, NOW)


async def test_manual_scope_and_key_removal_between_searches(test_env, monkeypatch):
    factory, owner, _, settings = test_env
    monkeypatch.setattr("app.api.sources.worker_status", AsyncMock(return_value="offline"))
    searches = [SavedSearch(query=q) for q in ("python", "kotlin")]
    async with _make_client_for_user(factory, owner, settings) as client:
        await configure(
            client,
            {A.url: {"enabled": False}, "Google Jobs": ON},
            boards=[A],
            searches=[s.model_dump() for s in searches],
        )
        assert (await client.get(API + "/runs")).json()["next_at"] is None
        await set_due(factory, owner, "Google Jobs")
        async with factory.begin() as db:
            assert not await pending(db, NOW)
        (
            await client.put(API + "/search-key", json={"api_key": "test-rapid-key", "version": 1})
        ).raise_for_status()
        activity = (await client.get(API + "/runs")).json()
        assert activity["next_at"] == activity["cursors"]["Google Jobs"]
        targets = [t["url"] for t in activity["scope"]["targets"] if t["reason"] is None]
        assert targets == [A.url, searches[0].url, searches[1].url]
        uid = (await client.post(API + "/runs")).json()["id"]
        # An overlapping schedule must not replay searches after their key is removed.
        await set_due(factory, owner, "Google Jobs")
        async with factory.begin() as db:
            await pending(db, NOW)
            assert set(await db.scalars(select(PendingTarget.target))) == set(targets[1:])
        fetched = []

        async def fetch(http, user_id, board, **options):
            fetched.append(board.url)
            if board == searches[0]:
                (await client.delete(API + "/search-key")).raise_for_status()
            return {}, 0, {}

        reader = discovery.Boards()
        reader.fetch = fetch
        await check_sources({"factory": factory, "settings": settings, "boards": reader}, uid)
        activity = (await client.get(API + "/runs")).json()
        report = activity["runs"][0]["report"]
        assert report["targets"] == targets
        assert fetched == targets[:2]
        assert report["results"][-1]["excluded"]
        assert not any("error" in r for r in report["results"])
        assert activity["next_at"] is None
        async with factory.begin() as db:
            assert not await pending(db, NOW)
            assert not await db.scalar(select(PendingTarget))
        await client.post(API + "/runs")
        assert (await client.get(API + "/runs")).json()["runs"][0]["report"]["targets"] == [A.url]


async def test_settings_changed_between_fetches_and_manual_during_ranking(test_env):
    factory, owner, _, settings = test_env
    async with _make_client_for_user(factory, owner, settings) as client:
        prefs = await configure(client, {"Lever": {"enabled": False}})
        rank = (await client.post(API + "/rank")).json()["id"]
        await client.post(API + "/runs")
        await client.post(API + "/runs")
        reader = discovery.Boards()
        fetched = []

        async def fetch(http, user_id, board):
            fetched.append(board.url)
            if board == A:
                # Both a newly excluded provider and a removed board should be skipped.
                changed = await client.put(
                    API,
                    json=prefs
                    | {"disabled": ["Ashby"], "followed": [A.model_dump(), C.model_dump()]},
                )
                assert changed.is_success
            return {}, 0, {}

        reader.fetch = fetch
        ctx = {"factory": factory, "boards": reader}
        await check_sources(ctx, rank)
        assert not fetched
        async with factory.begin() as db:
            [(uid, _)] = await pending(db, datetime.now(UTC))
            run = await db.get(DiscoveryRun, uid)
            assert run.trigger == "manual" and run.report["targets"] == [A.url, B.url, C.url]
        await check_sources(ctx, str(uid))
        assert fetched == [A.url]
        async with factory.begin() as db:
            assert not await pending(db, datetime.now(UTC))
            results = (await db.get(DiscoveryRun, uid)).report["results"]
            assert [r["target"] for r in results if r.get("excluded")] == [B.url, C.url]
