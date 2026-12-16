"""Postgres owns discovery requests. Redis only delivers their identifiers."""

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DiscoveryRun, Listing, User
from app.jobs.boards import BoardError, Boards, provider, public_client
from app.jobs.sources import CATALOG, Preferences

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


def selected(prefs: Preferences):
    boards = {} if prefs.followed_only else {b.url: b for b in CATALOG}
    boards.update({b.url: b for b in prefs.followed})
    return [board for board in boards.values() if provider(board) not in prefs.disabled]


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
        owner = run.user_id
        previous = run.report
    try:
        settings = Preferences.model_validate(prefs or {})
    except ValueError:
        async with factory.begin() as db:
            run = await db.get(DiscoveryRun, uid, with_for_update=True)
            run.status, run.error_code, run.finished_at = (
                "failed",
                "invalid_settings",
                datetime.now(UTC),
            )
        return

    boards = selected(settings)
    report = (
        previous
        if previous and previous.get("version") == settings.version
        else {
            "kind": "discovery",
            "version": settings.version,
            "boards": len(boards),
            "results": [],
            "new": 0,
            "seen": 0,
        }
    )
    reader = ctx.setdefault("boards", Boards())
    deadline = time.monotonic() + 40
    async with public_client() as client:
        for board in boards[len(report["results"]) :]:
            result = {"company": board.name, "source": provider(board)}
            try:
                async with asyncio.timeout(18):
                    jobs, skipped, tags = await reader.fetch(client, owner, board)
            except BoardError as exc:
                result["error"] = str(exc)
            except (httpx.HTTPError, OSError, TimeoutError):
                result["error"] = "connection_failed"
            except (ValueError, RecursionError):
                result["error"] = "invalid_response"
            async with factory.begin() as db:
                run = await db.get(DiscoveryRun, uid, with_for_update=True)
                if run.status != "running" or run.attempts != attempt:
                    return
                if "error" not in result:
                    added, count = await store_board(db, owner, board, jobs)
                    result.update(new=added, seen=count, skipped=skipped)
                    report["new"] += added
                    report["seen"] += count
                report["results"].append(result)
                run.report = report
                # Yield long lists back to ARQ before the worker timeout.
                resume = time.monotonic() >= deadline and len(report["results"]) < len(boards)
                if resume:
                    run.status = "queued"
                    run.attempts -= 1
            if "error" not in result:
                reader.validators[owner, board.url, board.name] = tags if jobs != {} else {}
            if resume:
                return
    async with factory.begin() as db:
        run = await db.get(DiscoveryRun, uid, with_for_update=True)
        if run and run.status == "running" and run.attempts == attempt:
            run.report = report
            failed = sum("error" in item for item in report["results"])
            if not boards:
                run.error_code = "no_enabled_sources"
            elif failed == len(boards):
                run.error_code = "all_failed"
            run.status = (
                "failed"
                if run.error_code
                else "partial"
                if failed or any(r.get("skipped") for r in report["results"])
                else "completed"
            )
            run.finished_at = datetime.now(UTC)


async def store_board(db, owner, board, jobs):
    now = datetime.now(UTC)
    scope = (Listing.user_id == owner, Listing.board_url == board.url)
    if jobs is None:
        # A 304 confirms the last response only, not stale listings from earlier crawls.
        latest = await db.scalar(
            select(Listing.last_seen_at)
            .where(*scope)
            .order_by(Listing.last_seen_at.desc())
            .limit(1)
        )
        if latest is None:
            return 0, 0
        result = await db.execute(
            update(Listing).where(*scope, Listing.last_seen_at == latest).values(last_seen_at=now)
        )
        return 0, result.rowcount
    existing = dict((await db.execute(select(Listing.external_id, Listing.id).where(*scope))).all())
    added = 0
    changes = []
    for key, job in jobs.items():
        values = dict(
            posting=job.model_dump(mode="json", exclude_none=True),
            canonical_url_hash=job.identity(),
            last_seen_at=now,
            search_text=" ".join(
                [job.title, job.company, job.location or "", job.work_mode or ""]
            ).casefold(),
        )
        if key in existing:
            changes.append(dict(id=existing[key], **values))
        else:
            db.add(Listing(user_id=owner, board_url=board.url, external_id=key, **values))
            added += 1
    if changes:
        await db.execute(update(Listing), changes)
    return added, len(jobs)
