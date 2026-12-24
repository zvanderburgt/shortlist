"""A reusable, extractive Deep master. Never persist a second copy of the person's prose."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy import case, select, update

from app.db.models import ResumeMaster, User
from app.llm.connection import resolve
from app.llm.errors import BudgetExceededError, LLMError
from app.llm.plan import PlanError
from app.prompts.loader import load_prompt
from app.resume import dossier, generation, revisions
from app.resume.export import section
from app.resume.library import library
from app.resume.tailoring import ClaimId, Contract
from app.resume.writing import summary_safe

MASTER_VERSION = "v2"


class Story(Contract):
    focus: Literal[
        "delivery", "design", "quality", "operations", "impact", "collaboration", "skills", "other"
    ]
    source_ids: list[ClaimId] = Field(min_length=1)


class Outline(Contract):
    stories: list[Story] = Field(min_length=1)
    highlights: list[ClaimId] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def distinct(self):
        ids = [k for story in self.stories for k in story.source_ids]
        if len(set(ids)) != len(ids):
            raise ValueError("Use each source once.")
        return self


def assemble(rows, plan):
    """Deep orders projects and their facts. Never lose records left out of the response."""
    _, ids = dossier.master(rows)
    allowed = set(ids)
    focus = {k: s.focus for s in plan.stories for k in s.source_ids}
    if not set(focus) <= allowed or not set(plan.highlights) <= allowed:
        raise ValueError("Unknown master source.")
    ordered = {k: rows[k] for k in focus}
    ordered.update(rows)
    markdown, ordered_ids = dossier.master(ordered, focus=focus)
    featured = [
        k
        for k in dict.fromkeys(plan.highlights)
        if section(rows[k]) in ("experience", "highlights") and summary_safe(rows[k])
    ]
    lines = ["# Master resume"]
    if featured:
        lines.append("## Career overview")
        for k in featured:
            row = rows[k]
            fact, *parents = row["originals"]
            context = " · ".join(
                [fact["employer_or_context"], *[p["claim_text"] for p in reversed(parents)]]
            )
            lines.append(
                f"* {dossier.literal(context)} — {dossier.literal(fact['claim_text'])}"
                f" (see {dossier.literal(k)})"
            )
    return "\n".join([*lines, markdown]), ordered_ids


def unclassified(rows, outline):
    """Count citable facts retained without a model-assigned theme."""
    _, ids = dossier.master(rows)
    plan = Outline.model_validate(outline)
    assigned = {k for story in plan.stories for k in story.source_ids}
    return len(set(ids) - assigned)


async def unclassified_count(db, uid, rows, settings):
    record = await db.get(ResumeMaster, uid, populate_existing=True)
    if not current(record, revision(rows, settings)):
        raise changed()
    return unclassified(rows, record.outline)


def deep_revision(settings):
    """Compare only the effective Deep route. Keep credentials out of storage and logs."""
    deep = settings.for_slot("deep")
    return revisions.fingerprint(
        [
            deep.llm_deep_model,
            deep.llm_deep_thinking,
            deep.llm_base_url,
            deep.llm_keyless_local,
            deep.plan_slot,
            deep.codex_device,
            deep.llm_api_key,
            deep.llm_custom_headers_json,
        ]
    )


def revision(rows, settings):
    prompt = load_prompt("build_master", MASTER_VERSION)
    return revisions.fingerprint(
        [
            prompt.prompt_hash,
            deep_revision(settings),
            rows.master_permissions,
            sorted(
                (k, r["evidence_revision"], summary_safe(r))
                for k, r in rows.items()
                if section(r) != "education"
            ),
        ]
    )


# An explicit legacy API subscription after upgrade is distinct from a
# grandfathered preference (NULL), which stays paused until renewed.
OUTLINE_ONLY = {"mode": "outline"}


async def invalidate(db, uid):
    """Revoke the ticket and debounce opted-in work in the caller's transaction."""
    await db.execute(
        update(ResumeMaster)
        .where(ResumeMaster.user_id == uid)
        .values(
            ticket=None,
            build_revision=None,
            state=case((ResumeMaster.automatic, "pending"), else_="stale"),
            due_at=case((ResumeMaster.automatic, datetime.now(UTC) + timedelta(seconds=15))),
        )
    )


async def commit_experience(db, uid, *, withdrawn=None):
    """Coalesce imports, individual confirmations and revocations in the same transaction."""
    from app.resume.documents import purge_stale

    await db.flush()
    await purge_stale(db, uid, withdrawn=withdrawn)
    await invalidate(db, uid)
    await db.commit()


async def locked(db, uid):
    await db.scalar(select(User.id).where(User.id == uid).with_for_update())
    record = await db.get(ResumeMaster, uid, with_for_update=True, populate_existing=True)
    if record is None:
        record = ResumeMaster(user_id=uid, automatic=False)
        db.add(record)
    return record


def current(record, key):
    return record is not None and record.revision == key and record.outline is not None


def expired(record):
    return record.due_at is None or record.due_at.replace(tzinfo=UTC) <= datetime.now(UTC)


def release(record, state):
    record.state = state
    record.due_at = record.ticket = record.build_revision = None


def changed():
    return HTTPException(409, "Experience or settings changed. Refresh the master resume.")


async def same_provider(db, uid, provider, settings, *, lock=False):
    query = select(User.id, User.provider_ciphertext, User.rejected_provider).where(User.id == uid)
    owner = (await db.execute(query.with_for_update() if lock else query)).one_or_none()
    if owner is None:
        return False
    if owner.provider_ciphertext == provider:
        return True
    # A save always re-encrypts the connection, even for a Fast-only or pricing edit.
    if not owner.provider_ciphertext:
        return False
    latest, problem = resolve(owner, settings)
    return not problem and deep_revision(latest) == deep_revision(settings)


JOIN_SECONDS = 20
POLL_SECONDS = 0.5


def updating():
    return HTTPException(
        409,
        "Deep is updating your master resume. Retry once it finishes.",
        headers={"Retry-After": "3"},
    )


async def join(db, uid, provider, settings, rows, key, ticket):
    """Only consume the matching result. Never retry a failed owner's paid request."""
    try:
        async with asyncio.timeout(JOIN_SECONDS):
            while True:
                await asyncio.sleep(POLL_SECONDS)
                record = await db.get(ResumeMaster, uid, populate_existing=True)
                if current(record, key):
                    latest, *_ = await library(db, uid)
                    if revision(latest, settings) != key or not await same_provider(
                        db, uid, provider, settings
                    ):
                        raise changed()
                    data = assemble(rows, Outline.model_validate(record.outline))
                    await db.commit()
                    return *data, None
                if (
                    not record
                    or record.ticket != ticket
                    or record.build_revision != key
                    or expired(record)
                ):
                    raise HTTPException(409, "The master update stopped. Retry the build.")
                await db.commit()
    except TimeoutError as exc:
        raise updating() from exc


def lease_deadline(settings):
    # Each attempt, including schema repair, renews before sending. Cover one bounded
    # request, the gateway's maximum retry backoff and time to finalize the ledger.
    backoff = 10 if settings.llm_max_retries else 0
    return datetime.now(UTC) + timedelta(seconds=settings.llm_timeout_seconds + backoff + 15)


async def refresh(db, user, settings, client, rows, *, background=False):
    """Claim a build, release locks for the call, and publish only for the same inputs."""
    uid, provider = user.id, user.provider_ciphertext
    key = revision(rows, settings)
    record = await locked(db, uid)
    if background and (
        not record.automatic
        or record.suggestion_inputs != OUTLINE_ONLY
        or not expired(record)
        or record.state not in ("pending", "building")
    ):
        await db.commit()
        return None

    # Inputs were loaded before locking. A stale caller must not cancel a newer ticket,
    # clear a successor's cache or claim work against an old connection.
    latest, *_ = await library(db, uid)
    if revision(latest, settings) != key or not await same_provider(db, uid, provider, settings):
        await db.commit()
        raise changed()
    if record.state == "building" and not expired(record):
        # A pre-migration worker may still own the request. Do not guess its revision.
        if record.build_revision is None:
            await db.commit()
            raise updating()
        if record.build_revision == key:
            ticket = record.ticket
            await db.commit()
            return await join(db, uid, provider, settings, rows, key, ticket)
    if current(record, key):
        release(record, "ready")
        data = assemble(rows, Outline.model_validate(record.outline))
        await db.commit()
        return *data, None
    raw, ids = dossier.master(rows)
    if not any(section(rows[k]) == "experience" for k in ids):
        release(record, "empty")
        record.revision, record.outline, record.usage = None, None, None
        await db.commit()
        return None
    ticket = uuid.uuid4()
    record.state, record.ticket, record.build_revision = "building", ticket, key
    record.due_at = lease_deadline(settings)
    await db.commit()

    owned = update(ResumeMaster).where(
        ResumeMaster.user_id == uid,
        ResumeMaster.ticket == ticket,
        ResumeMaster.build_revision == key,
    )

    async def permitted(*, lock=False):
        latest, *_ = await library(db, uid, lock=lock)
        return revision(latest, settings) == key and await same_provider(
            db, uid, provider, settings, lock=lock
        )

    async def still_allowed():
        valid = (
            await permitted()
            and await db.scalar(
                owned.values(due_at=lease_deadline(settings)).returning(ResumeMaster.ticket)
            )
            == ticket
        )
        await db.commit()
        return valid

    prompt = load_prompt("build_master", MASTER_VERSION)
    try:
        result = await client.complete_structured(
            user_id=uid,
            slot="deep",
            model=settings.llm_deep_model,
            task_type=prompt.task_type,
            messages=prompt.render_messages(records=raw),
            response_schema=Outline,
            still_allowed=still_allowed,
            timeout_seconds=settings.llm_timeout_seconds,
            prompt_hash=prompt.prompt_hash,
            prompt_version=prompt.version,
        )
        try:
            document, ordered_ids = assemble(rows, result.parsed)
        except ValueError as exc:
            raise HTTPException(
                502, "Deep cited unavailable master evidence. Retry the build."
            ) from exc
        if not await permitted(lock=True):
            raise changed()
        usage = generation.usage(result, prompt)
        published = await db.scalar(
            owned.values(
                state="ready",
                ticket=None,
                build_revision=None,
                due_at=None,
                revision=key,
                outline=result.parsed.model_dump(),
                usage=usage,
            ).returning(ResumeMaster.user_id)
        )
        if published != uid:
            raise changed()
        await db.commit()
        return document, ordered_ids, usage
    except Exception as exc:
        await db.rollback()
        await db.execute(
            owned.values(state="failed", ticket=None, build_revision=None, due_at=None)
        )
        await db.commit()
        if isinstance(exc, PlanError):
            raise HTTPException(
                exc.status_code, f"Deep could not build the master resume. {exc.detail}"
            ) from exc
        if isinstance(exc, BudgetExceededError):
            raise HTTPException(429, f"Master resume update paused. {exc}") from exc
        if isinstance(exc, LLMError):
            if exc.error_code == "evidence_changed":
                raise changed() from exc
            if exc.error_code == "context_too_large":
                raise HTTPException(
                    422, "The master is too large for Deep. Select fewer resume sources and retry."
                ) from exc
            raise HTTPException(
                502, "Deep could not build the master resume. Retry in Experience."
            ) from exc
        raise
