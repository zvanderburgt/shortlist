"""Per-user discovery preferences. Only parse known public board links locally."""

import asyncio
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal, get_args

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import (
    DiscoveryExtraction,
    DiscoveryRun,
    HandledPosting,
    Listing,
    ListingGap,
    ListingReview,
    LlmRun,
    SourceSchedule,
    User,
)
from app.db.session import get_db
from app.jobs import (
    adzuna,
    finder,
    gaps,
    handled,
    priorities,
    ranking_diagnostics,
    suggestions,
    workspace,
)
from app.jobs import search as search_api
from app.jobs.discovery import (
    ACTIVE,
    HEALTH_KEY,
    effective_key,
    profile_rules,
    queue_run,
    schedule_rows,
    source_scope,
    utc,
)
from app.jobs.extraction import DiscoveryScoring, preferences
from app.jobs.opportunity import failure_code
from app.jobs.sources import CATALOG, HOSTS, Preferences, Schedule, Source, Sources, SourceSettings
from app.llm.connection import account_settings
from app.llm.ledger import LlmBudgetLedger

router = APIRouter(prefix="/api/sources", tags=["sources"])
local_router = APIRouter(prefix="/api/sources", tags=["sources"])


async def view(db: AsyncSession, user: User, overrides) -> Sources:
    prefs = SourceSettings(**(user.discovery_preferences or {}), overrides=overrides)
    profile = await profile_rules(db, user.id)
    scope, _ = source_scope(prefs, profile, search_key=bool(user.search_secret))
    return Sources(
        preferences=prefs,
        scope=scope,
        target_profile=profile,
        catalog=CATALOG,
        hosts=HOSTS,
        search_key=bool(user.search_secret),
    )


@router.get("")
async def sources(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Sources:
    owner = (
        await db.scalars(
            select(User).where(User.id == user.id).execution_options(populate_existing=True)
        )
    ).one()
    return await view(db, owner, await schedule_rows(db, owner.id))


@router.get("/suggestions")
async def suggested_sources(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    owner = await db.get(User, user.id, populate_existing=True)
    return await suggestions.suggest(
        db, owner.id, Preferences.model_validate(owner.discovery_preferences or {})
    )


@router.put("")
async def save_sources(
    body: SourceSettings, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Sources:
    owner = (
        await db.scalars(
            select(User)
            .where(User.id == user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).one()
    current = Preferences.model_validate(owner.discovery_preferences or {})
    if current.version != body.version:
        raise HTTPException(409, "Source settings changed. Reopen Sources and try again.")
    now = datetime.now(UTC)
    if current.schedule != body.schedule:
        owner.next_discovery_at = body.schedule.next_after(now)
    rows = await schedule_rows(db, owner.id)
    requested = (
        body.overrides
        if "overrides" in body.model_fields_set
        else {key: Schedule.model_validate(row) for key, row in rows.items()}
    )
    valid = (
        set(get_args(Source))
        | {board.url for board in [*CATALOG, *body.followed]}
        | {item.url for item in body.searches}
    )
    if requested.keys() - valid - rows.keys():
        raise HTTPException(422, "Choose a provider, feed or saved board URL.")
    for target, row in rows.items():
        if target not in requested or target not in valid:
            await db.delete(row)
    for target, schedule in requested.items():
        if target not in valid:
            continue
        row = rows.get(target)
        if row is None:
            row = SourceSchedule(user_id=owner.id, target=target)
            db.add(row)
        elif Schedule.model_validate(row) == schedule:
            continue
        row.enabled, row.recurrence = schedule.enabled, schedule.recurrence
        row.at, row.timezone = schedule.at, schedule.timezone
        row.next_at = schedule.next_after(now)
    owner.discovery_preferences = body.model_copy(
        update={"version": current.version + 1}
    ).model_dump(exclude={"overrides"})
    result = await view(db, owner, {key: value for key, value in requested.items() if key in valid})
    await db.commit()
    return result


@router.post("/runs", status_code=202)
async def run_now(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner = await db.get(User, user.id, with_for_update=True, populate_existing=True)
    run = await queue_run(db, owner, "manual", datetime.now(UTC))
    await db.commit()
    return {"id": run.id}


async def worker_status(settings: Settings):
    try:
        async with asyncio.timeout(1), Redis.from_url(settings.redis_url) as redis:
            return "online" if await redis.exists(HEALTH_KEY) else "offline"
    except (RedisError, OSError, TimeoutError):
        return "queue_unavailable"


@router.get("/runs")
async def activity(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    state = await worker_status(settings)
    owner = await db.get(User, user.id, populate_existing=True)
    prefs = Preferences.model_validate(owner.discovery_preferences or {})
    rows = await schedule_rows(db, owner.id)
    cursors = {target: utc(row.next_at) if row.next_at else None for target, row in rows.items()}
    default = utc(owner.next_discovery_at) if owner.next_discovery_at else None
    profile = await profile_rules(db, owner.id)
    scope, boards = source_scope(prefs, profile, search_key=bool(owner.search_secret))
    effective = {effective_key(board, rows) for board in boards}
    upcoming = []
    for key in effective:
        at = cursors.get(key, default)
        if at:
            zone = rows[key].timezone if key else prefs.schedule.timezone
            upcoming.append((at, zone))
    next_at, next_zone = min(upcoming, default=(None, None))
    recent = await db.scalars(
        select(DiscoveryRun)
        .where(DiscoveryRun.user_id == user.id)
        .order_by(DiscoveryRun.queued_at.desc())
        .limit(20)
    )
    recent = list(recent)
    # Old reports only kept the fallback. One active discovery per owner lets
    # us show the last attempt in that window as context, never as proven cause.
    legacy = []
    for row in recent:
        ranking = (row.report or {}).get("ranking") or {}
        if (
            row.status == "partial"
            and ranking.get("mode") == "opportunity"
            and ranking.get("fallback") == "fast_unavailable"
            and not ranking.get("fast_error")
        ):
            legacy.append(row.id)
    last_errors = {}
    if legacy:
        last_code = (
            select(LlmRun.error_code)
            .where(
                LlmRun.user_id == DiscoveryRun.user_id,
                LlmRun.task_type == "discovery_opportunity",
                LlmRun.status != "budget_blocked",
                LlmRun.created_at.between(DiscoveryRun.queued_at, DiscoveryRun.finished_at),
            )
            .order_by(LlmRun.created_at.desc())
            .limit(1)
            .scalar_subquery()
        )
        for uid, code in await db.execute(
            select(DiscoveryRun.id, last_code).where(
                DiscoveryRun.id.in_(legacy), DiscoveryRun.user_id == user.id
            )
        ):
            if code:
                last_errors[uid] = failure_code(code)
    scoring = preferences(owner.matching)
    allowance = None
    if scoring.mode == "fast":
        try:
            cfg = account_settings(owner, settings)
        except (InvalidToken, ValueError, KeyError, OSError):
            # Keep history available without reporting server defaults as the user's limits.
            pass
        else:
            allowance = await LlmBudgetLedger.discovery_allowance(db, user.id, cfg, scoring)
    return {
        "scope": scope,
        "fast_enabled": scoring.mode == "fast",
        "allowance": allowance,
        "worker": state,
        "next_at": next_at,
        "next_timezone": next_zone,
        "default_next_at": default,
        "cursors": cursors,
        "runs": [
            dict(
                id=row.id,
                trigger=row.trigger,
                status=row.status,
                last_fast_error=last_errors.get(row.id),
                queued_at=row.queued_at,
                started_at=row.started_at,
                finished_at=row.finished_at,
                attempts=row.attempts,
                report={k: v for k, v in row.report.items() if k != "ranking_progress"}
                if row.report
                else row.report,
                error_code=row.error_code,
            )
            for row in recent
        ],
    }


@router.get("/runs/{run_id}/diagnostics")
async def run_diagnostics(
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    run = await db.scalar(
        select(DiscoveryRun).where(DiscoveryRun.id == run_id, DiscoveryRun.user_id == user.id)
    )
    if not run:
        raise HTTPException(404, "Run not found.")
    response.headers["Cache-Control"] = "private, no-store"
    return await ranking_diagnostics.export(db, run)


async def active_run(db: AsyncSession, owner):
    return await db.scalar(
        select(DiscoveryRun.id)
        .where(DiscoveryRun.user_id == owner, DiscoveryRun.status.in_(ACTIVE))
        .limit(1)
    )


@local_router.get("/listings")
async def listings(
    listing_id: uuid.UUID | None = None,
    q: str = Query("", max_length=120),
    offset: int = Query(0, ge=0),
    view: workspace.View = "inbox",
    decision: Literal["match", "watch", "reject"] | None = None,
    source: Source | None = None,
    work_mode: Literal["remote", "hybrid", "onsite"] | None = None,
    fit: Literal[
        "all",
        "location",
        "eligible",
        "filtered",
        "pending",
        "queued",
        "deferred",
        "retry",
        "awaiting",
    ] = "all",
    min_fit: int | None = Query(None, ge=0, le=100),
    sort: Literal["fit", "priority", "qualification", "desirability", "newest", "company"] = "fit",
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Check first so a run finishing during the page query still triggers a final refresh.
    active = await active_run(db, user.id)
    page = await workspace.page(
        db,
        user.id,
        view,
        q,
        source,
        work_mode,
        fit,
        min_fit,
        sort,
        offset,
        decision,
        active_run=active,
        listing_id=listing_id,
    )
    return page | {"run_active": active is not None}


@router.delete("/listings", status_code=204)
async def clear_listings(
    confirm: Literal["all"],
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Serialize with run creation and review changes. A running worker may be
    # between transactions fetching a board or extracting posting facts.
    owner = user.id
    await db.scalar(select(User.id).where(User.id == owner).with_for_update())
    if await active_run(db, owner):
        raise HTTPException(409, "Wait for discovery and ranking to finish, then try again.")
    (await db.get(User, owner)).opportunity_state = None
    for model in (ListingReview, ListingGap, DiscoveryExtraction, Listing):
        await db.execute(delete(model).where(model.user_id == owner))
    await db.commit()


@router.put("/listings/{listing_id}/review")
async def review_listing(
    listing_id: uuid.UUID,
    body: workspace.Decision,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await workspace.decide(db, user.id, [listing_id], body)


@router.put("/listings/reviews")
async def review_listings(
    body: workspace.BulkDecision,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await workspace.decide(db, user.id, body.ids, body)


def update_search_key(owner, secret, version=None):
    # The key and source settings share a revision: either can activate paid searches.
    prefs = owner.discovery_preferences or {}
    current = prefs.get("version", 0)
    if version is not None and current != version:
        raise HTTPException(409, "Source settings changed. Reopen Sources and try again.")
    owner.search_secret = secret
    owner.discovery_preferences = {**prefs, "version": current + 1}


@router.put("/search-key")
async def save_search_key(
    body: search_api.SearchKeyUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    try:
        key = search_api.validate_key(body.api_key)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    owner = await db.get(User, user.id, with_for_update=True, populate_existing=True)
    update_search_key(owner, search_api.seal(settings, owner.id, key), body.version)
    await db.commit()
    return {"search_key": True}


@router.delete("/search-key")
async def clear_search_key(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    owner = await db.get(User, user.id, with_for_update=True, populate_existing=True)
    update_search_key(owner, None)
    await db.commit()
    return {"search_key": False}


@router.post("/find")
async def find_company_board(
    body: finder.FindRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> finder.FindResponse:
    owner = await db.get(User, user.id, populate_existing=True)
    prefs = Preferences.model_validate(owner.discovery_preferences or {})
    key = None
    if body.use_search and owner.search_secret:
        try:
            key = search_api.unseal(settings, owner)
        except Exception:
            key = None
    # Finish DB reads before starting bounded outbound probes.
    await db.rollback()
    try:
        async with asyncio.timeout(finder.TOTAL_TIMEOUT), finder.FIND_LOCK:
            return await finder.find_boards(body, prefs, search_key=key)
    except TimeoutError:
        raise HTTPException(504, "Board search timed out. Try again shortly.") from None


@router.post("/adzuna")
async def search_canada(body: adzuna.Search, user: User = Depends(get_current_user)):
    try:
        return {"items": await adzuna.search(body)}
    except adzuna.SearchError as exc:
        raise HTTPException(502, str(exc)) from None


@router.put("/priorities")
async def save_priorities(
    body: priorities.Priorities,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await db.execute(
        update(User)
        .where(User.id == user.id)
        .values(ranking_priorities=None if body.preset == "legacy" else body.model_dump())
    )
    await db.commit()
    return body


@router.get("/matching")
async def matching(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    raw = await db.scalar(select(User.matching).where(User.id == user.id))
    return {"config": preferences(raw)}


@router.put("/matching")
async def save_matching(
    body: DiscoveryScoring,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(User, user.id, with_for_update=True, populate_existing=True)
    if not body.opportunity_review or body.mode != "fast":
        body.compare_shared_passages = False
        row.opportunity_state = None
        if (row.matching or {}).get("opportunity_review"):
            await db.execute(
                update(Listing)
                .where(
                    Listing.user_id == row.id,
                    Listing.fit_detail["mode"].as_string() == "opportunity",
                )
                .values(fit=None, fit_detail=None)
            )
    row.matching = body.model_dump(mode="json")
    row.embedding_secret = None
    await db.commit()
    return body


@router.post("/listings/{listing_id}/opportunity", status_code=202)
async def full_review(
    listing_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    owner = await db.get(User, user.id, with_for_update=True, populate_existing=True)
    config = preferences(owner.matching)
    if config.mode != "fast" or not config.opportunity_review:
        raise HTTPException(409, "Enable opportunity review first.")
    if await active_run(db, owner.id):
        raise HTTPException(409, "Wait for the active ranking to finish.")
    row = await db.scalar(
        select(Listing).where(
            Listing.id == listing_id,
            Listing.user_id == owner.id,
            Listing.available(datetime.now(UTC)),
        )
    )
    if not row or (row.fit_detail or {}).get("mode") != "opportunity":
        raise HTTPException(404, "Eligible posting not found.")
    run = await queue_run(db, owner, "ranking", datetime.now(UTC))
    run.report = {**run.report, "ranking_progress": {"manual_review": str(listing_id)}}
    await db.commit()
    return {"id": run.id}


@router.post("/rank", status_code=202)
async def rank_existing(
    unranked_only: bool = False,
    preview: bool = False,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    owner = await db.get(User, user.id, with_for_update=True, populate_existing=True)
    if preview and await active_run(db, owner.id):
        raise HTTPException(409, "Wait for the current run to finish before previewing.")
    run = await queue_run(
        db, owner, "ranking", datetime.now(UTC), unranked_only=unranked_only, preview=preview
    )
    await db.commit()
    return {"id": run.id}


@router.post("/runs/{run_id}/stop", status_code=204)
async def stop_ranking(
    run_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    owner = await db.get(User, user.id, with_for_update=True, populate_existing=True)
    run = await db.scalar(
        select(DiscoveryRun)
        .where(
            DiscoveryRun.id == run_id,
            DiscoveryRun.user_id == user.id,
            DiscoveryRun.status.in_(ACTIVE),
        )
        .with_for_update()
    )
    if not run or (run.trigger != "ranking" and not (run.report or {}).get("ranking")):
        raise HTTPException(409, "No active ranking to stop.")
    report = run.report or {}
    if owner.opportunity_state and not (
        report.get("unranked_only")
        or report.get("preview")
        or report.get("ranking_progress", {}).get("manual_review")
    ):
        owner.opportunity_state = {
            k: v for k, v in owner.opportunity_state.items() if k != "resume_after"
        }
    if run.status == "queued":
        report = dict(run.report or {})
        report.pop("ranking_progress", None)
        ranking = dict(report.get("ranking", {}), fallback="stopped")
        ranking.pop("resume", None)
        run.report = report | {"ranking": ranking}
        run.status = "partial"
        run.finished_at = datetime.now(UTC)
    else:
        run.error_code = "stop_requested"
    await db.commit()


@local_router.get("/gaps")
async def gap_history(
    start: date | None = None,
    end: date | None = None,
    still_missing: bool = False,
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if start and end and end < start:
        raise HTTPException(422, "End date must be on or after start date.")
    first = datetime.combine(start, time.min, UTC) if start else None
    until = (
        datetime.combine(end + timedelta(days=1), time.min, UTC) if end and end < date.max else None
    )
    return {
        "items": await gaps.report(db, user.id, first, until, limit, still_missing),
        "goals": await gaps.goals(db, user.id),
    }


@router.put("/gaps/goal")
async def update_goal(
    body: gaps.GoalUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await gaps.set_goal(db, user.id, body)


@router.get("/handled")
async def handled_records(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    rows = await db.scalars(
        select(HandledPosting)
        .where(HandledPosting.user_id == user.id)
        .order_by(HandledPosting.kind, HandledPosting.label, HandledPosting.id)
    )
    return [
        dict(id=row.id, kind=row.kind, value=row.label, board_url=row.board_url) for row in rows
    ]


@router.post("/handled")
async def review_handled(
    body: handled.ImportRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await handled.review(db, user.id, body)


@router.delete("/handled/{record_id}", status_code=204)
async def remove_handled(
    record_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    result = await db.execute(
        delete(HandledPosting).where(
            HandledPosting.user_id == user.id, HandledPosting.id == record_id
        )
    )
    if not result.rowcount:
        raise HTTPException(404, "External record not found.")
    await db.commit()
