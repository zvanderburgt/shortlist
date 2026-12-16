"""Per-user discovery preferences. Only parse known public board links locally."""

import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import DiscoveryRun, User
from app.db.session import get_db
from app.jobs.discovery import HEALTH_KEY, queue_run
from app.jobs.sources import CATALOG, HOSTS, Preferences, Sources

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
