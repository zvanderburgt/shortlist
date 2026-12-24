"""Master resume controls and background refresh for opted-in users."""

from datetime import UTC, datetime

import structlog
from fastapi import APIRouter, Depends
from pydantic import StrictBool
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_llm_client
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import ResumeMaster, User
from app.db.session import get_db
from app.llm.connection import configured, resolve
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient
from app.resume import master
from app.resume.library import library
from app.resume.tailoring import Contract

router = APIRouter(prefix="/api/master", tags=["resume"])
logger = structlog.get_logger(__name__)


class Automatic(Contract):
    enabled: StrictBool


async def view(db, user, cfg):
    record = await db.get(ResumeMaster, user.id, populate_existing=True)
    if not record:
        return dict(automatic=False, state="empty")
    rows, *_ = await library(db, user.id)
    key = master.revision(rows, cfg)
    if master.current(record, key) and await master.same_provider(
        db, user.id, user.provider_ciphertext, cfg
    ):
        outline = master.Outline.model_validate(record.outline)
        markdown, ids = master.assemble(rows, outline)
        return dict(
            automatic=record.automatic,
            state="ready",
            markdown=markdown,
            count=len(ids),
            unclassified=master.unclassified(rows, outline),
            usage=record.usage,
        )
    state = record.state
    if (
        state == "ready"
        or (state == "pending" and not record.automatic)
        or (
            state == "building"
            and (master.expired(record) or record.build_revision not in (None, key))
        )
    ):
        state = "stale"
    return dict(automatic=record.automatic, state=state)


@router.get("")
async def status(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    base: Settings = Depends(get_settings),
):
    cfg, _ = resolve(user, base)
    return await view(db, user, cfg)


@router.put("")
async def automatic(
    body: Automatic,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    base: Settings = Depends(get_settings),
):
    record = await master.locked(db, user.id)
    record.automatic = body.enabled
    if not body.enabled:
        master.release(record, "stale" if record.outline else "empty")
    elif record.state != "building":
        record.state, record.due_at = "pending", datetime.now(UTC)
    await db.commit()
    return await status(user, db, base)


@router.post("")
async def build(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    cfg: Settings = Depends(configured),
    client: OpenAICompatClient = Depends(get_llm_client),
):
    rows, *_ = await library(db, user.id)
    await master.refresh(db, user, cfg, client, rows)
    return await view(db, user, cfg)


async def refresh_due(ctx):
    """One owner per tick. Changed evidence restarts the debounce period."""
    factory = ctx["factory"]
    async with factory() as db:
        owner = await db.scalar(
            select(ResumeMaster.user_id)
            .where(ResumeMaster.automatic.is_(True), ResumeMaster.due_at <= datetime.now(UTC))
            .order_by(ResumeMaster.due_at)
            .limit(1)
        )
        if not owner:
            return
        user = await db.get(User, owner)
        if not user:
            return
        cfg, problem = resolve(user, ctx.get("settings") or get_settings())
        if problem:
            # Do not fail a replacement connection saved since the worker selected the owner.
            saved = await db.scalar(
                select(User.provider_ciphertext).where(User.id == owner).with_for_update()
            )
            if saved != user.provider_ciphertext:
                return
            await db.execute(
                update(ResumeMaster)
                .where(
                    ResumeMaster.user_id == owner,
                    ResumeMaster.automatic.is_(True),
                    ResumeMaster.due_at <= datetime.now(UTC),
                )
                .values(state="failed", ticket=None, build_revision=None, due_at=None)
            )
            await db.commit()
            return
        client = get_llm_client(cfg, user, factory, LlmBudgetLedger(factory, cfg))
        try:
            rows, *_ = await library(db, owner)
            await master.refresh(db, user, cfg, client, rows, background=True)
        except Exception as exc:
            logger.warning("master_refresh_failed", error_type=type(exc).__name__)
