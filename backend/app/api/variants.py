"""Verified selections, reviewed wording and append-only resume exports."""

import uuid
from time import monotonic
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_llm_client
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import (
    CandidateProfile,
    Job,
    ProfileClaim,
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
from app.resume import (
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
from app.resume.composition import Review, admissible, optional_excerpt, rewritten
from app.resume.constraints import banned_facts
from app.resume.dossier import safe_json
from app.resume.experience import ancestry, evidence, limits, resolved
from app.resume.export import render, section
from app.resume.schemas import ContactHeaderSchema
from app.resume.tailoring import HistoryEntry, VariantView
from app.resume.validator import prohibited
from app.resume.writing import (
    FollowUp,
    Suggestion,
    automatic,
    qualified_context,
    summary_safe,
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
    for key, row in rows.items():
        # Some ownership qualifiers live on nonprinting anchors or citations.
        chain = ancestry(memory[key], memory)
        if (
            not summary_safe(row)
            or any(
                source.get("ownership") == "shared"
                for claim in chain
                for source in (claim.experience or {}).get("sources", {}).values()
            )
            or any(qualified_context(c.claim_text) for c in chain[1:])
        ):
            row["summary_eligible"] = False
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
    sent_ids=None,
    reviewed=(),
    audit=None,
    plan=None,
    permissions=None,
    provider_revision=None,
    summary_source=None,
    question_focus=None,
    rejected=(),
    started=None,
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
        job_data, job.extracted_json or {}, current, aliases, version, contacts.get(contact)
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
    accepted = []
    summary = None
    initial = sent_ids is not None
    full_draft = prompt_version == "v10"
    diagnostics = {}
    if initial:
        model_ids = selected
        sent = set(sent_ids)
        if not sent <= unchanged:
            raise HTTPException(409, "Evidence changed. Build the resume again.")
        diagnostics = {"sent": len(sent), "ranked": len(model_ids), "proposed": len(suggestions)}
        suggestions = [s for s in suggestions if set(s.source_ids) <= set(model_ids)]
        local = [] if full_draft else list(editor.local_edits(current, model_ids))
        suggestions.extend(local)
        diagnostics["local"] = len(local)
        # Keep vetoed evidence in its original wording. Local polish, optional
        # edits and introductions can restate the draft with other punctuation.
        vetoed = {k for item in rejected if item.kind == "bullet" for k in item.source_ids}
        vetoed_intro = any(item.kind == "summary" for item in rejected)
        suggestions.sort(key=lambda s: not automatic(s, current))
        suggestions = [
            item
            for item in [*reviewed, *suggestions]
            if vetoed.isdisjoint(item.source_ids) and not (vetoed_intro and item.kind == "summary")
        ]
        diagnostics.update(audit or {})
        diagnostics["proposed"] += diagnostics.get("composed", 0)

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
        # Legacy skills-only headlines remain replayable on older exports.
        if (
            initial
            and not full_draft
            and suggestion.kind == "summary"
            and len(keys) == 2
            and automatic(suggestion, current)
        ):
            generation.mark(rows, keys, "filtered")
            continue
        if full_draft:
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
        if initial and not full_draft and len(wording) >= 21:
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
        try:
            if full_draft:
                # Refit after vetoes. Only the reviewed page's sources and
                # exact approved wording may survive into the saved version.
                selected, _, active, omissions = draft_layout.fit(model_ids, rows, wording, header)
                fitted = rows
                omissions.update(
                    {k: row["omission"] for k, row in rows.items() if row.get("omission")}
                )
                options = {"page_options": 1}
            else:
                selected, _, fitted, omissions, active, options = pages.choose(
                    model_ids,
                    {k: r for k, r in rows.items() if k in unchanged},
                    [
                        item
                        for i, item in enumerate(wording)
                        if i in verified or automatic(Suggestion.model_validate(item), current)
                    ],
                    header,
                    {
                        **(job.extracted_json or {}),
                        "description_plain": job_data["description_plain"],
                    },
                    aliases,
                    allowed=allowed,
                )
            before = len(wording)
            accepted = editor.active_indices(wording, active, current, allowed)
            diagnostics["local"] += len(wording) - before
            diagnostics["pages"] = options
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
                if key in model_ids:
                    reason = "Not selected during fitting"
                if section(row) in ("stack", "education"):
                    reason = "Optional local detail"
                current[key]["omission"] = omissions.get(key, reason)
        diagnostics["page_excluded"] = sum(v == "Page limit" for v in omissions.values())
        for key, row in current.items():
            row["sent"] = key in sent
            row["ranked"] = bool(rows.get(key, {}).get("model_ranked"))
            row["promoted"] = bool(rows.get(key, {}).get("promoted"))
            if events := rows.get(key, {}).get("wording_events"):
                row["wording_events"] = events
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
    if initial and full_draft:
        if print_height(output, header, summary) > PRINT_LIMIT:
            raise HTTPException(409, "The verified draft no longer fits. Try the standard build.")
        diagnostics["fallback"] = (
            "source"
            if not accepted and diagnostics["composed"]
            else "partial"
            if diagnostics["locally_filtered"]
            or diagnostics["supported"] < diagnostics["composed"] - diagnostics["before_review_cut"]
            else None
        )
    if initial:
        diagnostics["estimated_points"] = round(print_height(output, header, summary))
        diagnostics["limit_points"] = round(PRINT_LIMIT)
        diagnostics["unapproved"] = await db.scalar(
            select(func.count())
            .select_from(ProfileClaim)
            .where(ProfileClaim.user_id == uid, ProfileClaim.verified_by_user.is_(False))
        )
        diagnostics["restricted"] = sum(c.kind != "heading" for c in memory.values()) - len(current)
        generation.finish(diagnostics, current, selected, display, moved, header, summary, started)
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
                "follow_ups": prompts,
                "question_focus": focused,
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
    mode: Literal["standard", "draft"] = "standard",
):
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
    if mode == "draft":
        master, sent_ids = dossier.master(rows)
        brief = dossier.trim_job(job_data)
        prompt = load_prompt("tailor_resume", "v10")
        messages = prompt.render_messages(
            job=safe_json(brief), master=master, budget=drafting.budget(rows, header)
        )
    else:
        score = assessment(requirements, aliases, rows.values())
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
        sent_ids = [item["id"] for item in outbound]
        prompt = load_prompt("tailor_resume", "v9")
        messages = prompt.render_messages(
            job=safe_json(job_data),
            claims=safe_json(outbound),
            budget=round(PRINT_LIMIT - print_height([], header)),
        )
    if not any(section(rows[k]) == "experience" for k in sent_ids):
        raise HTTPException(
            409,
            "Confirm an experience bullet and its headings in Experience. "
            "Check your source selection and remove contact details from bullets.",
        )

    # Snapshot values, not ORM objects refreshed in place during consent checks.
    permissions = authorization(rows, memory, names, banned)
    frozen = generation.inputs(
        job_data, requirements, rows, aliases, profile_version, contacts.get(default)
    )

    # Compare the saved connection only in memory, never in an export or log.
    provider_revision = user.provider_ciphertext
    model = settings.llm_deep_model

    async def still_allowed():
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
            )
            == frozen
            and all(current[k]["originals"] == rows[k]["originals"] for k in rows)
        )
        await db.commit()
        return valid

    await db.commit()
    try:
        result = await client.complete_structured(
            user_id=uid,
            slot="deep",
            task_type=prompt.task_type,
            messages=messages,
            response_schema=drafting.Draft if mode == "draft" else Selection,
            still_allowed=still_allowed,
            model=model,
            prompt_version=prompt.version,
            prompt_hash=prompt.prompt_hash,
        )
    except BudgetExceededError as exc:
        raise HTTPException(429, str(exc)) from exc
    except LLMError as exc:
        if exc.error_code == "evidence_changed":
            raise HTTPException(409, "Evidence changed. Build the resume again.") from exc
        raise HTTPException(502, f"Tailoring failed ({exc.error_code}).") from exc
    if mode == "draft":
        audit = {
            "inputs": frozen,
            "passes": {"writer": generation.usage(result, prompt)},
            "mode": "draft",
            "master_chars": len(master),
            "job_chars": len(job_data["description_plain"]),
            "brief_chars": len(brief["description_plain"]),
        }
        try:
            ids, page, edits, omissions = drafting.prepare(
                result.parsed,
                rows,
                sent_ids,
                header,
                lambda item: editor.visible(item, memory, names, banned),
                audit,
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        for key, reason in omissions.items():
            rows[key]["omission"] = reason
        try:
            reviewed = await drafting.verify(
                client=client,
                uid=uid,
                model=model,
                still_allowed=still_allowed,
                job_json=safe_json(brief),
                page=page,
                edits=edits,
                rows=rows,
                audit=audit,
            )
        except LLMError as exc:
            raise HTTPException(409, "Evidence changed. Build the resume again.") from exc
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
            follow_ups=[q for q in result.parsed.follow_ups if q.source_id in ids],
        )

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
    audit["inputs"] = frozen
    audit["passes"] = {"writer": generation.usage(result, prompt)}
    draft = []
    excerpts = []
    used = set()
    for item in result.parsed.composition:
        keys = set(item.source_ids)
        occupied = keys if item.kind == "bullet" else {None}
        if not keys <= set(ids):
            continue
        if used & occupied:
            generation.mark(rows, keys, "superseded")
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
            generation.mark(rows, keys, "optional")
        else:
            generation.mark(rows, keys, "filtered")
    audit["locally_filtered"] = audit["composed"] - len(draft) - len(excerpts)
    audit["proposed"] = len(result.parsed.suggestions)
    if "composition" in result.parsed.model_fields_set:
        review_prompt = load_prompt("review_resume", "v3")
        edits = [s.model_dump() for s in draft]
        sent = {item["id"] for item in outbound}

        def safe_preview(item):
            return set(item.source_ids) <= sent and editor.visible(item, memory, names, banned)

        preview_edits = list(edits)
        for local in editor.local_edits(rows, ids):
            target = set(local.source_ids) if local.kind == "bullet" else {None}
            if not target & used and safe_preview(local) and supported(local, rows, []):
                preview_edits.append(local.model_dump())
        try:
            _, page, _, _, visible_edits, _ = pages.choose(
                ids,
                rows,
                preview_edits[:21],
                header,
                {**requirements, "description_plain": job_data["description_plain"]},
                aliases,
                allowed=safe_preview,
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        intro = next((s["text"] for s in visible_edits if s["kind"] == "summary"), None)
        # Preserve the original provider boundary. Education, contact data,
        # unsent local additions and their headings stay on this server.
        preview, _ = render([r for r in page if r["id"] in sent], ContactHeaderSchema(), intro)
        try:
            review_result = await client.complete_structured(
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
                model=model,
                prompt_version=review_prompt.version,
                prompt_hash=review_prompt.prompt_hash,
            )
        except PlanError as exc:
            audit["review"] = "budget" if exc.status_code == 429 else "unavailable"
        except LLMError as exc:
            if exc.error_code == "evidence_changed":
                raise HTTPException(409, "Evidence changed. Build the resume again.") from exc
            audit["review"] = "budget" if isinstance(exc, BudgetExceededError) else "unavailable"
        else:
            audit["passes"]["reviewer"] = generation.usage(review_result, review_prompt)
            review = review_result.parsed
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
        for item in draft:
            reason = (
                "supported"
                if item in reviewed
                else ("review_rejected" if audit["review"] == "complete" else "review_unavailable")
            )
            generation.mark(rows, item.source_ids, reason)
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
        sent_ids=sent_ids,
        reviewed=reviewed,
        rejected=[item for item in draft if item not in reviewed],
        audit=audit,
        plan=plan,
        permissions=permissions,
        provider_revision=provider_revision,
        started=started,
        follow_ups=[q for q in result.parsed.follow_ups if q.source_id in ids],
    )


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
    version = previous.tailoring_plan_json.get("prompt_version")
    if version not in ("v4", "v5", "v6", "v7", "v8", "v9", "v10"):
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
        question_focus=previous.validation_report_json.get("question_focus"),
        summary_source=previous.validation_report_json.get("summary_source"),
        reviewed=[
            Suggestion.model_validate(previous.validation_report_json["suggestions"][i])
            for i in previous.validation_report_json.get("reviewed_indices", [])
        ],
    )
