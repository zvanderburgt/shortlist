from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID

from sqlalchemy import select

from app.db.models import DiscoveryRun, User
from app.jobs.discovery import JOB_TIMEOUT, check_sources, dispatch, pending, selected
from app.jobs.feeds import FEEDS
from app.jobs.sources import CATALOG, Preferences, Schedule
from tests.conftest import _make_client_for_user


def test_local_schedule_dst():
    spring = datetime(2026, 3, 8, 6, tzinfo=UTC)
    assert Schedule().next_after(spring) is None
    assert Schedule(enabled=True).next_after(spring) == datetime(2026, 3, 8, 7, 30, tzinfo=UTC)
    fall = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    schedule = Schedule(enabled=True, at="01:30")
    assert schedule.next_after(fall - timedelta(minutes=1)) == fall
    assert schedule.next_after(fall) == fall + timedelta(hours=25)


def test_source_selection():
    prefs = Preferences(followed=CATALOG[:1], disabled=["Remotive"])
    assert len(selected(prefs)) == len(CATALOG) + len(FEEDS) - 1
    prefs.followed_only = True
    prefs.disabled = []
    assert len(selected(prefs)) == 1


async def test_manual_and_scheduled_runs(test_env, monkeypatch):
    factory, owner, other, settings = test_env
    monkeypatch.setattr("app.api.sources.worker_status", AsyncMock(return_value="offline"))
    monkeypatch.setattr("app.jobs.boards.Boards.fetch", AsyncMock(return_value=({}, 0, {})))
    url = "/api/sources"
    runs = url + "/runs"
    ctx = {"factory": factory, "redis": AsyncMock()}
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, other, settings) as second,
    ):
        for bad in [{"timezone": "invalid/timezone"}, {"at": "25:00"}]:
            assert (await client.put(url, json={"schedule": bad})).status_code == 422
        prefs = (await client.put(url, json={"schedule": {"enabled": True}})).json()["preferences"]
        assert (await client.get(runs)).json()["next_at"]
        first = await client.post(runs)
        assert first.status_code == 202
        uid = first.json()["id"]
        assert (await client.post(runs)).json()["id"] == uid
        assert (await second.get(runs)).json()["runs"] == []
        await dispatch(ctx)
        ctx["redis"].enqueue_job.assert_awaited_once_with(
            "check_sources", uid, _job_id=f"check:{uid}:0"
        )
        await check_sources(ctx, uid)
        await check_sources(ctx, uid)
        row = (await client.get(runs)).json()["runs"][0]
        assert row["status"] == "completed" and row["attempts"] == 1
        assert row["report"]["boards"] == len(CATALOG) + len(FEEDS)
        prefs = (await client.put(url, json=prefs | {"followed_only": True})).json()["preferences"]
        async with factory.begin() as db:
            user = await db.get(User, owner.id)
            user.next_discovery_at = datetime.now(UTC) - timedelta(days=4)
        await dispatch(ctx)
        await dispatch(ctx)
        result = (await client.get(runs)).json()
        assert len(result["runs"]) == 1
        assert result["next_at"] is result["next_timezone"] is None
        assert datetime.fromisoformat(result["default_next_at"]) > datetime.now(UTC)
        assert not any(t["reason"] is None for t in result["scope"]["targets"])
        empty = (await client.post(runs)).json()["id"]
        await check_sources(ctx, empty)
        assert (await client.get(runs)).json()["runs"][0]["error_code"] == "no_enabled_sources"
        assert (await client.put(url, json=prefs | {"schedule": {"enabled": False}})).is_success
        assert (await client.get(runs)).json()["next_at"] is None


async def test_runs_finish_after_client_disconnects(test_env, monkeypatch):
    factory, owner, other, settings = test_env
    monkeypatch.setattr("app.jobs.boards.Boards.fetch", AsyncMock(return_value=({}, 0, {})))
    ctx = {"factory": factory, "redis": AsyncMock()}
    listings = "/api/sources/listings"
    for endpoint in ("runs", "rank"):
        async with _make_client_for_user(factory, owner, settings) as client:
            uid = (await client.post("/api/sources/" + endpoint)).json()["id"]
            assert (await client.get(listings)).json()["run_active"]
        async with _make_client_for_user(factory, other, settings) as client:
            assert not (await client.get(listings)).json()["run_active"]
        await dispatch(ctx)
        ctx["redis"].enqueue_job.assert_awaited_with("check_sources", uid, _job_id=f"check:{uid}:0")
        await check_sources(ctx, uid)
        async with _make_client_for_user(factory, owner, settings) as client:
            assert not (await client.get(listings)).json()["run_active"]
        async with factory() as db:
            assert (await db.get(DiscoveryRun, UUID(uid))).status == "completed"


async def test_abandoned_attempt_is_retried_once(test_env):
    factory, owner, _, _ = test_env
    now = datetime.now(UTC)
    async with factory.begin() as db:
        run = DiscoveryRun(
            user_id=owner.id,
            status="running",
            trigger="manual",
            queued_at=now,
            started_at=now,
            attempts=1,
        )
        db.add(run)
    stale_after = timedelta(seconds=JOB_TIMEOUT + 35)
    async with factory.begin() as db:
        assert not await pending(db, now)
        assert await pending(db, now + stale_after) == [(run.id, 1)]
        retry = await db.scalar(select(DiscoveryRun))
        retry.status = "running"
        retry.attempts = 2
        retry.started_at = now + stale_after
    async with factory.begin() as db:
        assert not await pending(db, now + stale_after * 2)
        row = await db.get(DiscoveryRun, run.id)
        assert row.status == "failed" and row.error_code == "worker_interrupted"
