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
from app.llm.plan import PlanError
from app.prompts.loader import load_prompt
from app.resume import responsibilities, revisions
from app.resume.assembly import (
    PRINT_LIMIT,
    Revision,
    Selection,
    assessment,
    candidates,
    editorial_review,
    eligible,
    gap_flags,
    print_height,
    scrub,
    validate,
)
from app.resume.composition import Review, admissible, assemble, optional_excerpt, rewritten
from app.resume.constraints import banned_facts
from app.resume.experience import ancestry, evidence, limits, resolved
from app.resume.export import render, section
from app.resume.schemas import ContactHeaderSchema
from app.resume.tailoring import VariantSummary, VariantView
from app.resume.validator import prohibited
from app.resume.writing import (
    FollowUp,
    Suggestion,
    achievement_summary,
    automatic,
    polish,
    profile_line,
    recent_role,
    supported,
)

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


def posting(job, names, banned):
    data = {}
    for key in ("title", "company", "description_plain"):
        text = scrub(getattr(job, key), names)
        data[key] = "\n".join(line for line in text.splitlines() if not prohibited(line, banned))
    return data


def plan_for(description, requirements, rows, aliases, names, banned):
    safe = {
        field: [
            term
            for term in requirements.get(field) or []
            if isinstance(term, str) and not prohibited(term, banned) and scrub(term, names) == term
        ]
        for field in ("required_skills", "preferred_skills")
    }
    return responsibilities.plan(description, safe, rows, aliases)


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
    if memory is None:
        memory = {}
    claims = await evidence(db, uid, "resume", lock=lock, memory=memory)
    banned = await banned_facts(db, uid)
    rows = eligible(claims, documents, prefs, banned, names)
    revisions.bind_revisions(rows, memory, documents)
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


def authorization(rows, memory, names, banned):
    """Compare inherited restrictions even when a nonprinting anchor changes."""
    return (
        names,
        set(banned),
        {k: tuple(rule for c in ancestry(memory[k], memory) for rule in limits(c)) for k in rows},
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
    reviewed=(),
    audit=None,
    plan=None,
    permissions=None,
):
    memory = {}
    current, contacts, default, names, banned, version, skipped, aliases = await library(
        db, uid, lock=True, memory=memory
    )
    if permissions is not None and permissions != authorization(current, memory, names, banned):
        raise HTTPException(409, "Evidence changed. Build the resume again.")
    if parent is None and contact != default:
        raise HTTPException(409, "Contact preference changed. Build again.")
    if contact and contact not in contacts:
        raise HTTPException(409, "Choose a confirmed document with contact details.")
    try:
        validate(selected, rows)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    unchanged = {
        k for k in current.keys() & rows.keys() if revisions.same_evidence(rows[k], current[k])
    }
    if not set(selected) <= unchanged:
        raise HTTPException(409, "Evidence changed. Build the resume again.")
    for key in unchanged:
        if rows[key].get("reason") != "Combined with another bullet":
            current[key]["reason"] = rows[key].get("reason")
    header = ContactHeaderSchema.model_validate(contacts.get(contact, {}))
    job = await owned_job(db, uid, job_id)
    if plan is None:
        plan = plan_for(
            posting(job, names, banned)["description_plain"],
            job.extracted_json or {},
            current,
            aliases,
            names,
            banned,
        )
        for row in current.values():
            row.pop("_criteria", None)
            row.pop("demonstrations", None)
    wording = []
    accepted = []
    summary = None
    initial = outbound is not None
    diagnostics = {}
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
            intro = achievement_summary(current, model_ids)
            if intro:
                suggestions.append(intro)
            elif role := recent_role(current, model_ids):
                lead = next(k for k in model_ids if current[k]["originals"][-1] is role)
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
        suggestions = [*reviewed, *suggestions]
        diagnostics.update(audit or {})
        diagnostics["proposed"] += diagnostics.get("composed", 0)

    def inherited_limits(key):
        return [rule for item in ancestry(memory[key], memory) for rule in limits(item)]

    targets = set()
    verified = []
    for index, suggestion in enumerate(suggestions):
        if len(wording) >= 21:
            break
        keys = set(suggestion.source_ids)
        occupied = keys if suggestion.kind == "bullet" else {None}
        if targets & occupied or not keys <= unchanged:
            continue
        rules = banned + [rule for k in keys for rule in inherited_limits(k)]
        checked = suggestion in reviewed
        valid = admissible if checked else supported
        if (
            not valid(suggestion, current, rules)
            or scrub(suggestion.text, names) != suggestion.text
        ):
            continue
        targets.update(occupied)
        if checked:
            verified.append(len(wording))
        if not initial and index in approved and keys <= set(selected):
            accepted.append(len(wording))
        wording.append(suggestion.model_dump())
    if len(accepted) != len(approved):
        raise HTTPException(
            409, "Wording or supporting evidence changed. Review the selection again."
        )

    if initial:
        auto = [
            i
            for i, item in enumerate(wording)
            if i in verified or automatic(Suggestion.model_validate(item), current)
        ]
        omissions = {}
        try:
            selected, page, fitted = assemble(
                model_ids,
                {k: r for k, r in rows.items() if k in unchanged},
                [wording[i] for i in auto],
                header,
                omissions,
                job.extracted_json or {},
                aliases,
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        for key in model_ids:
            if key not in fitted and key not in selected:
                current[key]["omission"] = omissions.get(key, "Combined bullet omitted")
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
        for key, row in current.items():
            row["sent"] = key in sent
            row["ranked"] = bool(rows.get(key, {}).get("model_ranked"))
            row["promoted"] = bool(rows.get(key, {}).get("promoted"))
        accepted = [
            i
            for i in auto
            if set(wording[i]["source_ids"]) <= set(selected)
            and (
                wording[i]["kind"] != "summary"
                or print_height(page, header, wording[i]["text"]) <= PRINT_LIMIT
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
            for folded in item["source_ids"][1:]:
                del display[folded]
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
                "contact_revision": revisions.fingerprint(contacts.get(contact)),
                "responsibilities": responsibilities.report(plan, current, output, summary),
                "choices": list(current.values()),
                "suggestions": wording,
                "reviewed_indices": verified,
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
    memory = {}
    rows, contacts, default, names, banned, _, _, aliases = await library(db, uid, memory=memory)
    if default and default not in contacts:
        raise HTTPException(
            409, "Review your default contact details in Job Preferences before building."
        )
    score = assessment(job.extracted_json or {}, aliases, rows.values())
    job_data = posting(job, names, banned)
    requirements = job.extracted_json or {}
    plan = plan_for(job_data["description_plain"], requirements, rows, aliases, names, banned)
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
    header = ContactHeaderSchema.model_validate(contacts.get(default, {}))
    prompt = load_prompt("tailor_resume", "v8")
    messages = prompt.render_messages(
        job=safe_json(job_data),
        claims=safe_json(outbound),
        budget=round(PRINT_LIMIT - print_height([], header)),
    )

    # Snapshot values, not ORM objects refreshed in place during consent checks.
    permissions = authorization(rows, memory, names, banned)

    async def still_allowed():
        fresh = {}
        current, _, _, current_names, current_banned, *_ = await library(db, uid, memory=fresh)
        await db.commit()
        return (
            authorization(current, fresh, current_names, current_banned) == permissions
            and all(current[k]["evidence_revision"] == rows[k]["evidence_revision"] for k in rows)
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
    try:
        validate(ids, rows)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    for key in ids:
        rows[key]["model_ranked"] = True
    reviewed = []
    audit = {"composed": result.parsed.proposal_count, "ranked": len(ids), "review": "no_draft"}
    draft = []
    excerpts = []
    used = set()
    for item in result.parsed.composition:
        keys = set(item.source_ids)
        occupied = keys if item.kind == "bullet" else {None}
        if used & occupied or not keys <= set(ids):
            continue
        rules = banned + [
            rule for k in keys for c in ancestry(memory[k], memory) for rule in limits(c)
        ]
        if admissible(item, rows, rules) and scrub(item.text, names) == item.text:
            draft.append(item)
            used.update(occupied)
        elif (
            optional_excerpt(item, rows)
            and supported(item, rows, rules)
            and scrub(item.text, names) == item.text
        ):
            excerpts.append(item)
    audit["locally_filtered"] = audit["composed"] - len(draft) - len(excerpts)
    audit["proposed"] = len(result.parsed.suggestions)
    if "composition" in result.parsed.model_fields_set:
        review_prompt = load_prompt("review_resume", "v2")
        edits = [s.model_dump() for s in draft]
        provisional, page, _ = assemble(ids, rows, edits, header, {}, requirements, aliases)
        intro = next(
            (
                s.text
                for s in draft
                if s.kind == "summary"
                and set(s.source_ids) <= set(provisional)
                and print_height(page, header, s.text) <= PRINT_LIMIT
            ),
            None,
        )
        sent = {item["id"] for item in outbound}
        # Preserve the original provider boundary. Education, contact data,
        # unsent local additions and their headings stay on this server.
        preview, _ = render([r for r in page if r["id"] in sent], ContactHeaderSchema(), intro)
        try:
            review = (
                await client.complete_structured(
                    user_id=uid,
                    slot="deep",
                    task_type=review_prompt.task_type,
                    messages=review_prompt.render_messages(
                        job=safe_json(job_data),
                        claims=safe_json(outbound),
                        draft=safe_json(edits),
                        page=safe_json(preview),
                    ),
                    response_schema=Review,
                    still_allowed=still_allowed,
                    model=settings.llm_deep_model,
                    prompt_version=review_prompt.version,
                    prompt_hash=review_prompt.prompt_hash,
                )
            ).parsed
        except PlanError as exc:
            audit["review"] = "budget" if exc.status_code == 429 else "unavailable"
        except LLMError as exc:
            if exc.error_code == "evidence_changed":
                raise HTTPException(409, "Evidence changed. Build the resume again.") from exc
            audit["review"] = "budget" if isinstance(exc, BudgetExceededError) else "unavailable"
        else:
            reviewed = [s for i, s in enumerate(draft) if i in review.supported_indices]
            promoted = [
                k
                for k in dict.fromkeys(review.promote_ids)
                if k in sent and section(rows[k]) in ("experience", "skill", "highlights")
            ]
            for k in promoted:
                rows[k]["promoted"] = True
                rows[k]["reason"] = "Added coverage after draft review"
            ids = list(dict.fromkeys([ids[0], *promoted, *ids]))
            audit.update(
                review="complete",
                promoted=len(promoted),
                review_gaps=review.gaps,
                supported=len(reviewed),
            )
    return await save_export(
        db,
        uid,
        job_id,
        rows,
        ids,
        default,
        prompt.prompt_hash,
        prompt_version=prompt.version,
        suggestions=[*result.parsed.suggestions, *excerpts],
        outbound=outbound,
        reviewed=reviewed,
        audit=audit,
        plan=plan,
        permissions=permissions,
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


async def owned_variant(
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


@router.get("/variants/{variant_id}", response_model=VariantView)
async def get_variant(
    variant: ResumeVariant = Depends(owned_variant),
    db: AsyncSession = Depends(get_db),
):
    memory = {}
    rows, contacts, _, names, banned, *_ = await library(db, variant.user_id, memory=memory)
    view = VariantView.model_validate(variant)
    view.evidence_status = revisions.status(
        variant, rows, contacts, memory, banned, lambda text: scrub(text, names)
    )
    return view


@router.post("/variants/{variant_id}/render", status_code=201, response_model=VariantView)
async def export_variant(
    body: Revision,
    previous: ResumeVariant = Depends(owned_variant),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    version = previous.tailoring_plan_json.get("prompt_version")
    if version not in ("v4", "v5", "v6", "v7", "v8"):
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
        reviewed=[
            Suggestion.model_validate(previous.validation_report_json["suggestions"][i])
            for i in previous.validation_report_json.get("reviewed_indices", [])
        ],
    )
