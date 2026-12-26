"""User-scoped manual job intake and immutable ranking snapshots."""

import asyncio
import json
import uuid
from datetime import UTC, datetime
from typing import Literal, get_args

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.api.deps import get_llm_client
from app.api.profile import _get_or_create_profile
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import (
    CandidateProfile,
    Job,
    JobScore,
    Listing,
    ResumeVariant,
    SkillEvidence,
    User,
)
from app.db.session import get_db
from app.jobs import feedback, related
from app.jobs.decisions import evaluate, fingerprint
from app.jobs.extraction import cached as cached_extraction
from app.jobs.extraction import extract, merge
from app.jobs.handled import built
from app.jobs.schemas import (
    ApplicationUpdate,
    ExtractedJob,
    Facts,
    JobDetail,
    JobPage,
    JobView,
    ManualSubmission,
    Milestone,
    OutcomeUpdate,
    ScoringWarning,
)
from app.jobs.scoring import baseline, hard_rules
from app.llm.connection import configured
from app.llm.errors import BudgetExceededError, LLMError
from app.llm.openai_compat import OpenAICompatClient
from app.resume.experience import evidence as experience_evidence
from app.resume.schemas import CandidateProfileUpdateRequest

router = APIRouter(prefix="/api/jobs", tags=["jobs"])
# Bound lock memory while coalescing concurrent submissions in the Phase 1 worker.
_locks = [asyncio.Lock() for _ in range(128)]


def owned(user_id: uuid.UUID):
    return (
        select(Job, JobScore, built(user_id))
        .join(JobScore, feedback.intake_score(user_id))
        .where(Job.user_id == user_id)
    )


def summary(job: Job, score: JobScore, package_built: bool = False) -> JobView:
    submitted = job.submitted_resume or {}
    return JobView(
        id=job.id,
        application_state=job.application_state,
        outcomes=job.outcomes or {},
        submitted_variant_id=submitted.get("id"),
        submitted_version=submitted.get("version"),
        external_resume=submitted.get("external", False),
        next_action=job.next_action,
        tracking_revision=job.tracking_revision,
        activity_at=job.activity_at or score.scored_at,
        dismissal=job.dismissal,
        package_built=package_built,
        title=job.title,
        company=job.company,
        source_url=job.source_url,
        location_raw=job.location_raw,
        work_mode=job.work_mode,
        score=score,
    )


def detail(job: Job, score: JobScore, package_built: bool = False) -> JobDetail:
    return JobDetail(
        **summary(job, score, package_built).model_dump(),
        description_plain=job.description_plain,
        extracted_json=job.extracted_json,
    )


def _ranked(user_id: uuid.UUID, sort: str = "original"):
    priority = []
    if sort == "recent":
        priority.append(func.coalesce(Job.activity_at, JobScore.scored_at).desc())
    elif sort == "due":
        priority.append(Job.next_action["due"].as_string().asc().nulls_last())
    return (
        owned(user_id)
        .options(defer(Job.description_plain), defer(Job.extracted_json))
        .order_by(
            *priority,
            JobScore.passed_hard_rules.desc(),
            JobScore.final_score.desc().nulls_last(),
            JobScore.breakdown_json["preferred"]["ratio"].as_float().desc().nulls_last(),
            JobScore.breakdown_json["preference_fit"].as_float().desc().nulls_last(),
            Job.title,
            Job.company,
            Job.id,
        )
    )


@router.get("")
async def ranked_jobs(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[JobView]:
    stmt = _ranked(user.id)
    return [summary(*row) for row in await db.execute(stmt)]


@router.get("/page")
async def job_page(
    view: Literal["in_progress", "archive"],
    search: str = Query("", max_length=300),
    status: Literal["all", "unapplied", "applied", "awaiting"] = "all",
    sort: Literal["original", "recent", "due"] = "original",
    offset: int = Query(0, ge=0, le=2147483647),
    limit: int = Query(20, ge=0, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> JobPage:
    """Return ranked applications, or just tab counts when limit is zero."""
    active = Job.application_state == "in_progress"
    matched = active if view == "in_progress" else ~active
    if phrase := search.strip():
        matched &= Job.title.icontains(phrase, autoescape=True) | Job.company.icontains(
            phrase, autoescape=True
        )
    applied = Job.outcomes["applied"].as_string().is_not(None)
    if status != "all":
        matched &= ~applied if status == "unapplied" else applied
    if status == "awaiting":
        for milestone in get_args(Milestone):
            if milestone != "applied":
                matched &= Job.outcomes[milestone].as_string().is_(None)
    counts = (
        select(func.count().filter(matched), func.count().filter(active))
        .select_from(Job)
        .join(JobScore, feedback.intake_score(user.id))
        .where(Job.user_id == user.id)
    )
    size, in_progress = (await db.execute(counts)).one()
    items = []
    if limit and offset < size:
        stmt = _ranked(user.id, sort).where(matched).offset(offset).limit(limit)
        items = [summary(*row) for row in await db.execute(stmt)]
    return JobPage(items=items, total=size, in_progress=in_progress)


@router.get("/agenda")
async def action_agenda(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[JobView]:
    """In-app reminders stay separate from the immutable digest and its email payload."""
    stmt = _ranked(user.id).where(
        Job.application_state == "in_progress", Job.next_action["due"].as_string().is_not(None)
    )
    return [summary(*row) for row in await db.execute(stmt)]


@router.get("/feedback")
async def feedback_report(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await feedback.report(db, user.id)


@router.get("/{job_id}")
async def job_detail(
    job_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> JobDetail:
    row = (await db.execute(owned(user.id).where(Job.id == job_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "Job not found.")
    return detail(*row)


@router.put("/{job_id}/outcomes")
async def update_outcomes(
    job_id: uuid.UUID,
    body: OutcomeUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> JobView:
    row = (
        await db.execute(owned(user.id).where(Job.id == job_id).with_for_update(of=Job))
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Job not found.")
    job = row[0]
    update = body.model_dump(mode="json")
    if (job.outcomes or {}) != update["original"] or (
        body.tracking_revision is not None and body.tracking_revision != job.tracking_revision
    ):
        raise HTTPException(
            409,
            "Application history changed elsewhere. Copy your edits, reload the page, "
            "then review the latest dates and reapply your changes.",
        )
    # Date-only clients preserve the next action and any existing attachment.
    if body.submitted_variant_id:
        version = await db.scalar(
            select(ResumeVariant.version_num).where(
                ResumeVariant.id == body.submitted_variant_id,
                ResumeVariant.job_id == job_id,
                ResumeVariant.user_id == user.id,
                ResumeVariant.tailoring_plan_json["kind"].as_string() == "export",
            )
        )
        if version is None:
            raise HTTPException(404, "That saved résumé is unavailable for this application.")
        job.submitted_resume = {"id": str(body.submitted_variant_id), "version": version}
    elif body.external_resume:
        job.submitted_resume = {"external": True}
    elif "applied" not in body.outcomes or body.model_fields_set & {
        "submitted_variant_id",
        "external_resume",
    }:
        job.submitted_resume = None
    if "next_action" in body.model_fields_set:
        job.next_action = update["next_action"]
    job.outcomes = update["outcomes"] or None
    job.tracking_revision += 1
    job.activity_at = datetime.now(UTC)
    result = summary(*row)
    await db.commit()
    return result


@router.put("/{job_id}/application")
async def update_application(
    job_id: uuid.UUID,
    body: ApplicationUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> JobView:
    row = (
        await db.execute(owned(user.id).where(Job.id == job_id).with_for_update(of=Job))
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Job not found.")
    job = row[0]
    job.application_state = body.state
    job.activity_at = datetime.now(UTC)
    job.dismissal = (
        body.dismissal.model_dump() if body.state == "dismissed" and body.dismissal else None
    )
    result = summary(*row)
    await db.commit()
    return result


# Ephemeral key for the single API worker. Keep pending facts out of URLs,
# logs and storage. A restart invalidates pending confirmations.
_confirmations = Fernet(Fernet.generate_key())


def read_confirmation(token, binding):
    if token:
        try:
            saved = json.loads(_confirmations.decrypt(token, ttl=900))
        except InvalidToken:
            saved = None
        if not saved or saved["binding"] != binding:
            raise HTTPException(409, "Scoring confirmation expired or changed. Start again.")
        return saved["warnings"], saved["facts"]
    return [], None


def warning(response, binding, reasons, facts=None):
    payload = dict(binding=binding, warnings=reasons, facts=facts)
    token = _confirmations.encrypt(json.dumps(payload).encode()).decode()
    response.status_code = 200
    return ScoringWarning(
        warnings=reasons, confirmation=token, stage="extracted" if facts else "preflight"
    )


def conflicts(job, prefs, today, metadata):
    result = evaluate(job, prefs.criteria, prefs, "", today, metadata)
    reasons = result["reasons"] + result["requirements"]
    if result["reason"] == "confirm_salary":
        reasons.append(result["reason"])
    if result["region_note"] in {"confirm_location", "confirm_remote_eligibility"}:
        reasons.append(result["region_note"])
    return reasons


@router.post("/related/{key}/dismiss")
async def dismiss_related(
    key: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    row = await db.get(SkillEvidence, (user.id, key), with_for_update=True)
    if not row:
        raise HTTPException(404, "Evidence not found.")
    row.dismissed = True
    await db.commit()
    return {"dismissed": True}


@router.post("/manual", status_code=201)
async def manual_job(
    body: ManualSubmission,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(configured),
    client: OpenAICompatClient = Depends(get_llm_client),
) -> JobDetail | ScoringWarning:
    key = body.identity()
    uid = user.id
    lookup = owned(uid).where(Job.canonical_url_hash == key)
    # Release any authentication connection before waiting for another submission.
    await db.commit()
    async with _locks[hash((uid, key)) % len(_locks)]:
        existing = (await db.execute(lookup)).one_or_none()
        if existing:
            response.status_code = 200
            return detail(*existing)
        current = await _get_or_create_profile(db, user)
        version = current.version
        profile = CandidateProfileUpdateRequest(
            preferences=current.preferences_json,
            expanded_roles=current.expanded_roles_json,
            skill_aliases=current.skill_aliases_json,
        )
        prefs = profile.preferences
        metadata = None
        if prefs.criteria:
            metadata = await db.scalar(
                select(Listing.source_metadata)
                .where(Listing.user_id == uid, Listing.canonical_url_hash == key)
                .order_by(Listing.misses, Listing.first_seen_at, Listing.id)
                .limit(1)
            )
        await db.commit()
        today = datetime.now(UTC).date()
        supplied = body.model_dump(include=set(Facts.model_fields), exclude_none=True)
        facts = Facts(**supplied)
        binding = fingerprint(
            str(uid), body.model_dump(mode="json"), version, prefs.model_dump(mode="json"), metadata
        )
        acknowledged, cached = read_confirmation(body.confirmation, binding)
        original = []
        if prefs.criteria:
            original = conflicts(body, prefs, today, metadata)
            if not set(original) <= set(acknowledged):
                return warning(response, binding, original, cached)
            reasons = []
        else:
            reasons = hard_rules(body, facts, prefs, today)
        breakdown = {}
        total = None
        if not reasons:
            if cached:
                facts = ExtractedJob.model_validate(cached)
            else:
                extracted = await cached_extraction(db, uid, body, settings.llm_fast_model)
                await db.commit()
                if extracted is None:
                    try:
                        extracted = await extract(body, uid, client, settings.llm_fast_model)
                    except BudgetExceededError as exc:
                        raise HTTPException(429, str(exc)) from exc
                    except LLMError as exc:
                        raise HTTPException(
                            502, f"Job extraction failed ({exc.error_code})."
                        ) from exc
                facts = merge(extracted, body)
            if prefs.criteria:
                merged = body.model_copy(update=facts.model_dump(include=set(Facts.model_fields)))
                after = conflicts(merged, prefs, datetime.now(UTC).date(), metadata)
                original = list(dict.fromkeys(original + after))
                if not set(original) <= set(acknowledged):
                    return warning(response, binding, original, facts.model_dump(mode="json"))
            else:
                reasons = hard_rules(body, facts, prefs, today)
            if not reasons:
                claims = await experience_evidence(db, uid)
                breakdown = baseline(facts, profile, claims, posting=body)
                if (await db.scalar(select(User.matching).where(User.id == uid)) or {}).get(
                    "related_experience"
                ) is True:
                    original_claims = {c.id: c.claim_text for c in claims}
                    evidence = await related.resolve(
                        db, uid, [breakdown], client, settings.llm_fast_model
                    )
                    claims = await experience_evidence(db, uid, lock=True)
                    breakdown = baseline(facts, profile, claims, posting=body)
                    if original_claims == {c.id: c.claim_text for c in claims}:
                        related.apply(breakdown, evidence)
                total = breakdown["qualification"]
                if prefs.criteria:
                    breakdown["preflight"] = dict(
                        original_reasons=original,
                        acknowledged=acknowledged,
                        outcome="overridden" if acknowledged else "passed",
                    )
            latest = await db.scalar(
                select(CandidateProfile.version)
                .where(CandidateProfile.user_id == uid)
                .order_by(CandidateProfile.version.desc())
                .limit(1)
                .with_for_update(read=True)
            )
            if latest != version:
                raise HTTPException(409, "Profile changed while scoring. Start again.")
        breakdown["filter_reasons"] = reasons
        breakdown["unknowns"] = [k for k, v in facts.model_dump().items() if v is None]
        data = facts.model_dump(mode="json")
        job = Job(
            id=uuid.uuid4(),
            user_id=uid,
            canonical_url_hash=key,
            source_url=str(body.url) if body.url else None,
            title=body.title,
            company=body.company,
            normalized_company=body.company.casefold(),
            description_plain=body.description,
            extracted_json=data,
            location_raw=facts.location,
            work_mode=facts.work_mode,
            salary_min=data.get("salary_min"),
            salary_max=data.get("salary_max"),
        )
        score = JobScore(
            user_id=uid,
            job=job,
            profile_version=version,
            passed_hard_rules=not reasons,
            filter_reason=", ".join(reasons) or None,
            baseline_score=total,
            final_score=total,
            breakdown_json=breakdown,
        )
        db.add(score)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            winner = (await db.execute(lookup)).one_or_none()
            if not winner:
                raise
            response.status_code = 200
            return detail(*winner)
        return detail(job, score)
