"""Verified selections, reviewed wording and append-only resume exports."""

import uuid
from time import monotonic
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import builds
from app.api.deps import get_db_session_factory, get_llm_client
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import (
    Job,
    ProfileClaim,
    ResumeVariant,
    User,
)
from app.db.session import get_db
from app.llm.connection import configured
from app.llm.errors import BudgetExceededError, LLMError
from app.llm.openai_compat import OpenAICompatClient
from app.llm.plan import PlanError
from app.prompts.loader import load_prompt
from app.resume import (
    documents,
    dossier,
    draft_layout,
    drafting,
    editor,
    generation,
    grounding,
    pages,
    responsibilities,
    revisions,
)
from app.resume.assembly import (
    PRINT_LIMIT,
    Revision,
    editorial_review,
    gap_flags,
    print_height,
    scrub,
    validate,
)
from app.resume.composition import admissible, rewritten
from app.resume.dossier import safe_json
from app.resume.experience import resolved
from app.resume.export import render, section
from app.resume.library import authorization, library
from app.resume.schemas import ContactHeaderSchema
from app.resume.tailoring import (
    EDITABLE_VERSIONS,
    FULL_DRAFT_VERSIONS,
    WRITER_VERSION,
    HistoryEntry,
    VariantView,
)
from app.resume.validator import prohibited
from app.resume.writing import (
    FollowUp,
    Suggestion,
    supported,
)

router = APIRouter(prefix="/api", tags=["variants"])


async def owned_job(db: AsyncSession, uid: uuid.UUID, job_id: uuid.UUID) -> Job:
    job = await db.scalar(select(Job).where(Job.id == job_id, Job.user_id == uid))
    if job is None:
        raise HTTPException(404, "Job not found.")
    return job


async def append_variant(db: AsyncSession, variant: ResumeVariant, build_id=None) -> ResumeVariant:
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
    if build_id:
        # Cancellation and publication race on the same row. The result and its
        # pointer must commit together or the export is rolled back.
        await db.flush()
        await builds.advance(
            db, variant.user_id, build_id, status="completed", stage="saved", variant_id=variant.id
        )
    await db.commit()
    return variant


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
    safe["duties"] = [
        {"quote": d["quote"], "priority": d["priority"]}
        for d in requirements.get("duties") or []
        if isinstance(d, dict)
        and d.get("priority") in ("required", "preferred")
        and isinstance(d.get("quote"), str)
        and 0 < len(d["quote"]) <= 240
        and not prohibited(d["quote"], banned)
        and scrub(d["quote"], names) == d["quote"]
    ][:16]
    return responsibilities.plan(description, safe, rows, aliases)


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
    sent_ids=None,
    reviewed=(),
    audit=None,
    plan=None,
    permissions=None,
    provider_revision=None,
    summary_source=None,
    question_focus=None,
    started=None,
    preview=False,
    build_id=None,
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
    job = await db.scalar(
        select(Job)
        .where(Job.id == job_id, Job.user_id == uid)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if job is None:
        raise HTTPException(404, "Job not found.")
    job_data = posting(job, names, banned)
    if audit and provider_revision != await db.scalar(
        select(User.provider_ciphertext).where(User.id == uid).with_for_update()
    ):
        raise HTTPException(409, "Provider settings changed. Build the resume again.")
    if audit and audit["inputs"] != generation.inputs(
        job_data,
        job.extracted_json or {},
        current,
        aliases,
        version,
        contacts.get(contact),
        await documents.guidance(db, uid, current),
    ):
        raise HTTPException(409, "Job or evidence changed. Build the resume again.")
    if plan is None:
        plan = plan_for(
            job_data["description_plain"],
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
    assertions = []
    accepted = []
    summary = None
    initial = sent_ids is not None
    full_draft = prompt_version in FULL_DRAFT_VERSIONS
    diagnostics = {}
    if initial:
        sent = set(sent_ids)
        if not sent <= unchanged:
            raise HTTPException(409, "Evidence changed. Build the resume again.")
        diagnostics = {"sent": len(sent), "proposed": audit["composed"], "local": 0, **audit}
        suggestions = reviewed

    def allowed(item):
        return set(item.source_ids) <= unchanged and editor.visible(item, memory, names, banned)

    targets = set()
    verified = []
    for index, suggestion in enumerate(suggestions):
        keys = set(suggestion.source_ids)
        occupied = keys if suggestion.kind == "bullet" else {None}
        if targets & occupied or not keys <= unchanged:
            continue
        checked = suggestion in reviewed
        if prompt_version == "v13":
            valid = checked and grounding.current(suggestion, current)
        elif full_draft:
            valid = checked and grounding.safe(suggestion, current)
        elif (
            not initial
            and suggestion.kind == "bullet"
            and all(section(current[k]) == "skill" for k in keys)
        ):
            valid = pages.valid_skill_edit(suggestion, current)
        else:
            valid = (admissible if checked else supported)(suggestion, current, [])
        if not valid or not allowed(suggestion):
            if initial:
                generation.mark(rows, keys, "filtered")
            continue
        targets.update(occupied)
        if checked:
            verified.append(len(wording))
        if not initial and index in approved and keys <= set(selected):
            accepted.append(len(wording))
        wording.append(suggestion.model_dump(include={"kind", "text", "source_ids"}))
        if prompt_version == "v13":
            assertions.append([span.model_dump() for span in suggestion.assertions])
    if len(accepted) != len(approved):
        raise HTTPException(
            409, "Wording or supporting evidence changed. Review the selection again."
        )

    if initial:
        # Deep already chose the exact lines. Never re-rank them under lock.
        if len(verified) != len(reviewed):
            raise HTTPException(409, "Verified wording changed. Build again.")
        accepted = verified.copy()
        diagnostics["pages"] = {"page_options": 1}
        context = dossier.context_ids(rows)
        diagnostics["page_excluded"] = len(audit["removed_sources"])
        for key, row in current.items():
            source = rows[key]
            row["sent"] = key in sent
            row["context_only"] = key in context
            row["ranked"] = bool(source.get("model_ranked"))
            row["promoted"] = False
            if events := source.get("wording_events"):
                row["wording_events"] = events
            if key in selected:
                if section(row) == "education":
                    row["reason"] = "Added locally · latest education"
            elif key in context:
                row["omission"] = "Background for Deep only"
            elif key not in sent:
                row["omission"] = "Optional local detail"
            else:
                row["omission"] = source.get("omission") or "Not selected by the writer"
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
    if prompt_version == "v9":
        intro = next((item for item in wording if item["kind"] == "summary"), None)
        summary_source = pages.intro_source(current, intro)
    if summary_source not in unchanged:
        summary_source = None
    moved = pages.move_into_summary(display, summary, summary_source)
    if summary_source and summary and not moved:
        # Removing the final sibling or combining the source restores the work
        # to its dated heading. Don't silently repeat it in the introduction.
        summary = None
        accepted = [i for i in accepted if wording[i]["kind"] != "summary"]
    output = list(display.values())
    if initial:
        height = print_height(output, header, summary)
        if height > PRINT_LIMIT:
            raise HTTPException(409, "The verified draft no longer fits. Retry the build.")
        diagnostics["fallback"] = (
            "source"
            if not diagnostics["supported"] and diagnostics["composed"]
            else "partial"
            if diagnostics["locally_filtered"]
            or diagnostics["supported"] < diagnostics["composed"] - diagnostics["before_review_cut"]
            else None
        )
        diagnostics["estimated_points"] = round(height)
        diagnostics["limit_points"] = round(PRINT_LIMIT)
        diagnostics["unapproved"] = await db.scalar(
            select(func.count())
            .select_from(ProfileClaim)
            .where(ProfileClaim.user_id == uid, ProfileClaim.verified_by_user.is_(False))
        )
        diagnostics["restricted"] = sum(c.kind != "heading" for c in memory.values()) - len(current)
        generation.finish(diagnostics, current, selected, display, moved, header, summary, started)
    coverage = responsibilities.report(plan, current, output, summary)
    overflow = print_height(output, header, summary) > PRINT_LIMIT
    if preview:
        return {"responsibilities": coverage, "check_print_fit": overflow}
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
    if initial:
        question_focus = {
            topic: focus
            for _, topic in questions
            if (focus := generation.follow_up_focus(topic, diagnostics.get("review_gaps", [])))
        }
    focused = question_focus or {}
    prompts = sorted(questions.values(), key=lambda q: q["topic"] not in focused)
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
                "summary_source": summary_source,
                "contact_revision": revisions.fingerprint(contacts.get(contact)),
                "responsibilities": coverage,
                "choices": list(current.values()),
                "suggestions": wording,
                "assertions": assertions,
                "reviewed_indices": verified,
                "rejected_suggestions": (
                    diagnostics["proposed"] + diagnostics["local"] if initial else len(suggestions)
                )
                - len(wording),
                "generation": diagnostics or None,
                "editorial": editorial_review(current, output, memory),
                "automatic_suggestions": accepted if initial else [],
                "approved_suggestions": [] if initial else accepted,
                "follow_ups": prompts,
                "question_focus": focused,
                "check_print_fit": overflow,
                "contact_source_doc_id": contact,
                "skipped": skipped,
            },
            gap_flags_json=gaps,
            rendered_html=html,
            rendered_markdown=markdown,
        ),
        build_id,
    )


def build_error(exc, step):
    if isinstance(exc, PlanError):
        return HTTPException(exc.status_code, f"Deep could not {step}. {exc.detail}")
    if isinstance(exc, BudgetExceededError):
        return HTTPException(
            429, f"Deep needs another request to {step}. Check your usage limit. {exc}"
        )
    if exc.error_code == "context_too_large":
        return HTTPException(422, f"Deep could not {step}. Select fewer resume sources and retry.")
    if exc.error_code == "evidence_changed":
        return HTTPException(409, "Evidence changed. Build the resume again.")
    return HTTPException(
        502, f"Deep could not {step} ({exc.error_code}). Retry or check your connection."
    )


@router.post("/jobs/{job_id}/tailor", status_code=201, response_model=VariantView | builds.Progress)
async def tailor(
    request: Request,
    response: Response,
    background: BackgroundTasks,
    job_id: uuid.UUID,
    factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(configured),
    client: OpenAICompatClient = Depends(get_llm_client),
    mode: list[Literal["draft"]] | None = Query(None, deprecated=True),
):
    if mode is not None and len(mode) != 1:
        raise HTTPException(422, "Specify the build mode at most once.")
    started = monotonic()
    uid = user.id
    job = await owned_job(db, uid, job_id)
    memory = {}
    rows, contacts, default, names, banned, profile_version, _, aliases = await library(
        db, uid, memory=memory
    )
    if default and default not in contacts:
        raise HTTPException(
            409, "Review your default contact details in Job Preferences before building."
        )
    job_data = posting(job, names, banned)
    requirements = job.extracted_json or {}
    plan = plan_for(job_data["description_plain"], requirements, rows, aliases, names, banned)
    header = ContactHeaderSchema.model_validate(contacts.get(default, {}))
    master, sent_ids = dossier.master(rows)
    guidance = await documents.guidance(db, uid, rows)
    master += guidance
    job_json = safe_json(job_data)
    if not any(section(rows[k]) == "experience" for k in sent_ids):
        raise HTTPException(
            409,
            "Confirm an experience bullet and its headings in Experience. "
            "Check your source selection and remove contact details from bullets.",
        )

    # Snapshot values, not ORM objects refreshed in place during consent checks.
    permissions = authorization(rows, memory, names, banned)
    frozen = generation.inputs(
        job_data, requirements, rows, aliases, profile_version, contacts.get(default), guidance
    )

    # Compare the saved connection only in memory, never in an export or log.
    provider_revision = user.provider_ciphertext
    model = settings.llm_deep_model

    async def generate(db, build_id):
        async def stopped():
            if build_id is None:
                return await request.is_disconnected()
            return not await db.scalar(select(builds.Build.id).where(*builds.active(uid, build_id)))

        async def stage(name):
            if build_id:
                await builds.advance(db, uid, build_id, stage=name)
                await db.commit()

        async def still_allowed():
            if await stopped():
                return False
            fresh = {}
            (
                current,
                headers,
                preferred,
                current_names,
                current_banned,
                version,
                _,
                skills_now,
            ) = await library(db, uid, memory=fresh)
            latest = await db.scalar(
                select(Job)
                .where(Job.id == job_id, Job.user_id == uid)
                .execution_options(populate_existing=True)
            )
            valid = (
                latest is not None
                and preferred == default
                and model == settings.llm_deep_model
                and provider_revision
                == await db.scalar(select(User.provider_ciphertext).where(User.id == uid))
                and authorization(current, fresh, current_names, current_banned) == permissions
                and generation.inputs(
                    posting(latest, current_names, current_banned),
                    latest.extracted_json or {},
                    current,
                    skills_now,
                    version,
                    headers.get(preferred),
                    await documents.guidance(db, uid, current),
                )
                == frozen
                and all(current[k]["originals"] == rows[k]["originals"] for k in rows)
            )
            await db.commit()
            return valid

        client.attempt_ids = []
        if not await still_allowed():
            raise HTTPException(409, "Job or evidence changed. Build the resume again.")
        prompt = load_prompt("tailor_resume", WRITER_VERSION)
        messages = prompt.render_messages(
            job=job_json, master=master, budget=drafting.budget(rows, header)
        )
        try:
            result = await client.complete_structured(
                user_id=uid,
                slot="deep",
                task_type=prompt.task_type,
                messages=messages,
                response_schema=drafting.Draft,
                still_allowed=still_allowed,
                model=model,
                prompt_version=prompt.version,
                prompt_hash=prompt.prompt_hash,
            )
        except (LLMError, PlanError) as exc:
            raise build_error(exc, "write the resume") from exc
        audit = {
            "inputs": frozen,
            "passes": {"writer": generation.usage(result, prompt)},
            "mode": "draft",
            "master_chars": len(master),
            # Job builds read the local snapshot and never start a master refresh.
            "master_reused": True,
            "unclassified": 0,
            "job_chars": len(job_data["description_plain"]),
            # Older clients compare these counts to show how much text was sent.
            "brief_chars": len(job_data["description_plain"]),
        }
        try:
            ids, page, edits = drafting.prepare(
                result.parsed,
                rows,
                sent_ids,
                header,
                lambda item: editor.visible(item, memory, names, banned),
                audit,
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        try:
            await stage("reviewer")
            reviewed = await drafting.verify(
                client=client,
                uid=uid,
                model=model,
                still_allowed=still_allowed,
                job_json=job_json,
                page=page,
                edits=edits,
                rows=rows,
                audit=audit,
            )
            await stage("fit")
            ids, reviewed = await draft_layout.choose(
                ids,
                rows,
                reviewed,
                header,
                client=client,
                uid=uid,
                model=model,
                still_allowed=still_allowed,
                job_json=job_json,
                audit=audit,
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (LLMError, PlanError) as exc:
            raise build_error(exc, "choose page cuts") from exc
        if await stopped():
            raise HTTPException(409, "Build cancelled.")
        audit["totals"] = await generation.totals(db, uid, client.attempt_ids)
        return await save_export(
            db,
            uid,
            job_id,
            rows,
            ids,
            default,
            prompt.prompt_hash,
            prompt_version=prompt.version,
            sent_ids=sent_ids,
            reviewed=reviewed,
            audit=audit,
            plan=plan,
            permissions=permissions,
            provider_revision=provider_revision,
            started=started,
            build_id=build_id,
            follow_ups=[q for q in result.parsed.follow_ups if q.source_id in ids],
        )

    if request.headers.get("prefer") == "respond-async":
        response.status_code = 202
        return await builds.start(db, uid, job_id, factory, background, generate)
    return await generate(db, None)


@router.get("/jobs/{job_id}/variants", response_model=list[HistoryEntry])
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
            ResumeVariant.tailoring_plan_json["prompt_version"].as_string().label("prompt_version"),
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
    # Refresh eligibility for legacy controls without changing the stored snapshot.
    for choice in view.validation_report_json.get("choices", []):
        if rows.get(choice["id"], {}).get("summary_eligible") is False:
            choice["summary_eligible"] = False
    return view


@router.post("/variants/{variant_id}/render", status_code=201, response_model=VariantView)
async def export_variant(
    body: Revision,
    previous: ResumeVariant = Depends(owned_variant),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await revise(db, user, previous, body, preview=False)


@router.post("/variants/{variant_id}/preview")
async def preview_variant(
    body: Revision,
    previous: ResumeVariant = Depends(owned_variant),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await revise(db, user, previous, body, preview=True)


async def revise(db, user, previous, body, *, preview):
    version = previous.tailoring_plan_json.get("prompt_version")
    if version not in EDITABLE_VERSIONS:
        raise HTTPException(409, "Build a new resume to edit this selection.")
    report = previous.validation_report_json
    rows = {r["id"]: r for r in report["choices"]}
    try:
        suggestions = [
            drafting.Line.model_validate(dict(item, assertions=report["assertions"][i]))
            if version == "v13"
            else Suggestion.model_validate(item)
            for i, item in enumerate(report.get("suggestions", []))
        ]
        reviewed = [suggestions[i] for i in report.get("reviewed_indices", [])]
    except (ValueError, IndexError, KeyError, TypeError) as exc:
        raise HTTPException(409, "Incomplete wording evidence. Build again.") from exc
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
        preview=preview,
        suggestions=suggestions,
        follow_ups=[
            FollowUp.model_validate(q)
            for q in previous.validation_report_json.get("follow_ups", [])
        ],
        approved=body.approved_suggestions,
        question_focus=previous.validation_report_json.get("question_focus"),
        summary_source=previous.validation_report_json.get("summary_source"),
        reviewed=reviewed,
    )
