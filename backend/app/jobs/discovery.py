"""Postgres owns discovery requests. Redis only delivers their identifiers."""

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import Integer, cast, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import (
    CandidateProfile,
    DiscoveryRun,
    Listing,
    ListingReview,
    PendingTarget,
    SourceSchedule,
    User,
)
from app.jobs import search as search_api
from app.jobs.boards import BoardError, Boards, Snapshot, provider, public_client
from app.jobs.dayforce import Progress, YieldBoard
from app.jobs.feeds import FEEDS, Feed
from app.jobs.matching import bucket, similar
from app.jobs.ranking import rank, ranking_rows
from app.jobs.sources import CATALOG, Preferences, SavedSearch, Schedule, SourceScope, SourceTarget
from app.jobs.workday import WorkdayState

HEALTH_KEY = "shortlist:worker:health"
ACTIVE = ("queued", "running")
JOB_TIMEOUT = 300


async def profile_rules(db, owner):
    profile = await db.scalar(
        select(CandidateProfile.preferences_json)
        .where(CandidateProfile.user_id == owner)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
    )
    return profile or {}


def source_origins(prefs: Preferences):
    groups = [("catalog", CATALOG), ("followed", prefs.followed)]
    if prefs.followed_only:
        groups.reverse()
    origins = {}
    for origin, boards in [*groups, ("feed", FEEDS), ("search", prefs.searches)]:
        for board in boards:
            origins.setdefault(board.url, origin)
    return origins


def source_scope(prefs: Preferences, profile, *, search_key: bool):
    # Only the RSS feeds guarantee remote work. Employer HQ says nothing about a role.
    modes = profile.get("work_modes")
    remote = profile.get("canada_remote_ok") is not False and (not modes or "remote" in modes)
    boards = {b.url: b for b in [*CATALOG, *prefs.followed, *FEEDS, *prefs.searches]}
    targets, active = [], []
    for url, origin in source_origins(prefs).items():
        board = boards[url]
        reason = None
        if provider(board) in prefs.disabled:
            reason = "disabled"
        elif prefs.followed_only and origin in ("catalog", "feed"):
            reason = "followed_only"
        elif origin == "feed" and not remote:
            reason = "remote_off"
        elif origin == "search" and not search_key:
            reason = "needs_key"
        else:
            active.append(board)
        targets.append(SourceTarget(url=url, name=board.name, origin=origin, reason=reason))
    return SourceScope(targets=targets), active


def selected(prefs: Preferences, profile=None):
    # Local suggestions can use saved search results even without a current API key.
    return source_scope(prefs, profile or {}, search_key=True)[1]


async def profile_selection(db, owner, prefs):
    profile = await profile_rules(db, owner)
    search_key = bool(prefs.searches) and bool(
        await db.scalar(select(User.search_secret != "").where(User.id == owner))
    )
    return source_scope(prefs, profile, search_key=search_key)[1]


def utc(value):
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def schedule_rows(db, owner):
    rows = await db.scalars(select(SourceSchedule).where(SourceSchedule.user_id == owner))
    return {row.target: row for row in rows}


def effective_key(board, schedules):
    if board.url in schedules:
        return board.url
    source = provider(board)
    return source if source in schedules else None


def manifest(prefs, boards):
    # Freeze attribution alongside the targets, even if settings change mid-run.
    origins = source_origins(prefs)
    return {
        "kind": "discovery",
        "version": prefs.version,
        "targets": [board.url for board in boards],
        "origins": [origins[board.url] for board in boards],
        "boards": len(boards),
        "results": [],
        "new": 0,
        "seen": 0,
    }


async def queue_run(
    db: AsyncSession,
    owner: User,
    trigger: str,
    now: datetime,
    *,
    due=None,
    unranked_only=False,
    daily_opportunity=False,
    preview=False,
) -> DiscoveryRun:
    """Caller holds the owner lock. Freeze requests before handing an ID to Redis."""
    current = await db.scalar(
        select(DiscoveryRun).where(
            DiscoveryRun.user_id == owner.id, DiscoveryRun.status.in_(ACTIVE)
        )
    )
    prefs = Preferences.model_validate(owner.discovery_preferences or {})
    boards = [] if trigger == "ranking" else await profile_selection(db, owner.id, prefs)
    waiting = {}
    if trigger != "ranking":
        waiting = {
            r.target: r
            for r in await db.scalars(
                select(PendingTarget).where(PendingTarget.user_id == owner.id)
            )
        }
    if current:
        if trigger == "ranking":
            return current
        covered = set((current.report or {}).get("targets", []))
        for board in boards:
            if due is not None and board.url not in due:
                continue
            if trigger == "manual" and board.url in covered:
                continue
            if board.url not in waiting:
                db.add(
                    PendingTarget(
                        user_id=owner.id,
                        target=board.url,
                        due_at=due[board.url] if due is not None else now,
                        manual=trigger == "manual",
                    )
                )
            elif trigger == "manual":
                waiting[board.url].manual = True
        return current
    if due is not None:
        boards = [b for b in boards if b.url in due or b.url in waiting]
    report = manifest(prefs, boards)
    if preview:
        report["preview"] = True
    if unranked_only:
        report["unranked_only"] = True
    if daily_opportunity:
        report["ranking_progress"] = {"daily_opportunity": True}
    if trigger == "scheduled":
        report["manual_targets"] = [url for url, row in waiting.items() if row.manual]
        if report["targets"] and set(report["targets"]) <= set(report["manual_targets"]):
            trigger = "manual"
    run = DiscoveryRun(user_id=owner.id, trigger=trigger, queued_at=now, report=report)
    db.add(run)
    if trigger != "ranking":
        # The new manifest contains all outstanding targets still selected.
        await db.execute(delete(PendingTarget).where(PendingTarget.user_id == owner.id))
    await db.flush()
    return run


async def collect_due(db, owner, now):
    prefs = Preferences.model_validate(owner.discovery_preferences or {})
    overrides = await schedule_rows(db, owner.id)
    cursors = {}
    if owner.next_discovery_at and utc(owner.next_discovery_at) <= now:
        if prefs.schedule.enabled:
            cursors[None] = owner.next_discovery_at
        owner.next_discovery_at = prefs.schedule.next_after(now)
    for key, row in overrides.items():
        if row.next_at and utc(row.next_at) <= now:
            if row.enabled:
                cursors[key] = row.next_at
            row.next_at = Schedule.model_validate(row).next_after(now)

    due = {}
    boards = await profile_selection(db, owner.id, prefs)
    for board in boards:
        key = effective_key(board, overrides)
        if key in cursors:
            due.setdefault(board.url, cursors[key])
    if not due:
        waiting = select(PendingTarget.target).where(PendingTarget.user_id == owner.id)
        pending_urls = set(await db.scalars(waiting))
        if not pending_urls:
            return
        if not any(board.url in pending_urls for board in boards):
            await db.execute(delete(PendingTarget).where(PendingTarget.user_id == owner.id))
            return
    await queue_run(db, owner, "scheduled", now, due=due)


async def pending(db: AsyncSession, now: datetime) -> list[tuple[uuid.UUID, int]]:
    """Catch up once after downtime, and recover attempts abandoned after a crash."""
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
            run.dayforce_progress = None
            run.finished_at = now
    await db.flush()
    due_owners = await db.scalars(
        select(User)
        .where(
            or_(
                User.next_discovery_at <= now,
                User.id.in_(select(SourceSchedule.user_id).where(SourceSchedule.next_at <= now)),
                User.id.in_(select(PendingTarget.user_id)),
            )
        )
        .with_for_update(skip_locked=True)
    )
    for owner in due_owners:
        await collect_due(db, owner, now)
    await db.flush()
    # Opportunity work persists across unrelated runs and does not depend on fit.
    for owner in await db.scalars(
        select(User)
        .where(
            User.matching["resume_daily"].as_boolean().is_(True),
            User.matching["mode"].as_string() == "fast",
        )
        .with_for_update(skip_locked=True)
    ):
        if (owner.matching or {}).get("opportunity_review"):
            state = dict(owner.opportunity_state or {})
            due = state.get("resume_after")
            if due and due < now.date().isoformat():
                run = await queue_run(db, owner, "ranking", now, daily_opportunity=True)
                if (run.report or {}).get("ranking_progress", {}).get("daily_opportunity"):
                    state.pop("resume_after")
                    owner.opportunity_state = state
            continue
        latest = await db.scalar(
            select(DiscoveryRun)
            .where(
                DiscoveryRun.user_id == owner.id,
                DiscoveryRun.report["preview"].as_boolean().is_not(True),
            )
            .order_by(DiscoveryRun.queued_at.desc())
            .limit(1)
        )
        if (
            latest
            and latest.finished_at
            and utc(latest.finished_at).date() < now.date()
            and (latest.report or {}).get("resume_daily")
        ):
            await queue_run(db, owner, "ranking", now, unranked_only=True)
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


async def selection(db, owner, scheduled, manual_targets):
    raw = await db.scalar(select(User.discovery_preferences).where(User.id == owner))
    prefs = Preferences.model_validate(raw or {})
    overrides = await schedule_rows(db, owner) if scheduled else {}
    available = {}
    for board in await profile_selection(db, owner, prefs):
        schedule = overrides.get(effective_key(board, overrides), prefs.schedule)
        if not scheduled or schedule.enabled or board.url in manual_targets:
            available[board.url] = board
    return prefs, available


async def fast_enabled(factory, owner):
    async with factory() as db:
        return (
            await db.scalar(select(User.matching["mode"].as_string()).where(User.id == owner))
            == "fast"
        )


async def run_coverage(db, run, targets):
    # One active run per owner. Ranking also touches older jobs; count only this fetch.
    groups = (
        ranking_rows(run.user_id)
        .order_by(None)
        .with_only_columns(func.max(cast(Listing.coverage_eligible(), Integer)).label("passed"))
        .where(Listing.board_url.in_(targets), Listing.last_seen_at >= run.queued_at)
        .group_by(Listing.group_id)
        .subquery()
    )
    totals = select(
        func.count().filter(groups.c.passed == 1).label("eligible"),
        func.count().filter(groups.c.passed == 0).label("filtered"),
        func.count().filter(groups.c.passed.is_(None)).label("unassessed"),
    )
    return dict((await db.execute(totals)).mappings().one())


async def validate_snapshot(db, reader, owner, board):
    # Another worker can refresh the same board, or the owner can clear the inbox
    # between runs. A 304 is useful only for the exact rows the validators describe.
    key = (owner, board.url, board.name)
    if cached := reader.validators.get(key):
        result = await db.execute(
            select(func.count(), func.count().filter(Listing.last_seen_at == cached.seen_at))
            .where(Listing.user_id == owner, Listing.board_url == board.url, Listing.misses == 0)
        )
        if result.one() != (cached.count, cached.count):
            reader.validators.pop(key)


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
        owner = run.user_id
        rerank = run.trigger == "ranking"
        scheduled = run.trigger == "scheduled"
        manual_targets = set((run.report or {}).get("manual_targets", []))
        try:
            settings, available = await selection(db, owner, scheduled, manual_targets)
        except ValueError:
            run.dayforce_progress = None
            run.status, run.error_code, run.finished_at = (
                "failed",
                "invalid_settings",
                datetime.now(UTC),
            )
            return
        report = run.report or {}
        if "targets" not in report:
            # Requests queued before migration have only company/source checkpoints.
            legacy = report
            report = manifest(settings, [] if rerank else list(available.values()))
            for item in legacy.get("results", []):
                matches = [
                    url
                    for url, board in available.items()
                    if board.name == item["company"] and provider(board) == item["source"]
                ]
                if len(matches) == 1:
                    report["results"].append(dict(item, target=matches[0]))
                    for count in ("new", "seen"):
                        report[count] += item.get(count, 0)
            run.report = report
    finished = {item["target"] for item in report["results"]}
    if "boards" not in ctx:
        ctx["boards"] = Boards()
    reader = ctx["boards"]
    deadline = time.monotonic() + 40
    async with public_client() as client:
        for index, target in enumerate(report["targets"]):
            if target in finished:
                continue
            # No DB transaction spans HTTP. Settings edits increment the owner version.
            async with factory() as db:
                version = await db.scalar(
                    select(User.discovery_preferences["version"].as_integer()).where(
                        User.id == owner
                    )
                )
                # Profile edits do not bump the source version and only affect feeds.
                if (version or 0) != settings.version or isinstance(available.get(target), Feed):
                    settings, available = await selection(db, owner, scheduled, manual_targets)
                if board := available.get(target):
                    await validate_snapshot(db, reader, owner, board)
            result = {"target": target}
            # A Workday continuation always resumes the first unfinished target.
            previous = report.pop("workday_new", 0)
            if previous:
                result["new"] = previous
            if "origins" in report:
                result["origin"] = report["origins"][index]
            if board is None:
                report["results"].append(dict(result, company=target, source="", excluded=True))
                continue
            result.update(company=board.name, source=provider(board))
            progress = None
            known = None
            workday_state = None
            is_search = isinstance(board, SavedSearch)
            if result["source"] == "Dayforce":
                async with factory() as db:
                    saved = await db.scalar(
                        select(DiscoveryRun.dayforce_progress).where(
                            DiscoveryRun.id == uid, DiscoveryRun.user_id == owner
                        )
                    )
                progress = Progress.restore(board, saved)
                del saved
                start_offset = progress.offset
            elif result["source"] == "Workday":
                async with factory() as db:
                    known = set(
                        await db.scalars(
                            select(Listing.external_id).where(
                                Listing.user_id == owner, Listing.board_url == board.url
                            )
                        )
                    )
                workday_state = WorkdayState()
            elif is_search:
                # A key can be removed or replaced between two saved searches.
                async with factory() as db:
                    user_row = await db.get(User, owner)
                if not user_row or not user_row.search_secret:
                    report["results"].append(dict(result, excluded=True))
                    continue
                try:
                    search_key = search_api.unseal(ctx.get("settings") or get_settings(), user_row)
                except Exception:
                    result["error"] = "invalid_search_key"
            checkpoint = False
            jobs = None
            skipped = 0
            tags = {}
            if "error" not in result:
                try:
                    async with asyncio.timeout(18):
                        options = {}
                        if progress is not None:
                            options["progress"] = progress
                        if workday_state is not None:
                            options["known"] = known
                            options["workday_state"] = workday_state
                        if is_search:
                            options["search_key"] = search_key
                        jobs, skipped, tags = await reader.fetch(client, owner, board, **options)
                except (YieldBoard, TimeoutError):
                    # A slow or unresponsive source must not be requeued forever.
                    if progress is not None and progress.offset > start_offset:
                        checkpoint = True
                    else:
                        result["error"] = "connection_failed"
                except BoardError as exc:
                    result["error"] = str(exc)
                except (httpx.HTTPError, OSError):
                    result["error"] = "connection_failed"
                except (ValueError, RecursionError):
                    result["error"] = "invalid_response"
            workday_continue = (
                "error" not in result and workday_state is not None and workday_state.pending > 0
            )
            if workday_continue and workday_state.fetched == 0:
                workday_continue = False
                result["error"] = "connection_failed"
            async with factory.begin() as db:
                run = await db.get(DiscoveryRun, uid, with_for_update=True)
                if run.status != "running" or run.attempts != attempt:
                    return
                if checkpoint:
                    run.dayforce_progress = progress.snapshot(board)
                    run.status = "queued"
                    run.attempts -= 1
                    return
                if progress is not None:
                    run.dayforce_progress = None
                if workday_continue:
                    # Persisted rows act as the checkpoint for the next slice.
                    added, _, _ = await store_board(db, owner, board, jobs, complete=False)
                    report["new"] += added
                    report["workday_new"] = previous + added
                    run.report = report
                    run.status = "queued"
                    run.attempts -= 1
                    return
                if "error" not in result:
                    complete = not skipped and not is_search and (
                        workday_state is None or workday_state.complete
                    )
                    seen_at = datetime.now(UTC)
                    added, count, expired = await store_board(
                        db, owner, board, jobs, complete=complete, now=seen_at
                    )
                    result.update(
                        new=previous + added, seen=count, skipped=skipped, expired=expired
                    )
                    if is_search:
                        result["incomplete"] = tags.get("incomplete", 0)
                    report["new"] += added
                    report["seen"] += count
                report["results"].append(result)
                run.report = report
                # Yield long lists back to ARQ before the worker timeout.
                resume = time.monotonic() >= deadline
                if resume:
                    run.status = "queued"
                    run.attempts -= 1
            if "error" not in result and not is_search and workday_state is None:
                key = (owner, board.url, board.name)
                if tags and not skipped and count:
                    reader.validators[key] = Snapshot(tags, seen_at, count)
                else:
                    reader.validators.pop(key, None)
            if resume:
                return
    # Rank saved listings even if a remote source is temporarily unavailable.
    # Leave room for a 70s slice and one last extraction (up to 195s).
    try:
        if time.monotonic() > deadline - 30 and await fast_enabled(factory, owner):
            report["ranking"] = {"resume": True}
        else:
            unranked_only = report.get("unranked_only", False)
            result = await rank(
                factory,
                owner,
                ctx.get("settings"),
                unranked_only=unranked_only,
                progress=report.setdefault("ranking_progress", {}),
                preview=report.get("preview", False),
                run_id=uid,
            )
            report["ranking"] = result
    except Exception:
        report["ranking"] = {"fallback": "ranking_failed"}
    async with factory.begin() as db:
        run = await db.get(DiscoveryRun, uid, with_for_update=True)
        if run and run.status == "running" and run.attempts == attempt:
            ranking = report["ranking"]
            # A stop or settings change can preempt a slice before it rebuilds
            # the queue. Keep the last coherent snapshot in that case.
            previous = (run.report or {}).get("ranking") or {}
            if previous.get("mode") == "opportunity" and "reviewed" not in ranking:
                ranking = report["ranking"] = {
                    **previous,
                    "resume": bool(ranking.get("resume")),
                    "fallback": ranking.get("fallback"),
                }
            if run.error_code == "stop_requested":
                run.error_code = None
                if (
                    ranking.pop("resume", None)
                    or ranking.get("pending")
                    or ranking.get("fallback") == "profile_changed"
                ):
                    ranking["fallback"] = "stopped"
            if not ranking.get("resume"):
                report.pop("ranking_progress", None)
                if (
                    ranking.get("fallback") == "budget"
                    and ranking.get("cap")
                    in {
                        "max_daily_requests",
                        "max_daily_tokens",
                        "daily_usd_cap",
                        "discovery_requests",
                        "discovery_cost",
                    }
                ) or (
                    ranking.get("overflow") and ranking.get("fallback") in (None, "skipped_jobs")
                ):
                    report["resume_daily"] = not ranking.get("manual") and bool(
                        await db.scalar(
                            select(User.matching["resume_daily"].as_boolean()).where(
                                User.id == owner
                            )
                        )
                    )
                successful = [r["target"] for r in report["results"] if "seen" in r]
                if successful and not ranking.get("fallback"):
                    report["coverage"] = await run_coverage(db, run, successful)
            run.report = report
            run.dayforce_progress = None
            if report["ranking"].get("resume"):
                run.status = "queued"
                run.attempts -= 1
                return
            failed = sum("error" in item for item in report["results"])
            searched = sum(not item.get("excluded") for item in report["results"])
            if rerank:
                run.error_code = None
            elif not searched:
                run.error_code = "no_enabled_sources"
            elif failed == searched:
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


async def store_board(db, owner, board, jobs, *, complete=True, now=None):
    """One transaction per source, including its run checkpoint and missing counters."""
    now = now or datetime.now(UTC)
    scope = (Listing.user_id == owner, Listing.board_url == board.url)
    if jobs is None:
        # Conditional requests are used only after a complete nonempty snapshot.
        seen = await db.execute(
            update(Listing).where(*scope, Listing.misses == 0).values(last_seen_at=now)
        )
        expired = await age(db, (*scope, Listing.misses > 0))
        return 0, seen.rowcount, expired

    seen_only = [key for key, job in jobs.items() if job is None]
    fetched = {key: job for key, job in jobs.items() if job is not None}
    known = (
        await db.execute(
            select(Listing.external_id, Listing.id, Listing.group_id, Listing.match_key).where(
                *scope
            )
        )
    ).all()
    existing = {row.external_id: row.id for row in known}
    occupied = {row.group_id for row in known}
    keys = {key: bucket(job) for key, job in fetched.items()}
    # Session 3 rows receive their first comparison on their next successful sighting.
    # Keep any decisions made on pre-migration groups before the first refresh.
    ungrouped = {row.external_id for row in known if row.match_key is None}
    if ungrouped:
        reviewed = set(
            await db.scalars(select(ListingReview.group_id).where(ListingReview.user_id == owner))
        )
        ungrouped.difference_update(row.external_id for row in known if row.group_id in reviewed)
    fresh = [key for key in fetched if key not in existing or key in ungrouped]
    exact = {}
    candidates = {}
    if fresh:
        query = select(Listing).where(
            Listing.user_id == owner,
            Listing.board_url != board.url,
            or_(
                Listing.canonical_url_hash.in_([fetched[k].identity() for k in fresh]),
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
    changes = {}
    for key, job in fetched.items():
        identity = job.identity()
        values = dict(
            description_blocks=getattr(job, "description_blocks", None),
            posting=job.model_dump(mode="json", exclude_none=True),
            canonical_url_hash=identity,
            last_seen_at=now,
            misses=0,
            expires_at=getattr(job, "expires_at", None),
            source_metadata=getattr(job, "source_metadata", None),
            match_key=keys[key],
            search_text=" ".join(
                [job.title, job.company, job.location or "", *job.locations, job.work_mode or ""]
            ).casefold(),
        )
        if key in existing and key not in ungrouped:
            changes[key] = dict(id=existing[key], **values)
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
            changes[key] = dict(id=existing[key], **values)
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
        # Compare in bounded pages so we don't retain a second board's worth of text.
        # Include excluded posting fields (metadata, expiry and description blocks).
        rows = await db.stream(
            select(
                Listing.external_id,
                Listing.posting,
                Listing.description_blocks,
                Listing.source_metadata,
                Listing.expires_at,
                Listing.canonical_url_hash,
                Listing.match_key,
                Listing.search_text,
            )
            .where(*scope, Listing.external_id.in_(changes))
            .execution_options(yield_per=64)
        )
        async for old in rows:
            values = changes[old.external_id]
            if (
                "group_id" not in values
                and old.posting == values["posting"]
                and old.description_blocks == values["description_blocks"]
                and old.source_metadata == values["source_metadata"]
                and (utc(old.expires_at) if old.expires_at else None) == values["expires_at"]
                and old.canonical_url_hash == values["canonical_url_hash"]
                and old.match_key == values["match_key"]
                and old.search_text == values["search_text"]
            ):
                seen_only.append(old.external_id)
                del changes[old.external_id]
    if changes:
        await db.execute(update(Listing), list(changes.values()))
    if seen_only:
        await db.execute(
            update(Listing)
            .where(*scope, Listing.external_id.in_(seen_only))
            .values(last_seen_at=now, misses=0)
        )
    expired = await age(db, (*scope, Listing.external_id.not_in(list(jobs)))) if complete else 0
    return added, len(jobs), expired


async def age(db, scope):
    # Update older misses first so one run advances each record exactly once.
    result = await db.execute(update(Listing).where(*scope, Listing.misses == 2).values(misses=3))
    await db.execute(
        update(Listing).where(*scope, Listing.misses < 2).values(misses=Listing.misses + 1)
    )
    return result.rowcount
