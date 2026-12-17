"""Per-user discovery preferences. Only parse known public board links locally."""

import asyncio
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal, get_args

from fastapi import APIRouter, Depends, HTTPException, Query
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db_session_factory
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import DiscoveryRun, HandledPosting, Listing, SourceSchedule, User
from app.db.session import get_db
from app.jobs import adzuna, embeddings, gaps, handled, local_model, ranking, workspace
from app.jobs.discovery import HEALTH_KEY, effective_key, queue_run, schedule_rows, selected, utc
from app.jobs.sources import CATALOG, HOSTS, Preferences, Schedule, Source, Sources, SourceSettings
from app.llm.errors import BudgetExceededError
from app.llm.vault import cipher

router = APIRouter(prefix="/api/sources", tags=["sources"])
local_router = APIRouter(prefix="/api/sources", tags=["sources"])


def view(user: User, overrides) -> Sources:
    return Sources(
        preferences=SourceSettings(**(user.discovery_preferences or {}), overrides=overrides),
        catalog=CATALOG,
        hosts=HOSTS,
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
    return view(owner, await schedule_rows(db, owner.id))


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
    valid = set(get_args(Source)) | {board.url for board in [*CATALOG, *body.followed]}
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
    result = view(owner, {key: value for key, value in requested.items() if key in valid})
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
    effective = {effective_key(board, rows) for board in selected(prefs)}
    upcoming = []
    for key in effective or {None}:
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
    return {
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
                queued_at=row.queued_at,
                started_at=row.started_at,
                finished_at=row.finished_at,
                attempts=row.attempts,
                report=row.report,
                error_code=row.error_code,
            )
            for row in recent
        ],
    }


@local_router.get("/listings")
async def listings(
    q: str = Query("", max_length=120),
    offset: int = Query(0, ge=0),
    view: workspace.View = "inbox",
    decision: Literal["match", "watch", "reject"] | None = None,
    source: Source | None = None,
    work_mode: Literal["remote", "hybrid", "onsite"] | None = None,
    fit: Literal["all", "eligible", "filtered", "pending"] = "all",
    min_fit: int | None = Query(None, ge=0, le=100),
    sort: Literal["fit", "newest", "company"] = "fit",
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await workspace.page(
        db, user.id, view, q, source, work_mode, fit, min_fit, sort, offset, decision
    )


@router.put("/listings/{listing_id}/review")
async def review_listing(
    listing_id: uuid.UUID,
    body: workspace.Decision,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await workspace.decide(db, user.id, listing_id, body.state, body.dismissal)


@router.post("/adzuna")
async def search_canada(body: adzuna.Search, user: User = Depends(get_current_user)):
    try:
        return {"items": await adzuna.search(body)}
    except adzuna.SearchError as exc:
        raise HTTPException(502, str(exc)) from None


@router.get("/matching")
async def matching(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    row = await db.get(User, user.id)
    config = (row.matching if row else None) or {"mode": "off"}
    preview = (await ranking.context(db, user.id)).preview
    sample = await db.scalar(
        select(Listing.posting)
        .where(Listing.user_id == user.id, Listing.available(datetime.now(UTC)))
        .order_by(Listing.fit.desc().nulls_last(), Listing.id)
        .limit(1)
    )
    return {
        "config": config,
        "preview": preview,
        "hash": embeddings.digest(preview),
        "sample": ranking.excerpt(sample) if sample else None,
        "endpoints": embeddings.ENDPOINTS,
        "go_rates": embeddings.GO_RATES,
        "connections": embeddings.saved_connections(row, settings) if row else [],
    }


@router.put("/matching")
async def save_matching(
    body: embeddings.Matching,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
    factory=Depends(get_db_session_factory),
):
    owner = user.id
    config = {"mode": body.mode}
    secret = None
    if body.mode == "local":
        config.update(provider="local", model=local_model.MODEL, dimensions=64)
    if body.mode == "cloud":
        preview = (await ranking.context(db, owner)).preview
        if not body.consent or not preview or embeddings.digest(preview) != body.approved_hash:
            raise HTTPException(409, "Review and approve your current profile preview first.")
        if body.provider == "go" and embeddings.GO_RATES.get(body.model) != body.price:
            raise HTTPException(422, "Refresh the OpenCode Go model list and price.")
        if body.price <= 0:
            raise HTTPException(422, "Enter an embedding key and a positive input price.")
        raw_key = body.key.get_secret_value().strip()
        if body.saved_id:
            if raw_key:
                raise HTTPException(422, "Choose a saved connection or enter a separate API key.")
            owner_row = await db.get(User, owner)
            key = (
                embeddings.saved_connection_key(owner_row, settings, body.saved_id, body.provider)
                if owner_row
                else None
            )
            if not key:
                raise HTTPException(
                    422, "Saved connection unavailable. Refresh settings or enter an API key."
                )
        else:
            key = raw_key
            if not key or not key.isascii() or not key.isprintable() or " " in key:
                raise HTTPException(422, "Enter an embedding key and a positive input price.")
        config.update(
            provider=body.provider,
            model=body.model,
            price=body.price,
            approved_hash=body.approved_hash,
        )
        if body.saved_id:
            config["saved_id"] = body.saved_id
        await db.commit()
        try:
            if not body.saved_id:
                secret = cipher(settings, create=True).encrypt(key.encode()).decode()
            result = await embeddings.cloud(
                factory, settings, owner, config, key, ["Shortlist connection test"]
            )
        except BudgetExceededError as exc:
            raise HTTPException(429, str(exc)) from None
        except Exception:
            raise HTTPException(
                502, "Embedding test failed. Check provider, key and model."
            ) from None
        config["dimensions"] = len(result[0])
    row = await db.get(User, owner, with_for_update=True, populate_existing=True)
    row.matching = config
    row.embedding_secret = secret
    await db.commit()
    return config


@router.post("/rank", status_code=202)
async def rank_existing(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner = await db.get(User, user.id, with_for_update=True, populate_existing=True)
    run = await queue_run(db, owner, "ranking", datetime.now(UTC))
    await db.commit()
    return {"id": run.id}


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
    return {"items": await gaps.report(db, user.id, first, until, limit, still_missing)}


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
