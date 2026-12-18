"""Claim-traced drafts and append-only approved exports."""

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_llm_client
from app.api.profile import _get_or_create_profile
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import Job, JobScore, ProfileClaim, ResumeVariant, SourceDocument, User
from app.db.session import get_db
from app.llm.connection import configured
from app.llm.errors import BudgetExceededError, LLMError
from app.llm.openai_compat import OpenAICompatClient
from app.prompts.loader import load_prompt
from app.resume.constraints import banned_facts
from app.resume.export import render
from app.resume.pii import scrub_resume_pii
from app.resume.schemas import ContactHeaderSchema
from app.resume.tailoring import (
    RenderRequest,
    Suggestion,
    TailoringPlan,
    VariantSummary,
    VariantView,
    select_evidence,
)
from app.resume.validator import check, prohibited, review

router = APIRouter(prefix="/api", tags=["variants"])


async def owned_job(db: AsyncSession, uid: uuid.UUID, job_id: uuid.UUID) -> Job:
    job = await db.scalar(select(Job).where(Job.id == job_id, Job.user_id == uid))
    if job is None:
        raise HTTPException(404, "Job not found.")
    return job


async def append_variant(db: AsyncSession, variant: ResumeVariant) -> ResumeVariant:
    # Serialize the sequence per job, after releasing the provider connection.
    await db.execute(
        select(Job.id)
        .where(Job.id == variant.job_id, Job.user_id == variant.user_id)
        .with_for_update()
    )
    latest = await db.scalar(
        select(func.max(ResumeVariant.version_num)).where(
            ResumeVariant.user_id == variant.user_id, ResumeVariant.job_id == variant.job_id
        )
    )
    variant.version_num = (latest or 0) + 1
    db.add(variant)
    await db.commit()
    return variant


def snapshot(c: ProfileClaim) -> dict:
    return {
        "id": c.id,
        **({"kind": c.kind, "parent_id": c.parent_id} if c.kind or c.parent_id else {}),
        "employer_or_context": c.employer_or_context,
        "claim_text": c.claim_text,
        "category": c.category,
        "date_range": c.date_range,
        "source_doc_id": str(c.source_doc_id) if c.source_doc_id else None,
        "updated_at": c.updated_at.isoformat(),
    }


async def recheck(db: AsyncSession, uid: uuid.UUID, expected: dict) -> None:
    claims = await db.scalars(
        select(ProfileClaim)
        .where(
            ProfileClaim.user_id == uid,
            ProfileClaim.verified_by_user.is_(True),
            ProfileClaim.id.in_(expected),
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if {c.id: snapshot(c) for c in claims} != expected:
        raise HTTPException(409, "Evidence changed or is no longer verified. Tailor again.")


def safe_json(value) -> str:
    return json.dumps(value).replace("<", r"\u003c").replace(">", r"\u003e")


def scrub(text: str, names: set[str]) -> str:
    text = scrub_resume_pii(text).redacted_text
    for name in sorted(names):
        text = scrub_resume_pii(text, full_name=name).redacted_text
    return text


@router.post("/jobs/{job_id}/tailor", status_code=201, response_model=VariantView)
async def tailor(
    job_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(configured),
    client: OpenAICompatClient = Depends(get_llm_client),
):
    uid = user.id
    job = await owned_job(db, uid, job_id)
    headers = await db.scalars(
        select(SourceDocument.contact_header_json).where(SourceDocument.user_id == uid)
    )
    names = {h["full_name"] for h in headers if h.get("full_name")}
    claims = await db.scalars(
        select(ProfileClaim)
        .where(ProfileClaim.user_id == uid, ProfileClaim.verified_by_user.is_(True))
        .order_by(ProfileClaim.id)
    )
    assessment = await db.scalar(
        select(JobScore.breakdown_json)
        .where(JobScore.user_id == uid, JobScore.job_id == job_id)
        .order_by(JobScore.scored_at.desc(), JobScore.id.desc())
        .limit(1)
    )
    banned = await banned_facts(db, uid)
    safe = {}
    for claim in claims:
        # Skip contact-bearing claims entirely to preserve exact evidence identity.
        fields = [claim.claim_text, claim.employer_or_context, claim.date_range or ""]
        if any(scrub(value, names) != value or prohibited(value, banned) for value in fields):
            continue
        safe[claim.id] = snapshot(claim)
    evidence = select_evidence(safe, assessment or {}, job.title + " " + job.description_plain)
    outbound = [
        {key: value for key, value in c.items() if key not in {"updated_at", "source_doc_id"}}
        for c in evidence.values()
    ]
    if not any(c.get("kind") != "heading" for c in outbound):
        raise HTTPException(409, "Verify at least one contact-free claim before tailoring.")
    profile = await _get_or_create_profile(db, user)
    structured = any(c.get("kind") for c in outbound)
    prompt = load_prompt("tailor_resume", "v3" if structured else "v2")
    job_data = {k: scrub(getattr(job, k), names) for k in ("title", "company", "description_plain")}
    for key, text in job_data.items():
        job_data[key] = "\n".join(
            line for line in text.splitlines() if not prohibited(line, banned)
        )
    messages = prompt.render_messages(job=safe_json(job_data), claims=safe_json(outbound))
    await db.commit()
    try:
        result = await client.complete_structured(
            user_id=uid,
            slot="deep",
            task_type=prompt.task_type,
            messages=messages,
            response_schema=TailoringPlan,
            model=settings.llm_deep_model,
            prompt_version=prompt.version,
            prompt_hash=prompt.prompt_hash,
        )
    except BudgetExceededError as exc:
        raise HTTPException(429, str(exc)) from exc
    except LLMError as exc:
        raise HTTPException(502, f"Tailoring failed ({exc.error_code}).") from exc
    report, gaps = review(
        result.parsed, evidence, profile.skill_aliases_json, await banned_facts(db, uid)
    )
    # The model request may have been in flight during an edit.
    cited = {c["id"]: c for row in report["bullets"] for c in row["originals"]}
    if cited:
        await recheck(db, uid, cited)
    plan = result.parsed.model_dump()
    plan["reorder_suggestions"] = [cid for cid in plan["reorder_suggestions"] if cid in evidence]
    plan.update(kind="draft", prompt_version=prompt.version)
    return await append_variant(
        db,
        ResumeVariant(
            user_id=uid,
            job_id=job_id,
            profile_version=profile.version,
            prompt_hash=prompt.prompt_hash,
            tailoring_plan_json=plan,
            validation_report_json=report,
            gap_flags_json=gaps,
        ),
    )


@router.get("/jobs/{job_id}/variants", response_model=list[VariantSummary])
async def history(
    job_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    await owned_job(db, user.id, job_id)
    query = (
        select(
            ResumeVariant.id,
            ResumeVariant.job_id,
            ResumeVariant.version_num,
            ResumeVariant.profile_version,
            ResumeVariant.prompt_hash,
            ResumeVariant.created_at,
            ResumeVariant.gap_flags_json,
            ResumeVariant.tailoring_plan_json["kind"].as_string().label("kind"),
        )
        .where(ResumeVariant.job_id == job_id, ResumeVariant.user_id == user.id)
        .order_by(ResumeVariant.version_num.desc())
    )
    return (await db.execute(query)).mappings().all()


@router.get("/variants/{variant_id}", response_model=VariantView)
async def get_variant(
    variant_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ResumeVariant:
    variant = await db.scalar(
        select(ResumeVariant).where(
            ResumeVariant.user_id == user.id, ResumeVariant.id == variant_id
        )
    )
    if variant is None:
        raise HTTPException(404, "Variant not found.")
    return variant


@router.post("/variants/{variant_id}/render", status_code=201, response_model=VariantView)
async def export_variant(
    body: RenderRequest,
    draft: ResumeVariant = Depends(get_variant),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if draft.tailoring_plan_json.get("kind") != "draft":
        raise HTTPException(409, "Select a review draft.")
    report = draft.validation_report_json
    eligible = {r["id"]: r for r in report["bullets"] if r["eligible"]}
    if not set(body.approved_bullet_ids) <= eligible.keys():
        raise HTTPException(422, "Select only eligible suggestions from this draft.")
    rows = [eligible[key] for key in body.approved_bullet_ids]
    expected = {c["id"]: c for row in rows for c in row["originals"]}
    profile = await _get_or_create_profile(db, user)
    await recheck(db, user.id, expected)
    banned = await banned_facts(db, user.id)
    for row in rows:
        item = Suggestion(**{k: row[k] for k in Suggestion.model_fields})
        if check(item, expected, profile.skill_aliases_json, banned):
            raise HTTPException(409, "Supporting facts or aliases changed. Tailor again.")
    header = ContactHeaderSchema()
    if body.contact_source_doc_id:
        data = await db.scalar(
            select(SourceDocument.contact_header_json).where(
                SourceDocument.id == body.contact_source_doc_id, SourceDocument.user_id == user.id
            )
        )
        if data is None:
            raise HTTPException(404, "Contact document not found.")
        header = ContactHeaderSchema.model_validate(data)
    markdown, html = render(rows, header)
    return await append_variant(
        db,
        ResumeVariant(
            user_id=user.id,
            job_id=draft.job_id,
            profile_version=draft.profile_version,
            prompt_hash=draft.prompt_hash,
            tailoring_plan_json={
                **draft.tailoring_plan_json,
                "kind": "export",
                "draft_id": str(draft.id),
            },
            validation_report_json={**report, **body.model_dump(mode="json")},
            gap_flags_json=draft.gap_flags_json,
            rendered_html=html,
            rendered_markdown=markdown,
        ),
    )
