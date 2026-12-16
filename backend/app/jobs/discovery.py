"""Postgres owns discovery requests. Redis only delivers their identifiers."""

import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DiscoveryRun, User
from app.jobs.sources import CATALOG, HOSTS, Preferences

HEALTH_KEY = "shortlist:worker:health"
ACTIVE = ("queued", "running")
JOB_TIMEOUT = 90


async def queue_run(db: AsyncSession, owner: User, trigger: str, now: datetime) -> DiscoveryRun:
    """Caller holds the owner row lock. Coalesce concurrent manual and scheduled work."""
    current = await db.scalar(
        select(DiscoveryRun).where(
            DiscoveryRun.user_id == owner.id, DiscoveryRun.status.in_(ACTIVE)
        )
    )
    if current:
        return current
    run = DiscoveryRun(user_id=owner.id, trigger=trigger, queued_at=now)
    db.add(run)
    await db.flush()
    return run


def source_plan(prefs: Preferences) -> dict:
    boards = {}
    for board in [*([] if prefs.followed_only else CATALOG), *prefs.followed]:
        source = HOSTS[urlsplit(board.url).netloc]
        if source not in prefs.disabled:
            boards[board.url] = source
    feeds = (
        []
        if prefs.followed_only
        else [name for name in ("Remotive", "We Work Remotely") if name not in prefs.disabled]
    )
    return {
        "kind": "source_check",
        "boards": len(boards),
        "feeds": len(feeds),
        "sources": sorted(set(boards.values()) | set(feeds)),
    }


async def pending(db: AsyncSession, now: datetime) -> list[tuple[uuid.UUID, int]]:
    """Catch up once after downtime, and recover attempts abandoned after a crash."""
    due = await db.scalars(
        select(User).where(User.next_discovery_at <= now).with_for_update(skip_locked=True)
    )
    for owner in due:
        schedule = Preferences.model_validate(owner.discovery_preferences or {}).schedule
        if schedule.enabled:
            await queue_run(db, owner, "scheduled", now)
        owner.next_discovery_at = schedule.next_after(now)

    stale = await db.scalars(
        select(DiscoveryRun)
        .where(
            DiscoveryRun.status == "running",
            DiscoveryRun.started_at < now - timedelta(seconds=JOB_TIMEOUT + 30),
        )
        .with_for_update(skip_locked=True)
    )
    for run in stale:
        if run.attempts < 2:
            run.status = "queued"
        else:
            run.status = "failed"
            run.error_code = "worker_interrupted"
            run.finished_at = now
    await db.flush()
    rows = await db.execute(
        select(DiscoveryRun.id, DiscoveryRun.attempts)
        .where(DiscoveryRun.status == "queued")
        .order_by(DiscoveryRun.queued_at)
        .limit(100)
    )
    return [(row.id, row.attempts) for row in rows]


async def dispatch(ctx):
    async with ctx["factory"].begin() as db:
        queued = await pending(db, datetime.now(UTC))
    # Commit before sending. Redis loss or a failed enqueue is repaired on the next tick.
    for run_id, attempts in queued:
        await ctx["redis"].enqueue_job(
            "check_sources", str(run_id), _job_id=f"check:{run_id}:{attempts}"
        )


async def check_sources(ctx, run_id: str):
    """Validate the selection only. Adapters will consume the plan in Session 3."""
    uid = uuid.UUID(run_id)
    factory = ctx["factory"]
    async with factory.begin() as db:
        run = await db.get(DiscoveryRun, uid, with_for_update=True)
        if not run or run.status != "queued":
            return
        run.status = "running"
        run.started_at = datetime.now(UTC)
        run.attempts += 1
        attempt = run.attempts
        prefs = await db.scalar(select(User.discovery_preferences).where(User.id == run.user_id))
    try:
        report = source_plan(Preferences.model_validate(prefs or {}))
        error = None if report["sources"] else "no_enabled_sources"
    except ValueError:
        report, error = None, "invalid_settings"
    async with factory.begin() as db:
        run = await db.get(DiscoveryRun, uid, with_for_update=True)
        if run and run.status == "running" and run.attempts == attempt:
            run.report = report
            run.error_code = error
            run.status = "failed" if error else "completed"
            run.finished_at = datetime.now(UTC)
