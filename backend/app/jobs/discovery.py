"""Postgres owns discovery requests. Redis only delivers their identifiers."""

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DiscoveryRun, Listing, ListingReview, User
from app.jobs.boards import BoardError, Boards, provider, public_client
from app.jobs.feeds import FEEDS
from app.jobs.matching import bucket, similar
from app.jobs.ranking import rank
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
    choices = list(boards.values())
    if not prefs.followed_only:
        choices.extend(FEEDS)
    return [board for board in choices if provider(board) not in prefs.disabled]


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
        rerank = run.trigger == "ranking"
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

    boards = [] if rerank else selected(settings)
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
                    added, count, expired = await store_board(
                        db, owner, board, jobs, complete=not skipped
                    )
                    result.update(new=added, seen=count, skipped=skipped, expired=expired)
                    report["new"] += added
                    report["seen"] += count
                report["results"].append(result)
                run.report = report
                # Yield long lists back to ARQ before the worker timeout.
                resume = time.monotonic() >= deadline
                if resume:
                    run.status = "queued"
                    run.attempts -= 1
            if "error" not in result:
                reader.validators[owner, board.url, board.name] = (
                    tags if not skipped and jobs != {} else {}
                )
            if resume:
                return
    # Rank saved listings even if a remote source is temporarily unavailable.
    try:
        report["ranking"] = await rank(factory, owner, ctx.get("settings"))
    except Exception:
        report["ranking"] = {"fallback": "ranking_failed"}
    async with factory.begin() as db:
        run = await db.get(DiscoveryRun, uid, with_for_update=True)
        if run and run.status == "running" and run.attempts == attempt:
            run.report = report
            failed = sum("error" in item for item in report["results"])
            if rerank:
                run.error_code = None
            elif not boards:
                run.error_code = "no_enabled_sources"
            elif failed == len(boards):
                run.error_code = "all_failed"
            run.status = (
                "failed"
                if run.error_code
                else "partial"
                if failed
                or report["ranking"].get("fallback")
                or any(r.get("skipped") for r in report["results"])
                else "completed"
            )
            run.finished_at = datetime.now(UTC)


async def store_board(db, owner, board, jobs, *, complete=True):
    """One transaction per source, including its run checkpoint and missing counters."""
    now = datetime.now(UTC)
    scope = (Listing.user_id == owner, Listing.board_url == board.url)
    if jobs is None:
        # Conditional requests are used only after a complete nonempty snapshot.
        seen = await db.execute(
            update(Listing).where(*scope, Listing.misses == 0).values(last_seen_at=now)
        )
        expired = await age(db, (*scope, Listing.misses > 0))
        return 0, seen.rowcount, expired

    known = (
        await db.execute(
            select(Listing.external_id, Listing.id, Listing.group_id, Listing.match_key).where(
                *scope
            )
        )
    ).all()
    existing = {row.external_id: row.id for row in known}
    occupied = {row.group_id for row in known}
    keys = {key: bucket(job) for key, job in jobs.items()}
    # Session 3 rows receive their first comparison on their next successful sighting.
    # Keep any decisions made on pre-migration groups before the first refresh.
    ungrouped = {row.external_id for row in known if row.match_key is None}
    if ungrouped:
        reviewed = set(
            await db.scalars(select(ListingReview.group_id).where(ListingReview.user_id == owner))
        )
        ungrouped.difference_update(row.external_id for row in known if row.group_id in reviewed)
    fresh = [key for key in jobs if key not in existing or key in ungrouped]
    exact = {}
    candidates = {}
    if fresh:
        query = select(Listing).where(
            Listing.user_id == owner,
            Listing.board_url != board.url,
            or_(
                Listing.canonical_url_hash.in_([jobs[k].identity() for k in fresh]),
                (
                    Listing.match_key.in_([keys[k] for k in fresh])
                    & (Listing.last_seen_at >= now - timedelta(days=30))
                ),
            ),
        )
        for other in await db.scalars(query.order_by(Listing.first_seen_at, Listing.id)):
            exact.setdefault(other.canonical_url_hash, []).append(other)
            candidates.setdefault(other.match_key, []).append(other)

    added = 0
    changes = []
    for key, job in jobs.items():
        identity = job.identity()
        values = dict(
            posting=job.model_dump(mode="json", exclude_none=True),
            canonical_url_hash=identity,
            last_seen_at=now,
            misses=0,
            match_key=keys[key],
            search_text=" ".join(
                [job.title, job.company, job.location or "", job.work_mode or ""]
            ).casefold(),
        )
        if key in existing and key not in ungrouped:
            changes.append(dict(id=existing[key], **values))
            continue
        # Never group two distinct IDs from the same board, even via a third source.
        match = next(
            (other for other in exact.get(identity, []) if other.group_id not in occupied), None
        )
        if match is None:
            match = next(
                (
                    other
                    for other in candidates.get(keys[key], [])
                    if other.group_id not in occupied
                    and similar(job.description, other.posting["description"])
                ),
                None,
            )
        if key in existing:
            if match:
                values["group_id"] = match.group_id
                occupied.add(match.group_id)
            changes.append(dict(id=existing[key], **values))
            continue
        uid = uuid.uuid4()
        group = match.group_id if match else uid
        occupied.add(group)
        db.add(
            Listing(
                id=uid,
                group_id=group,
                user_id=owner,
                board_url=board.url,
                external_id=key,
                **values,
            )
        )
        added += int(match is None)
    if changes:
        await db.execute(update(Listing), changes)
    expired = await age(db, (*scope, Listing.external_id.not_in(list(jobs)))) if complete else 0
    return added, len(jobs), expired


async def age(db, scope):
    # Update older misses first so one run advances each record exactly once.
    result = await db.execute(update(Listing).where(*scope, Listing.misses == 2).values(misses=3))
    await db.execute(
        update(Listing).where(*scope, Listing.misses < 2).values(misses=Listing.misses + 1)
    )
    return result.rowcount
