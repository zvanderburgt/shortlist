"""Verified selections, reviewed wording and append-only resume exports."""

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_llm_client
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import (
    CandidateProfile,
    Job,
    ResumeVariant,
    SourceDocument,
    User,
)
from app.db.session import get_db
from app.llm.connection import configured
from app.llm.errors import BudgetExceededError, LLMError
from app.llm.openai_compat import OpenAICompatClient
from app.prompts.loader import load_prompt
from app.resume.assembly import (
    PRINT_LIMIT,
    Revision,
    Selection,
    assessment,
    candidates,
    editorial_review,
    eligible,
    fit,
    gap_flags,
    print_height,
    scrub,
    validate,
)
from app.resume.constraints import banned_facts
from app.resume.experience import ancestry, evidence, limits, resolved
from app.resume.export import render, section
from app.resume.schemas import ContactHeaderSchema
from app.resume.tailoring import VariantSummary, VariantView
from app.resume.validator import prohibited
from app.resume.writing import FollowUp, Suggestion, automatic, polish, profile_line, supported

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


def safe_json(value) -> str:
    return json.dumps(value).replace("<", r"\u003c").replace(">", r"\u003e")


async def library(db, uid, *, lock=False, memory=None):
    def query(model):
        stmt = select(model).where(model.user_id == uid).execution_options(populate_existing=True)
        return stmt.with_for_update() if lock else stmt

    profile = await db.scalar(
        query(CandidateProfile).order_by(CandidateProfile.version.desc()).limit(1)
    )
    prefs = profile.preferences_json if profile else {}
    documents = {
        str(d.id): d
        for d in await db.scalars(
            query(SourceDocument).order_by(SourceDocument.uploaded_at.desc(), SourceDocument.id)
        )
    }
    names = {
        d.contact_header_json["full_name"]
        for d in documents.values()
        if d.contact_header_json.get("full_name")
    }
    claims = await evidence(db, uid, "resume", lock=lock, memory=memory)
    banned = await banned_facts(db, uid)
    rows = eligible(claims, documents, prefs, banned, names)
    contacts = {
        key: d.contact_header_json
        for key, d in documents.items()
        if d.confirmed_at and ContactHeaderSchema.approved(d.contact_header_json)
    }
    default = prefs.get("resume_contact")
    if default is None:
        allowed = prefs.get("resume_sources")
        default = next((key for key in contacts if allowed is None or key in allowed), None)
    skipped = sum(c.kind != "heading" for c in claims) - len(rows)
    return (
        rows,
        contacts,
        default or None,
        names,
        banned,
        profile.version if profile else 1,
        skipped,
        profile.skill_aliases_json if profile else {},
    )


async def save_export(
    db,
    uid,
    job_id,
    rows,
    selected,
    contact,
    prompt_hash,
    parent=None,
    prompt_version=None,
    *,
    suggestions=(),
    follow_ups=(),
    approved=(),
    outbound=None,
):
    memory = {}
    current, contacts, default, names, banned, version, skipped, aliases = await library(
        db, uid, lock=True, memory=memory
    )
    if parent is None and contact != default:
        raise HTTPException(409, "Contact preference changed. Build again.")
    if contact and contact not in contacts:
        raise HTTPException(409, "Choose a confirmed document with contact details.")
    try:
        validate(selected, rows)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    # Interview decisions update the row timestamp, not its evidence. Permissions
    # and scoped exclusions have already been reapplied to the current library.
    def content(row):
        return [{k: v for k, v in c.items() if k != "updated_at"} for c in row["originals"]]

    unchanged = {k for k in current.keys() & rows.keys() if content(current[k]) == content(rows[k])}
    if not set(selected) <= unchanged:
        raise HTTPException(409, "Evidence changed. Build the resume again.")
    for key in unchanged:
        current[key]["reason"] = rows[key].get("reason")
    header = ContactHeaderSchema.model_validate(contacts.get(contact, {}))
    job = await owned_job(db, uid, job_id)
    wording = []
    accepted = []
    summary = None
    initial = outbound is not None
    diagnostics = {}
    auto = []
    if initial:
        model_ids = selected
        sent = {item["id"] for item in outbound}
        if not sent <= unchanged:
            raise HTTPException(409, "Evidence changed. Build the resume again.")
        diagnostics = {"sent": len(sent), "ranked": len(model_ids), "proposed": len(suggestions)}
        suggestions = [s for s in suggestions if set(s.source_ids) <= set(model_ids)]
        model_count = len(suggestions)
        # Provide local copy edits even when the model skips a verbose line.
        for key in model_ids:
            row = current[key]
            source = row["originals"][0]["claim_text"]
            edited = polish(source)
            if section(row) == "experience" and edited != source and len(edited) <= 450:
                suggestions.append(Suggestion(kind="bullet", source_ids=[key], text=edited))
        if not any(section(current[k]) == "summary" for k in model_ids):
            lead = next(k for k in model_ids if section(current[k]) == "experience")
            for key in [*model_ids, *sorted(unchanged - set(model_ids))]:
                if rows[key].get("specialty") and (
                    line := profile_line(current[lead], current[key])
                ):
                    suggestions.append(
                        Suggestion(kind="summary", source_ids=[lead, key], text=line)
                    )
                    break
        diagnostics["local"] = len(suggestions) - model_count
        suggestions.sort(key=lambda s: not automatic(s, current))

    def inherited_limits(key):
        return [rule for item in ancestry(memory[key], memory) for rule in limits(item)]

    targets = set()
    for index, suggestion in enumerate(suggestions):
        target = suggestion.source_ids[0] if suggestion.kind == "bullet" else None
        if (
            target in targets
            or not set(suggestion.source_ids) <= unchanged
            or not supported(
                suggestion,
                current,
                banned + [rule for k in suggestion.source_ids for rule in inherited_limits(k)],
            )
            or scrub(suggestion.text, names) != suggestion.text
        ):
            continue
        targets.add(target)
        if not initial and index in approved and set(suggestion.source_ids) <= set(selected):
            accepted.append(len(wording))
        wording.append(suggestion.model_dump())
    if len(accepted) != len(approved):
        raise HTTPException(
            409, "Wording or supporting evidence changed. Review the selection again."
        )

    def rewritten(row, text):
        original, *parents = row["originals"]
        return {**row, "originals": [dict(original, claim_text=text), *parents]}

    if initial:
        fitted = {k: dict(row) for k, row in rows.items() if k in unchanged}
        for i, item in enumerate(wording):
            suggestion = Suggestion.model_validate(item)
            if automatic(suggestion, current):
                auto.append(i)
                if item["kind"] == "bullet":
                    key = item["source_ids"][0]
                    fitted[key] = rewritten(current[key], item["text"])
        omissions = {}
        intro = next((wording[i] for i in auto if wording[i]["kind"] == "summary"), None)
        try:
            selected = fit(model_ids, fitted, header, omissions=omissions, summary_option=intro)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        for key, row in fitted.items():
            current[key]["reason"] = row.get("reason")
            if key in selected and key not in model_ids:
                current[key]["reason"] = "Added locally · " + (row.get("reason") or section(row))
            if key not in selected:
                reason = "Outside candidate limit" if key not in sent else "Not ranked by model"
                if section(row) in ("stack", "education"):
                    reason = "Optional local detail"
                current[key]["omission"] = omissions.get(key, reason)
        diagnostics["page_excluded"] = sum(v == "Page limit" for v in omissions.values())
        accepted = [
            i
            for i in auto
            if set(wording[i]["source_ids"]) <= set(selected)
            and (
                wording[i]["kind"] != "summary"
                or print_height([fitted[k] for k in selected], header, wording[i]["text"])
                <= PRINT_LIMIT
            )
        ]
    display = {key: current[key] for key in selected}
    for i in accepted:
        item = wording[i]
        if item["kind"] == "summary":
            summary = item["text"]
        else:
            key = item["source_ids"][0]
            display[key] = rewritten(current[key], item["text"])
    output = list(display.values())
    if initial:
        diagnostics["estimated_points"] = round(print_height(output, header, summary))
        diagnostics["limit_points"] = round(PRINT_LIMIT)
    gaps = gap_flags(job.extracted_json or {}, aliases, current, output, summary)
    markdown, html = render(output, header, summary)
    questions = {}
    for question in follow_ups:
        row = current.get(question.source_id)
        if question.source_id in unchanged and row["supports"]:
            source = memory[question.source_id]
            scope = source.parent_id or (source.experience or {}).get("anchor") or source.id
            if not resolved(memory[scope], question.topic, memory):
                questions.setdefault((scope, question.topic), question.model_dump())
    return await append_variant(
        db,
        ResumeVariant(
            user_id=uid,
            job_id=job_id,
            profile_version=version,
            prompt_hash=prompt_hash,
            tailoring_plan_json={
                "kind": "export",
                "prompt_version": prompt_version,
                "parent_id": parent,
                "selected_claim_ids": selected,
            },
            validation_report_json={
                "choices": list(current.values()),
                "suggestions": wording,
                "rejected_suggestions": (
                    diagnostics["proposed"] + diagnostics["local"] if initial else len(suggestions)
                )
                - len(wording),
                "generation": diagnostics or None,
                "editorial": editorial_review(current, output),
                "automatic_suggestions": accepted if initial else [],
                "approved_suggestions": [] if initial else accepted,
                "follow_ups": list(questions.values()),
                "check_print_fit": print_height(output, header, summary) > PRINT_LIMIT,
                "contact_source_doc_id": contact,
                "skipped": skipped,
            },
            gap_flags_json=gaps,
            rendered_html=html,
            rendered_markdown=markdown,
        ),
    )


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
    rows, contacts, default, names, banned, _, _, aliases = await library(db, uid)
    if default and default not in contacts:
        raise HTTPException(
            409, "Review your default contact details in Job Preferences before building."
        )
    score = assessment(job.extracted_json or {}, aliases, rows.values())
    job_data = {k: scrub(getattr(job, k), names) for k in ("title", "company", "description_plain")}
    for key, text in job_data.items():
        job_data[key] = "\n".join(
            line for line in text.splitlines() if not prohibited(line, banned)
        )
    requirements = job.extracted_json or {}
    skills = [
        skill
        for field in ("required_skills", "preferred_skills")
        for skill in requirements.get(field) or []
        if isinstance(skill, str)
    ]
    focus = " ".join(skills) or job_data["description_plain"]
    outbound = candidates(
        rows, score, job_data["title"] + " " + focus, title_text=job_data["title"]
    )
    if not any(item["section"] == "experience" for item in outbound):
        raise HTTPException(
            409,
            "Confirm an experience bullet and its headings in Experience. "
            "Check your source selection and remove contact details from bullets.",
        )
    prompt = load_prompt("tailor_resume", "v6")
    messages = prompt.render_messages(job=safe_json(job_data), claims=safe_json(outbound))

    async def still_allowed():
        current, _, _, current_names, current_banned, *_ = await library(db, uid)
        await db.commit()
        return (
            names == current_names
            and banned == current_banned
            and current.keys() == rows.keys()
            and all(current[k]["originals"] == rows[k]["originals"] for k in rows)
        )

    await db.commit()
    try:
        result = await client.complete_structured(
            user_id=uid,
            slot="deep",
            task_type=prompt.task_type,
            messages=messages,
            response_schema=Selection,
            still_allowed=still_allowed,
            model=settings.llm_deep_model,
            prompt_version=prompt.version,
            prompt_hash=prompt.prompt_hash,
        )
    except BudgetExceededError as exc:
        raise HTTPException(429, str(exc)) from exc
    except LLMError as exc:
        if exc.error_code == "evidence_changed":
            raise HTTPException(409, "Evidence changed. Build the resume again.") from exc
        raise HTTPException(502, f"Tailoring failed ({exc.error_code}).") from exc
    ids = result.parsed.selected_claim_ids
    if not set(ids) <= {item["id"] for item in outbound}:
        raise HTTPException(409, "The model selected unavailable evidence. Retry the build.")
    return await save_export(
        db,
        uid,
        job_id,
        rows,
        ids,
        default,
        prompt.prompt_hash,
        prompt_version=prompt.version,
        suggestions=result.parsed.suggestions,
        outbound=outbound,
        follow_ups=[q for q in result.parsed.follow_ups if q.source_id in ids],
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
    body: Revision,
    previous: ResumeVariant = Depends(get_variant),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    version = previous.tailoring_plan_json.get("prompt_version")
    if version not in ("v4", "v5", "v6"):
        raise HTTPException(409, "Build a new resume to edit this selection.")
    rows = {r["id"]: r for r in previous.validation_report_json["choices"]}
    return await save_export(
        db,
        user.id,
        previous.job_id,
        rows,
        body.selected_claim_ids,
        str(body.contact_source_doc_id) if body.contact_source_doc_id else None,
        previous.prompt_hash,
        str(previous.id),
        version,
        suggestions=[
            Suggestion.model_validate(s)
            for s in previous.validation_report_json.get("suggestions", [])
        ],
        follow_ups=[
            FollowUp.model_validate(q)
            for q in previous.validation_report_json.get("follow_ups", [])
        ],
        approved=body.approved_suggestions,
    )
