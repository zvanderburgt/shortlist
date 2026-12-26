"""Reattachable résumé builds. Only an explicit POST starts provider work."""

import asyncio
import uuid
from datetime import UTC, datetime

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.db.models import ResumeBuild as Build
from app.db.models import User
from app.db.session import get_db

router = APIRouter(prefix="/api/jobs", tags=["builds"])
# Shortlist runs one API worker. A restarted worker cannot finish an old call.
INSTANCE = uuid.uuid4()


class Progress(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    job_id: uuid.UUID
    stage: str
    status: str
    variant_id: uuid.UUID | None
    error: str | None
    created_at: datetime


def active(uid, key):
    return (
        Build.id == key,
        Build.user_id == uid,
        Build.instance == INSTANCE,
        Build.status == "running",
    )


async def advance(db, uid, key, **changes):
    result = await db.execute(update(Build).where(*active(uid, key)).values(**changes))
    if not result.rowcount:
        raise HTTPException(409, "Build cancelled.")


async def latest(db, uid, job_id):
    query = (
        select(Build)
        .where(Build.user_id == uid, Build.job_id == job_id)
        .order_by(Build.created_at.desc(), Build.id.desc())
        .limit(1)
    )
    row = await db.scalar(query)
    if row and row.status == "running" and row.instance != INSTANCE:
        row.status = "interrupted"
        row.error = "Server restarted. Check Usage before choosing to build again."
        await db.commit()
    return row


@router.get("/{job_id}/builds/latest")
async def status(
    job_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    row = await latest(db, user.id, job_id)
    return {"build": Progress.model_validate(row) if row else None}


@router.post("/{job_id}/builds/{key}/cancel", response_model=Progress)
async def cancel(
    job_id: uuid.UUID,
    key: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.scalar(
        select(Build)
        .where(Build.user_id == user.id, Build.id == key, Build.job_id == job_id)
        .with_for_update()
    )
    if not row:
        raise HTTPException(404, "Build not found.")
    if row.status == "running":
        row.status = "cancelled"
        await db.commit()
    return row


async def start(db, uid, job_id, factory, background, generate):
    existing = await latest(db, uid, job_id)
    if existing and existing.status == "running":
        return existing
    row = Build(
        user_id=uid,
        job_id=job_id,
        instance=INSTANCE,
        status="running",
        stage="writer",
        created_at=datetime.now(UTC),
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if current := await latest(db, uid, job_id):
            return current
        raise
    background.add_task(run, factory, uid, row.id, generate)
    return row


async def run(factory, uid, key, generate):
    message = "Build interrupted. Check Usage before trying again."
    try:
        async with factory() as db:
            await generate(db, key)
        return
    except HTTPException as exc:
        # Only local guidance from the build pipeline. Never expose raw provider failures.
        if exc.status_code in (409, 422, 428, 429, 502):
            message = str(exc.detail)[:512]
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        structlog.get_logger(__name__).warning("resume_build_failed", error_type=type(exc).__name__)
    async with factory.begin() as db:
        await db.execute(
            update(Build).where(*active(uid, key)).values(status="failed", error=message)
        )
