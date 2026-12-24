"""A reusable, extractive Deep master. Never persist a second copy of the person's prose."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy import select, update

from app.db.models import ResumeMaster, User
from app.llm.errors import BudgetExceededError, LLMError
from app.prompts.loader import load_prompt
from app.resume import dossier, generation, revisions
from app.resume.export import section
from app.resume.library import library
from app.resume.tailoring import ClaimId, Contract
from app.resume.writing import summary_safe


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


def revision(rows, settings):
    prompt = load_prompt("build_master", "v1")
    deep = settings.for_slot("deep")
    return revisions.fingerprint(
        [
            prompt.prompt_hash,
            deep.llm_deep_model,
            deep.llm_deep_thinking,
            deep.llm_base_url,
            sorted(
                (k, r["evidence_revision"], summary_safe(r))
                for k, r in rows.items()
                if section(r) != "education"
            ),
        ]
    )


async def commit_experience(db, uid):
    """Coalesce imports, individual confirmations and revocations in the same transaction."""
    await db.flush()
    await db.execute(
        update(ResumeMaster)
        .where(ResumeMaster.user_id == uid)
        .values(ticket=None, state="pending", due_at=datetime.now(UTC) + timedelta(seconds=15))
    )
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


async def refresh(db, user, settings, client, rows, *, background=False):
    """Claim a build, release locks for the call, and publish only for the same inputs."""
    uid, provider = user.id, user.provider_ciphertext
    key = revision(rows, settings)
    record = await locked(db, uid)
    if background and (
        not record.automatic or not expired(record) or record.state not in ("pending", "building")
    ):
        await db.commit()
        return None
    if current(record, key):
        record.state, record.due_at, record.ticket = "ready", None, None
        data = assemble(rows, Outline.model_validate(record.outline))
        await db.commit()
        return *data, None
    raw, ids = dossier.master(rows)
    if not ids:
        record.state, record.due_at, record.ticket = "empty", None, None
        record.revision, record.outline, record.usage = None, None, None
        await db.commit()
        return None
    if record.state == "building" and not expired(record):
        raise HTTPException(409, "Deep is updating your master resume. Retry once it finishes.")
    ticket = uuid.uuid4()
    record.state, record.ticket = "building", ticket
    record.due_at = datetime.now(UTC) + timedelta(minutes=20)
    await db.commit()

    async def permitted(lock=False):
        latest, *_ = await library(db, uid, lock=lock)
        owner = select(User.provider_ciphertext).where(User.id == uid)
        query = select(ResumeMaster.ticket).where(ResumeMaster.user_id == uid)
        if lock:
            owner, query = owner.with_for_update(), query.with_for_update()
        valid = (
            await db.scalar(owner) == provider
            and await db.scalar(query) == ticket
            and revision(latest, settings) == key
        )
        if not lock:
            await db.commit()
        return valid

    async def still_allowed():
        return await permitted()

    prompt = load_prompt("build_master", "v1")
    try:
        result = await client.complete_structured(
            user_id=uid,
            slot="deep",
            model=settings.llm_deep_model,
            task_type=prompt.task_type,
            messages=prompt.render_messages(records=raw),
            response_schema=Outline,
            still_allowed=still_allowed,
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
            raise HTTPException(409, "Experience or settings changed. Refresh the master resume.")
        usage = generation.usage(result, prompt)
        await db.execute(
            update(ResumeMaster)
            .where(ResumeMaster.user_id == uid, ResumeMaster.ticket == ticket)
            .values(
                state="ready",
                ticket=None,
                due_at=None,
                revision=key,
                outline=result.parsed.model_dump(),
                usage=usage,
            )
        )
        await db.commit()
        return document, ordered_ids, usage
    except Exception as exc:
        await db.rollback()
        await db.execute(
            update(ResumeMaster)
            .where(ResumeMaster.user_id == uid, ResumeMaster.ticket == ticket)
            .values(state="failed", ticket=None, due_at=None)
        )
        await db.commit()
        if isinstance(exc, BudgetExceededError):
            raise HTTPException(429, str(exc)) from exc
        if isinstance(exc, LLMError):
            if exc.error_code == "evidence_changed":
                raise HTTPException(
                    409, "Experience or settings changed. Refresh the master resume."
                ) from exc
            raise HTTPException(
                502, "Deep could not build the master resume. Retry in Experience."
            ) from exc
        raise
