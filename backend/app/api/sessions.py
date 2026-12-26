"""Reviewed, resumable experience imports. SQL owns the work, including cancellation."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import Field, StrictBool
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer

from app.api.deps import get_db_session_factory, get_llm_client
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import CandidateProfile, ExperienceSession, ProfileClaim, SourceDocument, User
from app.db.session import get_db
from app.llm.catalog import high_claim_limits
from app.llm.connection import CAPS, resolve
from app.llm.errors import BudgetExceededError, LLMError
from app.llm.ledger import LlmBudgetLedger, exceeds
from app.llm.plan import PlanError
from app.llm.pricing import compute_cost_usd, resolve_model_rates
from app.llm.vault import cipher
from app.prompts.loader import load_prompt
from app.resume import authoring, documents
from app.resume.assembly import eligible
from app.resume.constraints import document_restrictions, separate_notes
from app.resume.experience import ancestry, exclusion, limits
from app.resume.master import deep_revision, invalidate
from app.resume.pii import sha256_text
from app.resume.revisions import fingerprint
from app.resume.session_material import SENSITIVE, Note, batches, material, originals
from app.resume.support import identity
from app.resume.tailoring import ClaimId, Contract
from app.resume.validator import PhraseDigest

router = APIRouter(prefix="/api/experience", tags=["experience"])
Factory = async_sessionmaker[AsyncSession]
Run = ExperienceSession
HEARTBEAT_SECONDS = 10
STEPS = ("extract", "write", "verify", "save")
PROMPTS = {
    "extract_claims": "v5",
    "extract_support": "v1",
    "build_master": "v3",
    "verify_master": "v1",
}
STALE = "Source, permissions, target or Deep settings changed. Review the latest preview."
CONNECTION = "Check your Deep connection and model access before resuming this draft."
UNCERTAIN = (
    "Deep may have charged for the interrupted step. Resume only to request that step again."
)
BUDGET = (
    "This draft exceeds the remaining Deep budget. Save locally, narrow the selection or try later."
)


class Submission(Contract):
    source_doc_id: uuid.UUID | None = None
    redacted_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    notes: list[Note] = Field(default_factory=list, max_length=32)
    target_id: ClaimId | None = None
    destination: Literal["role", "project", "detail", "multiple"]
    authorization: str | None = Field(default=None, max_length=2048)
    local: StrictBool = False


def route(cfg):
    deep = cfg.for_slot("deep")
    return fingerprint(
        [
            deep_revision(cfg),
            resolve_model_rates(deep.llm_deep_model, deep),
            {key: getattr(cfg, key) for key in CAPS},
            {
                name: [version, load_prompt(name, version).prompt_hash, cfg.output_limit(name)]
                for name, version in PROMPTS.items()
            },
            high_claim_limits(cfg),
            cfg.llm_timeout_seconds,
        ]
    )


async def context(db, uid, doc_id, target_id, base, *, lock=False):
    """Read current authority from SQL, never from the request's cached principal."""

    def query(model):
        stmt = select(model).where(model.user_id == uid).execution_options(populate_existing=True)
        return stmt.with_for_update() if lock else stmt

    profile = await db.scalar(
        query(CandidateProfile).order_by(CandidateProfile.version.desc()).limit(1)
    )
    prefs = profile.preferences_json if profile else {}
    selection = prefs.get("resume_sources")
    docs = {
        str(d.id): d
        for d in await db.scalars(
            query(SourceDocument)
            .options(defer(SourceDocument.raw_text))
            .order_by(SourceDocument.uploaded_at.desc(), SourceDocument.id)
        )
    }
    names = {
        d.contact_header_json["full_name"]
        for d in docs.values()
        if d.contact_header_json.get("full_name")
    }
    doc = docs.get(str(doc_id))
    if doc_id and not doc:
        raise HTTPException(404, "Source document unavailable. Select it again.")
    if doc and selection is not None and str(doc.id) not in selection:
        raise HTTPException(409, "This document is excluded. Check your résumé source selection.")
    bans = document_restrictions(docs.values())
    if doc:
        if sha256_text(doc.redacted_text) != doc.redacted_sha256:
            raise HTTPException(409, STALE)
        current = separate_notes(doc.redacted_text)[1]
        bans.extend(current["banned_facts"])
        if (doc.constraints_json or {}).get("policy_version") != 2:
            bans.extend(current["open_questions"])
    claims = {c.id: c for c in await db.scalars(query(ProfileClaim).order_by(ProfileClaim.id))}
    # Follow the editor lock order (profile, documents, claims, then owner).
    user = await db.get(User, uid, populate_existing=True, with_for_update=lock)
    if not user:
        raise HTTPException(404, "Workspace unavailable.")
    target = []
    if target_id:
        item = claims.get(target_id)
        if not item:
            raise HTTPException(404, "Destination unavailable.")
        chain = ancestry(item, claims)
        reasons = {}
        eligible(chain, docs, prefs, bans, names, reasons=reasons)
        if not chain or any(
            exclusion(c, claims, "resume") or reasons.get(c.id) != "heading" for c in chain
        ):
            raise HTTPException(409, "Choose a confirmed, permitted role or project heading.")
        for c in chain:
            target.append(
                [
                    identity(c),
                    c.experience,
                    c.updated_at,
                    docs[str(c.source_doc_id)].redacted_sha256 if c.source_doc_id else None,
                ]
            )
            bans.extend(limits(c))
    # Re-importing a résumé must not expose an entry that has since become private.
    for c in claims.values():
        if exclusion(c, claims, "resume") and (c.verified_by_user or c.experience):
            bans.extend([c.claim_text, c.original_text or ""])
        if doc and c.source_doc_id == doc.id:
            bans.extend(limits(c))
    rules = sorted(
        {b if isinstance(b, PhraseDigest) else PhraseDigest.from_phrase(b) for b in bans}
    )
    bindings = fingerprint(
        [
            uid,
            selection,
            sorted(names),
            rules,
            target,
            [doc.id, doc.filename, doc.redacted_sha256] if doc else None,
        ]
    )
    cfg, problem = resolve(user, base)
    return user, doc, names, rules, bindings, cfg, problem


async def prepare(db, uid, body, base, *, lock=False):
    _, doc, names, bans, bindings, cfg, problem = await context(
        db, uid, body.source_doc_id, body.target_id, base, lock=lock
    )
    if (doc.redacted_sha256 if doc else None) != body.redacted_sha256:
        raise HTTPException(409, STALE)
    data, sources, warnings = material(doc, body.notes, names, bans)
    data.update(
        doc_id=str(doc.id) if doc else None,
        target_id=body.target_id,
        destination=body.destination,
        bindings=bindings,
    )
    groups = batches(data["passages"])
    return doc, cfg, problem, data, sources, warnings, groups


def confirmed(doc):
    return doc.confirmed_at.replace(tzinfo=UTC).isoformat() if doc and doc.confirmed_at else None


def signature(uid, body, data):
    # Even edits to a withheld section require a fresh review.
    return fingerprint([uid, body.model_dump(exclude={"authorization", "local"}), data])


async def estimate(db, uid, cfg, groups):
    deep = cfg.for_slot("deep")
    # Forecast one pass at each stage, including estimated schema and evidence
    # overhead. The ledger separately reserves each rendered request and repair.
    inputs = sum(4500 + sum(map(len, group.values())) * 2 for group in groups)
    high = high_claim_limits(cfg)
    primary_limit = high[0] if high else cfg.output_limit("extract_claims")
    outputs = sum(
        (primary_limit if "primary" in group else cfg.output_limit("extract_support"))
        + cfg.output_limit("build_master")
        + cfg.output_limit("verify_master")
        for group in groups
    )
    price = compute_cost_usd(deep.llm_deep_model, inputs, outputs, deep)
    requests, tokens, daily, monthly = await LlmBudgetLedger._query_usage_totals(
        db, uid, datetime.now(UTC)
    )
    blocked = (
        exceeds(cfg.max_daily_requests, requests, len(groups) * 3)
        or exceeds(cfg.max_daily_tokens, tokens, inputs + outputs)
        or exceeds(cfg.daily_usd_cap, daily, price)
        or exceeds(cfg.monthly_usd_cap, monthly, price)
    )
    return inputs + outputs, price, blocked


@router.post("/preview")
async def preview(
    body: Submission,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    base: Settings = Depends(get_settings),
):
    doc, cfg, problem, data, sources, warnings, groups = await prepare(db, user.id, body, base)
    provider = consent = None
    calls = 0
    if groups and not body.local:
        if problem:
            warnings.append("Deep is unavailable. You can still save locally.")
        else:
            tokens, price, blocked = await estimate(db, user.id, cfg, groups)
            calls = 3 * len(groups)
            cost = f"about ${price:.2f}" if price else "no metered price configured"
            count = "1 batch" if len(groups) == 1 else f"{len(groups)} batches"
            warnings.append(
                f"{count}, estimated {tokens:,} tokens, {cost}. "
                "You can leave and return while Deep works. "
                "One format repair per step may add time, tokens and cost."
            )
            if blocked:
                warnings.append(BUDGET)
            else:
                consent = route(cfg)
                deep = cfg.for_slot("deep")
                endpoint = "ChatGPT" if deep.plan_slot else deep.llm_base_url
                provider = f"{deep.llm_deep_model} · {endpoint}"
    token = json.dumps(
        dict(
            session=uuid.uuid4().hex,
            scope=signature(user.id, body, data),
            route=consent,
            confirmed=confirmed(doc),
        )
    ).encode()
    return dict(
        authorization=cipher(base, create=True).encrypt(token).decode(),
        provider=provider,
        calls=calls,
        characters=sum(map(len, data["passages"].values())),
        sources=sources,
        warnings=warnings,
    )


async def stage(db, uid, data, blocks):
    await documents.stage(
        db,
        uid,
        blocks,
        source_doc_id=uuid.UUID(data["doc_id"]) if data["doc_id"] else None,
        notes=data["notes"],
        target_id=data["target_id"],
        local="passages" in data,
        restrictions=[PhraseDigest(*r) for r in data["restrictions"]],
    )


def progress(data):
    return f"{STEPS[data['step']]} {data['batch'] + 1}/{len(data['groups'])}"


def result(row):
    return dict(id=row.id, state=row.state)


@router.post("/sessions")
async def create(
    body: Submission,
    background: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    base: Settings = Depends(get_settings),
    factory: Factory = Depends(get_db_session_factory),
):
    uid = user.id
    try:
        if body.local and not body.authorization:
            key, approved, consent, reviewed_at = uuid.uuid4().hex, None, None, None
        else:
            token = json.loads(
                cipher(base, create=True).decrypt((body.authorization or "").encode(), ttl=86400)
            )
            key, approved, consent, reviewed_at = (
                token["session"],
                token["scope"],
                token["route"],
                token["confirmed"],
            )
    except (ValueError, InvalidToken, TypeError, KeyError):
        raise HTTPException(409, "Review the current preview before creating a draft.") from None
    doc, cfg, problem, data, _, _, groups = await prepare(db, uid, body, base, lock=True)
    if approved is not None and approved != signature(uid, body, data):
        raise HTTPException(409, STALE)
    existing = await db.get(Run, key)
    if existing and existing.user_id == uid:
        return result(existing)
    if approved and reviewed_at != confirmed(doc):
        raise HTTPException(409, STALE)
    if not groups and not data["education"]:
        raise HTTPException(422, "No usable passages. Add or paste a reviewed public excerpt.")
    # Validate local-only lines before charging for any related passage.
    education = originals(data["education"], body.destination, education=True)
    now = datetime.now(UTC)
    row = Run(
        id=key,
        user_id=uid,
        expires_at=now + timedelta(hours=24),
        updated_at=now,
        state="completed",
        stage="review",
        payload={},
    )
    if not body.local and groups:
        if problem or consent != route(cfg):
            raise HTTPException(409, STALE)
        if (await estimate(db, uid, cfg, groups))[2]:
            raise HTTPException(429, BUDGET)
        if doc and not doc.confirmed_at:
            doc.confirmed_at = now
            await invalidate(db, uid)
        data.pop("passages")
        data.update(
            consent=consent, groups=groups, step=0, batch=0, blocks=[], confirmed=confirmed(doc)
        )
        row.state, row.stage, row.ticket, row.payload = (
            "running",
            progress(data),
            uuid.uuid4().hex,
            data,
        )
    db.add(row)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        existing = await db.get(Run, key)
        if existing and existing.user_id == uid:
            return result(existing)
        raise
    if row.ticket:
        background.add_task(run, factory, uid, key, row.ticket, base)
    else:
        destination = (
            "role" if body.target_id and body.destination == "detail" else body.destination
        )
        blocks = originals(data["passages"], destination) + education
        if not blocks:
            raise HTTPException(422, "Include a detail or a role to review.")
        await stage(db, uid, data, blocks)
        if doc and not doc.confirmed_at and doc.contact_header_json.get("approved_for_export"):
            doc.contact_header_json = {
                **doc.contact_header_json,
                "local_export_revision": doc.redacted_sha256,
            }
    await db.commit()
    return result(row)


def owned(uid, key):
    return (Run.id == key, Run.user_id == uid)


def active(uid, key, ticket):
    return (
        *owned(uid, key),
        Run.ticket == ticket,
        Run.state == "running",
        Run.expires_at > datetime.now(UTC),
    )


async def authority(db, uid, data, base, *, lock=False):
    user, doc, names, rules, bindings, cfg, problem = await context(
        db, uid, data["doc_id"], data["target_id"], base, lock=lock
    )
    if (
        route(cfg) != data["consent"]
        or bindings != data["bindings"]
        or confirmed(doc) != data["confirmed"]
    ):
        raise HTTPException(409, STALE)
    if problem:
        raise HTTPException(428, CONNECTION)
    return user, cfg, names, [*rules, *(PhraseDigest(*r) for r in data["restrictions"])]


async def check(factory, uid, key, ticket, base):
    # The gateway calls this after each reservation, including schema repairs.
    async with factory() as db:
        data = await db.scalar(select(Run.payload).where(*active(uid, key, ticket)))
        if not data:
            return False
        try:
            await authority(db, uid, data, base)
        except HTTPException as exc:
            if exc.status_code == 428:
                raise
            return False
        return bool(await db.scalar(select(Run.id).where(*active(uid, key, ticket))))


def validate(blocks, passages, names, rules):
    """Check generated values before they may become another request's input."""
    for block in blocks:
        if block.action != "add" or block.quote not in passages.get(block.source, ""):
            raise ValueError("Unknown source.")
        for value in (
            block.text,
            block.context,
            block.dates,
            block.wording,
            block.id,
            block.reason,
        ):
            if value and (not documents.safe(value, names, rules) or SENSITIVE.search(value)):
                raise ValueError("Restricted output.")


async def wait_for_step(request, factory, uid, key, ticket):
    """Keep a live worker distinct from a crashed one, and stop on cancellation."""
    task = asyncio.create_task(request)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=HEARTBEAT_SECONDS)
            if done:
                return task.result()
            async with factory.begin() as db:
                renewed = await db.execute(
                    update(Run)
                    .where(*active(uid, key, ticket))
                    .values(updated_at=datetime.now(UTC))
                )
                if not renewed.rowcount:
                    return None
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def run(factory, uid, key, ticket, base):
    """Each ticket can claim exactly one checkpoint. Never hold SQL open over Deep."""
    while True:
        attempt = uuid.uuid4().hex
        sent = False
        try:
            async with factory.begin() as db:
                data = await db.scalar(
                    update(Run)
                    .where(*active(uid, key, ticket))
                    .values(ticket=attempt, updated_at=datetime.now(UTC))
                    .returning(Run.payload)
                )
                if not data:
                    return
                step = STEPS[data["step"]]
                user, cfg, names, rules = await authority(db, uid, data, base, lock=step == "save")
                group = data["groups"][data["batch"]]
                blocks = [authoring.Block.model_validate(b) for b in data["blocks"]]
                if step == "save":
                    if data["batch"] == 0:
                        blocks.extend(
                            originals(data["education"], data["destination"], education=True)
                        )
                    await stage(db, uid, data, blocks)
                    data.update(batch=data["batch"] + 1, step=0, blocks=[])
                    if data["batch"] == len(data["groups"]):
                        changes = dict(state="completed", stage="review", ticket=None, payload={})
                    else:
                        changes = dict(stage=progress(data), payload=data)
                    saved = await db.execute(
                        update(Run).where(*active(uid, key, attempt)).values(**changes)
                    )
                    if not saved.rowcount:
                        raise HTTPException(409, STALE)
                else:
                    await db.execute(
                        update(Run)
                        .where(*active(uid, key, attempt))
                        .values(ticket="call-" + attempt)
                    )
            if step == "save":
                if data["batch"] == len(data["groups"]):
                    return
                ticket = attempt
                continue

            ticket = "call-" + attempt
            cfg = cfg.model_copy(update={"llm_max_retries": 0})
            client = get_llm_client(cfg, user, factory, LlmBudgetLedger(factory, cfg))
            client.no_response_timeout = True
            args = dict(
                client=client,
                uid=uid,
                cfg=cfg,
                still_allowed=lambda ticket=ticket: check(factory, uid, key, ticket, base),
            )
            sent = True
            if step == "extract":
                request = authoring.extract(group, data["destination"], **args)
            elif step == "write":
                request = authoring.write(blocks, **args)
            else:
                request = authoring.verify(blocks, **args)
            blocks = await wait_for_step(request, factory, uid, key, ticket)
            if blocks is None:
                return
            validate(blocks, group, names, rules)
            data.update(step=data["step"] + 1, blocks=[b.model_dump() for b in blocks])
            async with factory.begin() as db:
                await authority(db, uid, data, base)
                saved = await db.execute(
                    update(Run)
                    .where(*active(uid, key, ticket))
                    .values(
                        payload=data,
                        stage=progress(data),
                        ticket=attempt,
                        updated_at=datetime.now(UTC),
                    )
                )
                if not saved.rowcount:
                    return
            ticket = attempt
        except Exception as exc:
            # A timeout, interrupted process or lost response is never a free retry.
            # Only PlanError carries a sanitized provider message. Never store raw responses.
            message = UNCERTAIN if sent else "Draft interrupted. Resume from the saved step."
            stale = isinstance(exc, LLMError) and exc.error_code == "evidence_changed"
            if isinstance(exc, PlanError):
                if exc.status_code == 429:
                    message = (
                        f"{exc.detail} Resume when usage is available again. "
                        "Drafts expire 24 hours after creation."
                    )
                else:
                    message = f"{exc.detail} {UNCERTAIN}"
            elif isinstance(exc, HTTPException):
                stale = exc.status_code in (404, 409)
                if exc.status_code == 428:
                    message = CONNECTION
                elif exc.status_code == 503:
                    message = "Deep is temporarily unavailable. Try resuming later."
            elif isinstance(exc, BudgetExceededError):
                message = BUDGET
            elif isinstance(exc, LLMError) and exc.error_code == "timeout":
                message = f"Deep timed out. {UNCERTAIN}"
            elif isinstance(exc, ValueError):
                message = "Deep returned unusable evidence. Review the source or retry the step."
            changes = dict(state="failed", error=message, ticket=None)
            if stale:
                changes.update(error=STALE, payload={})
            async with factory.begin() as db:
                await db.execute(update(Run).where(*active(uid, key, ticket)).values(**changes))
            return


HISTORY_LIMIT = 30


def cleanup_rules(now):
    yield (
        (Run.expires_at <= now) & Run.state.in_(["running", "failed", "pending"]),
        dict(state="expired", ticket=None, payload={}, error=None),
    )
    # Abandoned queued work has no billing risk. A lost in-flight call requires
    # an explicit decision, even if the owner reconnects just after a restart.
    for in_flight, age in [(True, timedelta(minutes=20)), (False, timedelta(minutes=1))]:
        yield (
            (Run.state == "running")
            & (Run.ticket.startswith("call-") == in_flight)
            & (Run.updated_at < now - age),
            dict(
                state="failed",
                ticket=None,
                error=UNCERTAIN if in_flight else "Resume the interrupted draft.",
            ),
        )


async def sweep(db, uid=None):
    query = update(Run)
    if uid is not None:
        query = query.where(Run.user_id == uid)
    for condition, changes in cleanup_rules(datetime.now(UTC)):
        await db.execute(query.where(condition).values(**changes))


async def cleanup_sessions(ctx):
    async with ctx["factory"].begin() as db:
        await sweep(db)


@router.get("/sessions")
async def sessions(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner = Run.user_id == user.id
    order = (Run.created_at.desc(), Run.id)
    recent = select(Run.id).where(owner).order_by(*order).limit(HISTORY_LIMIT)
    resumable = Run.state.in_(["failed", "pending"]) & (Run.payload != {})
    stale = or_(*(condition for condition, _ in cleanup_rules(datetime.now(UTC))))
    query = (
        select(
            Run.id,
            Run.state,
            Run.stage,
            Run.error,
            Run.created_at,
            resumable.label("can_resume"),
            stale.label("needs_cleanup"),
        )
        .where(owner, or_(Run.id.in_(recent), Run.state.in_(["running", "pending"]), resumable))
        .order_by(*order)
    )
    rows = (await db.execute(query)).all()
    # Recover interrupted drafts even when the background sweeper is offline.
    # Keep ordinary polling read-only and recheck all conditions at UPDATE time.
    if any(row.needs_cleanup for row in rows):
        await sweep(db, user.id)
        rows = (await db.execute(query)).all()
        await db.commit()
    return [
        dict(
            **result(row),
            stage=row.stage,
            error=row.error,
            created_at=row.created_at,
            can_resume=row.can_resume,
        )
        for row in rows
    ]


@router.post("/sessions/{key}/cancel")
async def cancel(
    key: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    row = await db.scalar(
        update(Run)
        .where(*owned(user.id, key), Run.state.in_(["running", "failed", "pending"]))
        .values(state="cancelled", ticket=None, payload={}, error=None)
        .returning(Run)
    )
    if not row:
        row = await db.scalar(select(Run).where(*owned(user.id, key)))
    if not row:
        raise HTTPException(404, "Draft session unavailable.")
    await db.commit()
    return result(row)


@router.post("/sessions/{key}/resume")
async def resume(
    key: str,
    background: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    base: Settings = Depends(get_settings),
    factory: Factory = Depends(get_db_session_factory),
):
    uid = user.id
    ticket = uuid.uuid4().hex
    row = await db.scalar(
        update(Run)
        .where(
            *owned(uid, key),
            Run.state.in_(["failed", "pending"]),
            Run.ticket.is_(None),
            Run.expires_at > datetime.now(UTC),
        )
        .values(state="running", ticket=ticket, error=None, updated_at=datetime.now(UTC))
        .returning(Run)
    )
    if not row:
        if not await db.scalar(select(Run.id).where(*owned(uid, key))):
            raise HTTPException(404, "Draft session unavailable.")
        raise HTTPException(409, "Draft unavailable. Refresh its status or start a new preview.")
    try:
        if not row.payload:
            raise HTTPException(409, STALE)
        await authority(db, uid, row.payload, base, lock=True)
    except HTTPException as exc:
        if exc.status_code == 428:
            await db.rollback()
            raise
        row.state, row.ticket, row.payload, row.error = "failed", None, {}, STALE
        await db.commit()
        raise HTTPException(409, STALE) from None
    await db.commit()
    background.add_task(run, factory, uid, key, ticket, base)
    return result(row)
