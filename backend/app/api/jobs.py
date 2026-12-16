"""User-scoped manual job intake and immutable ranking snapshots."""

import asyncio
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.api.deps import get_llm_client
from app.api.profile import _get_or_create_profile
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import Job, JobScore, ProfileClaim, User
from app.db.session import get_db
from app.jobs.schemas import ExtractedJob, Facts, JobDetail, JobView, ManualJob
from app.jobs.scoring import baseline, hard_rules
from app.llm.connection import configured
from app.llm.errors import BudgetExceededError, LLMError
from app.llm.openai_compat import OpenAICompatClient
from app.prompts.loader import load_prompt
from app.resume.schemas import CandidateProfileUpdateRequest

router = APIRouter(prefix="/api/jobs", tags=["jobs"])
# Bound lock memory while coalescing concurrent submissions in the Phase 1 worker.
_locks = [asyncio.Lock() for _ in range(128)]


def owned(user_id: uuid.UUID):
    return (
        select(Job, JobScore)
        .join(JobScore, Job.id == JobScore.job_id)
        .where(Job.user_id == user_id, JobScore.user_id == user_id)
    )


def summary(job: Job, score: JobScore) -> JobView:
    return JobView(
        id=job.id,
        title=job.title,
        company=job.company,
        source_url=job.source_url,
        location_raw=job.location_raw,
        work_mode=job.work_mode,
        score=score,
    )


def detail(job: Job, score: JobScore) -> JobDetail:
    return JobDetail(
        **summary(job, score).model_dump(),
        description_plain=job.description_plain,
        extracted_json=job.extracted_json,
    )


@router.get("")
async def ranked_jobs(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[JobView]:
    stmt = (
        owned(user.id)
        .options(defer(Job.description_plain), defer(Job.extracted_json))
        .order_by(
            JobScore.passed_hard_rules.desc(),
            JobScore.final_score.desc().nulls_last(),
            Job.title,
            Job.company,
            Job.id,
        )
    )
    return [summary(job, score) for job, score in await db.execute(stmt)]


@router.get("/{job_id}")
async def job_detail(
    job_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> JobDetail:
    row = (await db.execute(owned(user.id).where(Job.id == job_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "Job not found.")
    return detail(*row)


async def extract(
    body: ManualJob, user_id: uuid.UUID, client: OpenAICompatClient, model: str
) -> ExtractedJob:
    prompt = load_prompt("extract_jd", "v2")
    job_json = body.model_dump_json(include={"title", "company", "description"})
    job_json = job_json.replace("<", r"\u003c").replace(">", r"\u003e")
    try:
        result = await client.complete_structured(
            user_id=user_id,
            model=model,
            slot="fast",
            task_type=prompt.task_type,
            messages=prompt.render_messages(job_json=job_json),
            response_schema=ExtractedJob,
            prompt_version=prompt.version,
            prompt_hash=prompt.prompt_hash,
        )
    except BudgetExceededError as exc:
        raise HTTPException(429, str(exc)) from exc
    except LLMError as exc:
        raise HTTPException(502, f"Job extraction failed ({exc.error_code}).") from exc
    return result.parsed


@router.post("/manual", status_code=201)
async def manual_job(
    body: ManualJob,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(configured),
    client: OpenAICompatClient = Depends(get_llm_client),
) -> JobDetail:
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
        await db.commit()
        today = datetime.now(UTC).date()
        supplied = body.model_dump(include=set(Facts.model_fields), exclude_none=True)
        facts = Facts(**supplied)
        reasons = hard_rules(body, facts, profile.preferences, today)
        breakdown = {}
        total = None
        if not reasons:
            facts = await extract(body, uid, client, settings.llm_fast_model)
            facts = facts.model_copy(update=supplied)
            reasons = hard_rules(body, facts, profile.preferences, today)
            if not reasons:
                claims = await db.scalars(
                    select(ProfileClaim).where(
                        ProfileClaim.user_id == uid, ProfileClaim.verified_by_user.is_(True)
                    )
                )
                breakdown = baseline(facts, profile, list(claims), posting=body)
                total = round(sum(breakdown["points"].values()), 2)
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
