"""Master resume controls and background refresh for opted-in users."""

import uuid
from datetime import UTC, datetime, timedelta

import structlog
from fastapi import APIRouter, Depends
from pydantic import StrictBool
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_llm_client
from app.api.editor import RequestEdit, editable, suggest
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import ResumeMaster, User
from app.db.session import get_db
from app.llm.connection import configured, resolve
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient
from app.prompts.loader import load_prompt
from app.resume import documents, dossier, master, revisions
from app.resume.library import library
from app.resume.tailoring import Contract

router = APIRouter(prefix="/api/master", tags=["resume"])
logger = structlog.get_logger(__name__)


def suggestions(record):
    return record.suggestion_inputs not in (None, master.OUTLINE_ONLY)


class Automatic(Contract):
    enabled: StrictBool
    suggestions: StrictBool = False


async def view(db, user, cfg):
    record = await db.get(ResumeMaster, user.id, populate_existing=True)
    if not record:
        return dict(automatic=False, state="empty")
    if record.automatic and suggestions(record):
        return dict(automatic=True, state=record.state, suggestions=True)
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
    if body.enabled and body.suggestions:
        if not suggestions(record):
            master.release(record, "pending")
            record.suggestion_inputs = {}
    elif body.enabled:
        if suggestions(record):
            master.release(record, "pending")
        record.suggestion_inputs = master.OUTLINE_ONLY
    else:
        record.suggestion_inputs = None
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


async def refresh_suggestions(db, user, cfg, client):
    """Process one bounded group of changed originals under the owner's opt-in."""
    uid = user.id
    state = await documents.snapshot(db, uid)
    view = await documents.project(db, uid, state)
    rows = state.rows
    record = await master.locked(db, uid)
    if not record.automatic or not suggestions(record) or not master.expired(record):
        await db.commit()
        return
    if record.ticket:
        # A previous process may have submitted the request before losing its lease.
        master.release(record, "failed")
        await db.commit()
        return
    prompts = [load_prompt(task, "v1").prompt_hash for task in ("edit_master", "verify_master")]
    route = master.deep_revision(cfg)
    _, citable = dossier.master(rows)
    seen = record.suggestion_inputs
    current = {
        k: revisions.fingerprint([rows[k]["evidence_revision"], route, prompts]) for k in citable
    }
    busy = {e["claim_id"] for e in view["blocks"] if e["status"] in {"pending", "conflict"}}
    candidates = [
        e["id"]
        for e in view["blocks"]
        if e["status"] == "approved"
        and e["id"] in current
        and e["id"] not in busy
        and seen.get(e["id"]) != current[e["id"]]
        and editable(rows[e["id"]]["originals"][0])
    ]
    if not candidates:
        master.release(record, "ready")
        await db.commit()
        return
    ids = candidates[:20]
    ticket = uuid.uuid4()
    record.ticket, record.state, record.due_at = ticket, "building", master.lease_deadline(cfg)
    record.build_revision = view["revision"]
    await db.commit()
    owned = update(ResumeMaster).where(
        ResumeMaster.user_id == uid, ResumeMaster.automatic.is_(True), ResumeMaster.ticket == ticket
    )

    async def renew():
        return (
            await db.scalar(
                owned.values(due_at=master.lease_deadline(cfg)).returning(ResumeMaster.ticket)
            )
            == ticket
        )

    try:
        await suggest(
            db,
            user,
            cfg,
            client,
            RequestEdit(
                revision=view["revision"],
                ids=ids,
                instruction=(
                    "Suggest concise, specific wording for changed facts. "
                    "Preserve meaning and omit unnecessary changes."
                ),
            ),
            renew=renew,
        )
        more = len(candidates) > len(ids)
        done = await db.execute(
            owned.values(
                suggestion_inputs={
                    k: current[k] if k in ids else seen[k] for k in current if k in ids or k in seen
                },
                state="pending" if more else "ready",
                due_at=datetime.now(UTC) + timedelta(seconds=15) if more else None,
                ticket=None,
                build_revision=None,
            )
        )
        if not done.rowcount:
            raise master.changed()
        await db.commit()
    except Exception:
        await db.rollback()
        await db.execute(
            owned.values(state="failed", ticket=None, build_revision=None, due_at=None)
        )
        await db.commit()
        raise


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
        record = await master.locked(db, owner)
        if record.suggestion_inputs is None:
            if record.automatic and master.expired(record):
                master.release(record, "stale")
            await db.commit()
            return
        await db.commit()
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
            record = await db.get(ResumeMaster, owner)
            if record and suggestions(record):
                await refresh_suggestions(db, user, cfg, client)
                return
            rows, *_ = await library(db, owner)
            await master.refresh(db, user, cfg, client, rows, background=True)
        except Exception as exc:
            logger.warning("master_refresh_failed", error_type=type(exc).__name__)
