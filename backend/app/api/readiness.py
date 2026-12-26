"""Owner-only local comparisons. Never create a score, a variant or a provider call."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.jobs import conflicts, owned
from app.api.variants import plan_for, posting
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import CandidateProfile, Job, Listing, User
from app.db.session import get_db
from app.jobs.schemas import ExtractedJob, ManualJob
from app.jobs.scoring import baseline, hard_rules
from app.llm.connection import resolve
from app.llm.pricing import compute_cost_usd, estimate_input_tokens
from app.prompts.loader import load_prompt
from app.resume import documents, dossier, drafting, responsibilities
from app.resume.experience import evidence
from app.resume.library import library
from app.resume.schemas import CandidateProfileUpdateRequest, ContactHeaderSchema
from app.resume.tailoring import WRITER_VERSION

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


async def estimate(db, user, settings, rows, master, job, contact):
    cfg, problem = resolve(user, settings)
    if problem:
        return None
    deep = cfg.for_slot("deep")
    header = ContactHeaderSchema.model_validate(contact or {})
    messages = load_prompt("tailor_resume", WRITER_VERSION).render_messages(
        job=dossier.safe_json(job),
        master=master + await documents.guidance(db, user.id, rows),
        budget=drafting.budget(rows, header),
    )
    # Approximate each pass with the full writer input plus a draft on later
    # passes. Allow each stage its configured output reservation. No repairs.
    writer = estimate_input_tokens(messages)
    outputs = sum(
        cfg.output_limit(task) for task in ("tailor_resume", "review_resume", "fit_resume")
    )
    inputs = writer * 3 + cfg.output_limit("tailor_resume") * 2
    cost = compute_cost_usd(deep.llm_deep_model, inputs, outputs, deep)
    return {"tokens": inputs + outputs, "usd": str(cost) if cost else None}


async def current_fit(db, uid, job, original):
    data = job.extracted_json or {}
    if "required_skills" not in data:
        return None
    profile = await db.scalar(
        select(CandidateProfile)
        .where(CandidateProfile.user_id == uid)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
    )
    current = (
        CandidateProfileUpdateRequest(
            preferences=profile.preferences_json,
            expanded_roles=profile.expanded_roles_json,
            skill_aliases=profile.skill_aliases_json,
        )
        if profile
        else CandidateProfileUpdateRequest()
    )
    commute = original.get("commute") or {}
    try:
        facts = ExtractedJob.model_validate({"preferred_skills": [], "role_family": None, **data})
        source = ManualJob(
            title=job.title,
            company=job.company,
            description=job.description_plain,
            **(
                {"commute_" + commute["unit"]: commute["estimate"]}
                if commute.get("source") == "manual" and commute.get("unit") in ("km", "minutes")
                else {}
            ),
        )
    except ValidationError:
        return None
    result = baseline(facts, current, await evidence(db, uid), posting=source)
    prefs = current.preferences
    today = datetime.now(UTC).date()
    reasons = (
        conflicts(source.model_copy(update=facts.model_dump()), prefs, today, None)
        if prefs.criteria
        else hard_rules(source, facts, prefs, today)
    )
    return {
        "qualification": result["qualification"],
        "preference_fit": result["preference_fit"],
        "filter_reasons": reasons,
        **{
            group: {
                "matched": list(result[group]["matches"]),
                "partial": list(result[group]["partial"]),
                "missing": result[group]["gaps"],
            }
            for group in ("required", "preferred")
        },
    }


@router.get("/listings/{listing_id}/estimate")
async def listing_estimate(
    listing_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Estimate Deep from an unscored posting without running Fast or creating a job."""
    raw = await db.scalar(
        select(Listing.posting).where(Listing.id == listing_id, Listing.user_id == user.id)
    )
    if raw is None:
        raise HTTPException(404, "Listing not found.")
    rows, contacts, default, names, banned, *_ = await library(db, user.id)
    safe = posting(
        Job(title=raw["title"], company=raw["company"], description_plain=raw["description"]),
        names,
        banned,
    )
    master, _ = dossier.master(rows)
    return {
        "estimate": await estimate(db, user, settings, rows, master, safe, contacts.get(default))
    }


@router.get("/{job_id}/readiness")
async def readiness(
    job_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    record = (await db.execute(owned(user.id).where(Job.id == job_id))).one_or_none()
    if record is None:
        raise HTTPException(404, "Job not found.")
    job, score, _ = record
    rows, contacts, default, names, banned, version, _, aliases = await library(db, user.id)
    safe = posting(job, names, banned)
    master, ids = dossier.master(rows)
    citable = {key: rows[key] for key in ids}
    plan = plan_for(
        safe["description_plain"], job.extracted_json or {}, citable, aliases, names, banned
    )
    report = responsibilities.report(plan, citable, [], None)
    items = []
    for item in report["items"]:
        fact = citable[item["primary_id"]]["originals"][0] if item["primary_id"] else None
        items.append(
            {
                "label": item["label"],
                "priority": item["priority"],
                "available": item["available"],
                "example": fact["claim_text"] if fact else None,
                "context": fact["employer_or_context"] if fact else None,
            }
        )
    return {
        "profile_version": version,
        "fit": await current_fit(db, user.id, job, score.breakdown_json),
        "items": items,
        "complete": report["complete"],
        "estimate": await estimate(db, user, settings, rows, master, safe, contacts.get(default)),
    }
