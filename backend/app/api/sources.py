"""Per-user discovery preferences. Only parse known public board links locally."""

import asyncio
from datetime import UTC, datetime
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db_session_factory
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import DiscoveryRun, Job, Listing, User
from app.db.session import get_db
from app.jobs import adzuna, embeddings, local_model, ranking
from app.jobs.discovery import HEALTH_KEY, queue_run
from app.jobs.feeds import FEEDS
from app.jobs.sources import CATALOG, HOSTS, Preferences, Sources
from app.llm.errors import BudgetExceededError
from app.llm.vault import cipher

router = APIRouter(prefix="/api/sources", tags=["sources"])


def view(user: User) -> Sources:
    return Sources(
        preferences=Preferences.model_validate(user.discovery_preferences or {}),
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
    return view(owner)


@router.put("")
async def save_sources(
    body: Preferences, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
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
    if current.schedule != body.schedule:
        owner.next_discovery_at = body.schedule.next_after(datetime.now(UTC))
    owner.discovery_preferences = body.model_copy(
        update={"version": current.version + 1}
    ).model_dump()
    result = view(owner)
    await db.commit()
    return result


@router.post("/runs", status_code=202)
async def run_now(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner = (await db.scalars(select(User).where(User.id == user.id).with_for_update())).one()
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
    next_at = await db.scalar(select(User.next_discovery_at).where(User.id == user.id))
    recent = await db.scalars(
        select(DiscoveryRun)
        .where(DiscoveryRun.user_id == user.id)
        .order_by(DiscoveryRun.queued_at.desc())
        .limit(20)
    )
    return {
        "worker": state,
        "next_at": next_at,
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


@router.get("/listings")
async def listings(
    q: str = Query("", max_length=120),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Page unranked postings without loading all descriptions on workspace startup."""
    ranked = (
        select(Listing.group_id)
        .join(Job, Job.canonical_url_hash == Listing.canonical_url_hash)
        .where(Job.user_id == user.id, Listing.user_id == user.id)
    )
    query = select(
        Listing.id,
        func.row_number()
        .over(
            partition_by=Listing.group_id,
            order_by=(Listing.misses, Listing.first_seen_at, Listing.id),
        )
        .label("position"),
    ).where(Listing.user_id == user.id, Listing.misses < 3, Listing.group_id.not_in(ranked))
    for term in q.casefold().split()[:10]:
        query = query.where(Listing.search_text.contains(term, autoescape=True))
    grouped = query.subquery()
    rows = list(
        await db.scalars(
            select(Listing)
            .join(grouped, Listing.id == grouped.c.id)
            .where(grouped.c.position == 1)
            .order_by(Listing.fit.desc().nulls_last(), Listing.first_seen_at.desc(), Listing.id)
            .offset(offset)
            .limit(11)
        )
    )
    hosts = {**HOSTS, **{urlsplit(f.url).hostname: f.name for f in FEEDS}}
    links = {}
    if rows:
        for group, board, url in await db.execute(
            select(Listing.group_id, Listing.board_url, Listing.posting["url"].as_string()).where(
                Listing.user_id == user.id,
                Listing.misses < 3,
                Listing.group_id.in_([r.group_id for r in rows]),
            )
        ):
            links.setdefault(group, []).append(
                dict(source=hosts[urlsplit(board).hostname], url=url)
            )
    return {
        "more": len(rows) > 10,
        "items": [
            {
                "id": row.id,
                "posting": row.posting,
                "fit": row.fit,
                "fit_detail": row.fit_detail,
                "last_seen": row.last_seen_at,
                "source": hosts[urlsplit(row.board_url).hostname],
                "links": links[row.group_id],
            }
            for row in rows[:10]
        ],
    }


@router.post("/adzuna")
async def search_canada(body: adzuna.Search, user: User = Depends(get_current_user)):
    try:
        return {"items": await adzuna.search(body)}
    except adzuna.SearchError as exc:
        raise HTTPException(502, str(exc)) from None


@router.get("/matching")
async def matching(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    config = await db.scalar(select(User.matching).where(User.id == user.id)) or {"mode": "off"}
    preview = (await ranking.context(db, user.id))[3]
    sample = await db.scalar(
        select(Listing.posting)
        .where(Listing.user_id == user.id, Listing.misses < 3)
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
        preview = (await ranking.context(db, owner))[3]
        if not body.consent or not preview or embeddings.digest(preview) != body.approved_hash:
            raise HTTPException(409, "Review and approve your current profile preview first.")
        if body.provider == "go" and embeddings.GO_RATES.get(body.model) != body.price:
            raise HTTPException(422, "Refresh the OpenCode Go model list and price.")
        key = body.key.get_secret_value().strip()
        if not key or not key.isascii() or not key.isprintable() or " " in key or body.price <= 0:
            raise HTTPException(422, "Enter an embedding key and a positive input price.")
        config.update(
            provider=body.provider,
            model=body.model,
            price=body.price,
            approved_hash=body.approved_hash,
        )
        await db.commit()
        try:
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
    owner = await db.get(User, user.id, with_for_update=True)
    run = await queue_run(db, owner, "ranking", datetime.now(UTC))
    await db.commit()
    return {"id": run.id}
