"""Profile claims review, edit, verify, and CRUD endpoints scoped to current user."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.db.models import ProfileClaim, SourceDocument, User, new_claim_id
from app.db.session import get_db
from app.resume import CLAIM_CONTEXT_LIMIT
from app.resume.assembly import project_dates_fit
from app.resume.experience import (
    Answer,
    Permissions,
    corrected_exclusions,
    evidence,
    has_support,
    resolved,
)
from app.resume.grouping import claim_reviews, clean, key, valid_parent
from app.resume.library import library
from app.resume.master import commit_experience
from app.resume.pii import scrub_resume_pii
from app.resume.schemas import (
    ClaimBulkVerifyRequest,
    ClaimBulkVerifyResponse,
    ClaimCategory,
    ClaimCreateRequest,
    ClaimResponse,
    ClaimSelection,
    ClaimUpdateRequest,
    ClaimVerifyRequest,
    ExperienceEntry,
    ExperienceHeader,
    ExperienceResult,
    SourceDocumentSummary,
)
from app.resume.support import correction_link, identity, relationship, supporting_citations

router = APIRouter(prefix="/api/claims", tags=["claims"])


def invalidate_approvals(claim):
    if claim.experience:
        claim.experience = {
            key: value
            for key, value in claim.experience.items()
            if key
            not in {
                "independent",
                "correction_approval",
                "correction_links",
                "attestation",
                "early_start",
            }
        }


def set_verified(claim, verified):
    if verified and (claim.experience or {}).get("superseded"):
        raise HTTPException(409, "This answer was superseded. Review its replacement instead.")
    if verified and not has_support(claim):
        raise HTTPException(409, "Supporting evidence was withdrawn. Confirm a new source first.")
    if verified and (claim.experience or {}).get("rejected"):
        claim.experience = {k: v for k, v in claim.experience.items() if k != "rejected"}
    claim.verified_by_user = verified


async def _get_owned_claim(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    claim_id: str,
    lock: bool = False,
) -> ProfileClaim:
    stmt = select(ProfileClaim).where(
        ProfileClaim.id == claim_id,
        ProfileClaim.user_id == user_id,
    )
    claim = await db.scalar(stmt.with_for_update() if lock else stmt)
    if claim is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Claim not found.",
        )
    return claim


async def _validate_links(db: AsyncSession, claim: ProfileClaim):
    parent = None
    if claim.kind == "heading" and claim.category not in {"role", "project"}:
        raise HTTPException(422, "Only roles and projects can be headings.")
    if claim.parent_id:
        parent = await _get_owned_claim(
            db, user_id=claim.user_id, claim_id=claim.parent_id, lock=True
        )
        if not valid_parent(claim, parent):
            raise HTTPException(422, "Parent and claim must share the same experience context.")
    if claim.id:
        children = await db.scalars(
            select(ProfileClaim).where(
                ProfileClaim.user_id == claim.user_id, ProfileClaim.parent_id == claim.id
            )
        )
        if not all(valid_parent(child, claim) for child in children):
            raise HTTPException(
                409, "Move the linked claims before changing this heading's context."
            )

    return parent


def link_manual_claim(claim, parent):
    if not parent or claim.source_doc_id or claim.provenance not in ("owner", "owner_correction"):
        return
    if not parent.source_doc_id and not (parent.experience or {}).get("approved_role"):
        return
    # An explicit parent selection may bridge two sources. Neither source's
    # current permissions, selection or verification is implied by that choice.
    data = claim.experience or {}
    if claim.kind == "heading":
        if not project_dates_fit(claim, parent):
            raise HTTPException(422, "Check project dates against the role period.")
        claim.experience = {**data, "approved_role": relationship(claim, parent)}
    else:
        claim.experience = {**data, "anchor": parent.id}


@router.get("", response_model=list[ClaimResponse])
async def list_claims(
    verified: bool | None = Query(default=None),
    category: ClaimCategory | None = Query(default=None),
    source_doc_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ClaimResponse]:
    """List current user's claims with optional filters."""
    stmt = select(ProfileClaim).where(ProfileClaim.user_id == user.id)
    if verified is not None:
        stmt = stmt.where(ProfileClaim.verified_by_user.is_(verified))
    if category is not None:
        stmt = stmt.where(ProfileClaim.category == category)
    if source_doc_id is not None:
        stmt = stmt.where(ProfileClaim.source_doc_id == source_doc_id)

    stmt = stmt.order_by(ProfileClaim.employer_or_context.asc(), ProfileClaim.created_at.asc())
    claims = (await db.execute(stmt)).scalars().all()
    return await claim_reviews(db, user.id, claims)


@router.post("", response_model=ClaimResponse, status_code=status.HTTP_201_CREATED)
async def create_claim(
    body: ClaimCreateRequest,
    for_resume: bool = False,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClaimResponse:
    """Manually add a claim to the current user's source-of-truth ledger."""
    if body.source_doc_id is not None:
        doc_stmt = select(SourceDocument.id).where(
            SourceDocument.id == body.source_doc_id,
            SourceDocument.user_id == user.id,
        )
        if (await db.execute(doc_stmt)).scalar_one_or_none() is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Referenced source document not found.",
            )

    claim = ProfileClaim(
        id=new_claim_id(),
        user_id=user.id,
        **body.model_dump(exclude_none=True),
        original_text=body.claim_text,
    )
    claim.provenance = body.provenance or "owner"
    parent = await _validate_links(db, claim)
    link_manual_claim(claim, parent)
    db.add(claim)
    if for_resume:
        await db.flush()
        rows, *_ = await library(db, user.id)
        if claim.id not in rows:
            raise HTTPException(
                422,
                "Detail not saved. Check source selection, verified headings, "
                "private details and excluded facts.",
            )
    await commit_experience(db, user.id)
    await db.refresh(claim)
    return (await claim_reviews(db, user.id, [claim]))[0]


@router.post("/experience", response_model=ExperienceResult, status_code=201)
async def add_experience(
    body: ExperienceEntry,
    structured: bool = False,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save one source and its user-written drafts together, entirely locally."""
    raw = "\n".join(filter(None, [body.context, body.date_range, body.details]))
    scrubbed = scrub_resume_pii(raw)
    label = scrub_resume_pii(body.context).redacted_text.strip()
    title = scrub_resume_pii(body.title).redacted_text.strip()
    context = label
    if structured:
        context = (
            scrub_resume_pii(body.employer).redacted_text.strip() if body.employer else "Projects"
        )
    dates = scrub_resume_pii(body.date_range).redacted_text.strip() if body.date_range else None
    facts = list(
        dict.fromkeys(
            clean(line)
            for line in scrub_resume_pii(body.details).redacted_text.splitlines()
            if clean(line)
        )
    )
    if not facts or len(facts) > 200 or any(len(line) > 4000 for line in facts):
        raise HTTPException(422, "Enter 1–200 facts, each up to 4,000 characters.")
    if not context or len(context) > CLAIM_CONTEXT_LIMIT or len(dates or "") > 100:
        raise HTTPException(422, "Please shorten the title, employer or dates.")
    previous = select(ProfileClaim.claim_text).where(
        ProfileClaim.user_id == user.id,
        ProfileClaim.employer_or_context == context,
        ProfileClaim.date_range == dates,
    )
    category = "role" if body.kind == "job" else "project"
    if structured:
        headings = select(ProfileClaim.id).where(
            ProfileClaim.user_id == user.id,
            ProfileClaim.kind == "heading",
            ProfileClaim.category == category,
            ProfileClaim.claim_text == title,
            ProfileClaim.employer_or_context == context,
            ProfileClaim.date_range == dates,
        )
        previous = previous.where(ProfileClaim.parent_id.in_(headings))
    known = {key(line) for line in await db.scalars(previous)}
    new = []
    for line in facts:
        if key(line) not in known:
            known.add(key(line))
            new.append(line)
    if not new:
        raise HTTPException(409, "These facts are already saved for this entry.")
    doc = SourceDocument(
        user_id=user.id,
        filename=f"{body.kind.title()} — {label}"[:255],
        mime_type="text/plain",
        sha256=scrubbed.raw_sha256,
        raw_text=raw,
        redacted_text=scrubbed.redacted_text,
        redacted_sha256=scrubbed.redacted_sha256,
        contact_header_json=scrubbed.contact_header.to_dict(),
    )
    db.add(doc)
    await db.flush()
    heading = None
    if structured:
        heading = ProfileClaim(
            id=new_claim_id(),
            user_id=user.id,
            source_doc_id=doc.id,
            category=category,
            employer_or_context=context,
            date_range=dates,
            claim_text=title,
            original_text=title,
            provenance="owner",
            kind="heading",
            verified_by_user=False,
        )
        db.add(heading)
        await db.flush()
    claims = [
        ProfileClaim(
            user_id=user.id,
            parent_id=heading.id if heading else None,
            source_doc_id=doc.id,
            category=category,
            employer_or_context=context,
            date_range=dates,
            claim_text=line,
            original_text=line,
            provenance="owner",
            kind="stack" if line.lower().startswith("stack:") else "bullet",
            verified_by_user=False,
        )
        for line in new
    ]
    db.add_all(claims)
    await db.flush()
    if heading:
        claims.insert(0, heading)
    result = ExperienceResult(
        document=SourceDocumentSummary(
            source_doc_id=doc.id,
            filename=doc.filename,
            mime_type=doc.mime_type,
            redacted_sha256=doc.redacted_sha256,
            confirmed_at=None,
            uploaded_at=doc.uploaded_at,
        ),
        claims=await claim_reviews(db, user.id, claims),
    )
    await commit_experience(db, user.id)
    return result


async def selected_claims(db: AsyncSession, user_id: uuid.UUID, body: ClaimSelection):
    stmt = (
        select(ProfileClaim)
        .where(ProfileClaim.user_id == user_id, ProfileClaim.id.in_(body.claim_ids))
        .order_by(ProfileClaim.id)
        .with_for_update()
    )
    claims = list(await db.scalars(stmt))
    if len(claims) != len(set(body.claim_ids)) or (
        body.updated_at is not None
        and any(
            body.updated_at.get(c.id) != c.updated_at.replace(tzinfo=c.updated_at.tzinfo or UTC)
            and body.updated_at.get(c.id) != c.updated_at
            for c in claims
        )
    ):
        raise HTTPException(409, "Claims changed. Refresh and review the group again.")
    return claims


async def delete_together(db, owner, claims):
    ids = {c.id for c in claims}
    surviving = await db.scalars(
        select(ProfileClaim).where(ProfileClaim.user_id == owner, ProfileClaim.id.not_in(ids))
    )
    if any(c.parent_id in ids or (c.experience or {}).get("anchor") in ids for c in surviving):
        raise HTTPException(409, "Delete linked details first or include them in the group.")
    for claim in claims:
        await db.delete(claim)
    await commit_experience(db, owner)


@router.patch("/experience/header", response_model=list[ClaimResponse])
async def edit_experience_header(
    body: ExperienceHeader,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update shared context atomically, preserving nested projects' own dates."""
    claims = await selected_claims(db, user.id, body)
    by_id = {c.id: c for c in claims}
    heading = by_id.get(body.heading_id)
    if body.heading_id is not None:
        if not heading or heading.kind != "heading" or not body.title:
            raise HTTPException(422, "Select a heading and supply its title.")
        parents = {c.id for c in claims if c.parent_id == heading.id and c.kind == "heading"}
        parents.add(heading.id)
        if any(c != heading and c.parent_id not in parents for c in claims):
            raise HTTPException(422, "Select only this heading and its details.")
    elif any(
        c.kind == "heading"
        or c.parent_id
        or (c.category, c.employer_or_context, c.date_range)
        != (claims[0].category, claims[0].employer_or_context, claims[0].date_range)
        for c in claims
    ):
        raise HTTPException(422, "Select details from one experience.")
    old = (heading or claims[0]).employer_or_context
    now = datetime.now(UTC)
    changed = []
    for c in claims:
        context = body.employer_or_context + c.employer_or_context[len(old) :]
        if len(context) > CLAIM_CONTEXT_LIMIT:
            raise HTTPException(422, "Shorten the employer or project name.")
        dates = (body.date_range or None) if c.employer_or_context == old else c.date_range
        title = body.title if c == heading else c.claim_text
        if (context, dates, title) == (c.employer_or_context, c.date_range, c.claim_text):
            continue
        c.original_text = c.original_text or c.claim_text
        c.employer_or_context, c.date_range, c.claim_text = context, dates, title
        c.verified_by_user = False
        invalidate_approvals(c)
        c.updated_at, c.provenance, c.as_of = now, "owner_correction", now.date()
        changed.append(c)
    await db.flush()
    for c in changed:
        if c.kind == "heading":
            await _validate_links(db, c)
    reviews = await claim_reviews(db, user.id, changed)
    await commit_experience(db, user.id)
    return reviews


@router.post("/delete-bulk", status_code=204)
async def delete_claims(
    body: ClaimSelection, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Response:
    await delete_together(db, user.id, await selected_claims(db, user.id, body))
    return Response(status_code=204)


@router.post("/verify-bulk", response_model=ClaimBulkVerifyResponse)
async def bulk_verify_claims(
    body: ClaimBulkVerifyRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClaimBulkVerifyResponse:
    """Verify or unverify multiple claims owned by the current user."""
    claims = await selected_claims(db, user.id, body)
    now = datetime.now(UTC)
    for claim in claims:
        set_verified(claim, body.verified)
        claim.updated_at = now

    await db.flush()
    reviews = await claim_reviews(db, user.id, claims)
    await commit_experience(db, user.id)
    return ClaimBulkVerifyResponse(updated_count=len(claims), claims=reviews)


async def locked_scope(db, user, claim_id, expected):
    scope = await db.scalar(
        select(ProfileClaim)
        .where(ProfileClaim.user_id == user.id, ProfileClaim.id == claim_id)
        .with_for_update()
    )
    if not scope:
        raise HTTPException(404, "Claim not found.")
    if expected and scope.updated_at.replace(
        tzinfo=scope.updated_at.tzinfo or UTC
    ) != expected.replace(tzinfo=expected.tzinfo or UTC):
        raise HTTPException(409, "Experience changed. Refresh and review it again.")
    scope.updated_at = datetime.now(UTC)
    return scope


@router.put("/{claim_id}/permissions", response_model=ClaimResponse)
async def permissions(
    claim_id: str,
    body: Permissions,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    claim = await locked_scope(db, user, claim_id, body.updated_at)
    if any(not rule.strip() or len(rule) > 120 for rule in body.excluded):
        raise HTTPException(422, "Enter one phrase per line, up to 120 characters.")
    claim.experience = {**(claim.experience or {}), "use": body.use, "excluded": body.excluded}
    claim.experience.pop("correction_approval", None)
    if body.confirm_correction:
        rules = corrected_exclusions(claim)
        if not body.updated_at or not claim.verified_by_user or not rules:
            raise HTTPException(422, "Verify the corrected wording and review its exclusion first.")
        claim.experience["correction_approval"] = {
            "text": claim.claim_text,
            "rules": rules,
            "at": claim.updated_at.isoformat(),
        }
    await commit_experience(db, user.id)
    return (await claim_reviews(db, user.id, [claim]))[0]


@router.put("/{claim_id}/answers", response_model=list[ClaimResponse])
async def answer_question(
    claim_id: str,
    body: Answer,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    scope = await locked_scope(db, user, claim_id, body.updated_at)
    if (
        scope.category not in ("role", "project", "metric")
        or scope.kind == "stack"
        or (scope.kind != "heading" and (scope.parent_id or (scope.experience or {}).get("anchor")))
    ):
        raise HTTPException(422, "Choose a role or project.")
    memory = scope.experience or {}
    answers = dict(memory.get("answers", {}))
    new = []
    retired = []
    if body.supersede and body.state != "reset":
        raise HTTPException(422, "Choose whether to replace prior facts when reopening.")
    if body.state == "reset":
        prior = answers.pop(body.topic, None)
        if prior:
            record = {
                **prior,
                "topic": body.topic,
                "supersede": body.supersede,
                "at": scope.updated_at.isoformat(),
            }
            memory = {**memory, "answer_history": [*memory.get("answer_history", []), record]}
            if body.supersede:
                retired = list(
                    await db.scalars(
                        select(ProfileClaim)
                        .where(
                            ProfileClaim.user_id == user.id,
                            ProfileClaim.id.in_(prior.get("ids", [])),
                        )
                        .order_by(ProfileClaim.id)
                        .with_for_update()
                    )
                )
                for fact in retired:
                    if (fact.experience or {}).get("anchor") != scope.id:
                        raise HTTPException(409, "Answer scope changed. Review it again.")
                    fact.verified_by_user = False
                    fact.updated_at = scope.updated_at
                    fact.experience = {**fact.experience, "superseded": True}
    else:
        current = set(
            await db.scalars(
                select(ProfileClaim.id).where(
                    ProfileClaim.user_id == user.id, ProfileClaim.verified_by_user.is_(True)
                )
            )
        )
        if not scope.verified_by_user or (scope.parent_id and scope.parent_id not in current):
            raise HTTPException(409, "Confirm this experience first.")
        if resolved(scope, body.topic, current):
            raise HTTPException(409, "Already reviewed. Reopen this question first.")
        if bool(body.facts) != (body.state == "answered"):
            raise HTTPException(422, "Only confirmed answers can add facts.")
        entry = {"state": body.state}
        if body.state == "denied":
            if not body.phrase:
                raise HTTPException(422, "Name the specific phrase to exclude.")
            entry["phrase"] = body.phrase
        elif body.topic == "on_call" and body.state == "answered" and body.phrase == "on-call":
            entry["phrase"] = "on-call"
        for text in dict.fromkeys(map(clean, body.facts)):
            if not text or len(text) > 4000:
                raise HTTPException(422, "Check each fact (1–4000 characters).")
            fact = ProfileClaim(
                user_id=user.id,
                parent_id=scope.id if scope.kind == "heading" else scope.parent_id,
                category=scope.category,
                employer_or_context=scope.employer_or_context,
                date_range=scope.date_range,
                kind="bullet",
                provenance="owner",
                original_text=text,
                claim_text=text,
                verified_by_user=True,
                experience={"anchor": scope.id, "use": body.use},
            )
            db.add(fact)
            new.append(fact)
        if new:
            await db.flush()
            entry["ids"] = [c.id for c in new]
        answers[body.topic] = entry
    scope.experience = {**memory, "answers": answers}
    await db.flush()
    if new and body.use != "private":
        allowed = {c.id for c in await evidence(db, user.id, body.use)}
        if body.use == "resume":
            rows, *_ = await library(db, user.id)
            allowed = rows.keys()
        if not all(c.id in allowed for c in new):
            raise HTTPException(
                422,
                "Not saved. Check permissions, excluded phrases, source selection "
                "and personal details.",
            )
    await commit_experience(db, user.id)
    return await claim_reviews(db, user.id, [scope, *new, *retired])


@router.get("/{claim_id}", response_model=ClaimResponse)
async def get_claim(
    claim_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClaimResponse:
    """Fetch a single claim owned by the current user."""
    claim = await _get_owned_claim(db, user_id=user.id, claim_id=claim_id)
    return (await claim_reviews(db, user.id, [claim]))[0]


@router.patch("/{claim_id}", response_model=ClaimResponse)
async def update_claim(
    claim_id: str,
    body: ClaimUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClaimResponse:
    """Edit a claim owned by the current user."""
    claim = await _get_owned_claim(db, user_id=user.id, claim_id=claim_id, lock=True)
    fields = body.model_fields_set
    if (
        "parent_id" in fields
        and body.parent_id != claim.parent_id
        and (claim.experience or {}).get("anchor")
    ):
        raise HTTPException(409, "Interview facts cannot be moved outside their original scope.")
    prior_sources = (
        supporting_citations(claim) if (claim.experience or {}).get("support_only") else []
    )
    before = (
        claim.claim_text,
        claim.employer_or_context,
        claim.date_range,
        claim.category,
        claim.parent_id,
        claim.kind,
    )
    for name in fields & {"parent_id", "kind", "as_of", "provenance"}:
        setattr(claim, name, getattr(body, name))

    if "category" in fields and body.category is not None:
        claim.category = body.category
    if "employer_or_context" in fields and body.employer_or_context is not None:
        cleaned = body.employer_or_context.strip()
        if not cleaned:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="employer_or_context cannot be blank.",
            )
        claim.employer_or_context = cleaned
    if "date_range" in fields:
        claim.date_range = body.date_range.strip() if body.date_range else None
    if "claim_text" in fields and body.claim_text is not None:
        cleaned = body.claim_text.strip()
        if not cleaned:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="claim_text cannot be blank.",
            )
        claim.claim_text = cleaned
    if before != (
        claim.claim_text,
        claim.employer_or_context,
        claim.date_range,
        claim.category,
        claim.parent_id,
        claim.kind,
    ):
        claim.original_text = claim.original_text or before[0]
        claim.provenance = "owner_correction"
        invalidate_approvals(claim)
        if prior_sources and body.verified_by_user and fields <= {"claim_text", "verified_by_user"}:
            # An explicitly verified wording correction still depends on its
            # reviewed citations and must be withdrawn when they disappear.
            claim.experience = {
                **claim.experience,
                "correction_links": [correction_link(claim, src) for src in prior_sources],
            }
        claim.as_of = body.as_of or datetime.now(UTC).date()
        claim.verified_by_user = False
    with db.no_autoflush:
        parent = await _validate_links(db, claim)
    if "parent_id" in fields and claim.parent_id != before[4]:
        link_manual_claim(claim, parent)
    if "verified_by_user" in fields and body.verified_by_user is not None:
        set_verified(claim, body.verified_by_user)

    claim.updated_at = datetime.now(UTC)
    await commit_experience(db, user.id)
    await db.refresh(claim)
    return (await claim_reviews(db, user.id, [claim]))[0]


@router.post("/{claim_id}/verify", response_model=ClaimResponse)
async def verify_claim(
    claim_id: str,
    body: ClaimVerifyRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClaimResponse:
    """Mark a single owned claim verified or unverified."""
    claim = await locked_scope(db, user, claim_id, body.updated_at)
    if body.attest:
        if not body.verified or not body.updated_at or claim.provenance != "document":
            raise HTTPException(
                422, "Review the uploaded fact and confirm its exact wording first."
            )
        doc = await db.scalar(
            select(SourceDocument)
            .where(
                SourceDocument.user_id == user.id,
                SourceDocument.id == claim.source_doc_id,
            )
            .with_for_update()
        )
        if not doc or not doc.confirmed_at:
            raise HTTPException(409, "Review and confirm the linked document first.")
        claim.experience = {
            **(claim.experience or {}),
            "attestation": [identity(claim), doc.redacted_sha256],
        }
    set_verified(claim, body.verified)
    await commit_experience(db, user.id)
    await db.refresh(claim)
    return (await claim_reviews(db, user.id, [claim]))[0]


@router.delete("/{claim_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_claim(
    claim_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Delete a claim owned by the current user."""
    claim = await _get_owned_claim(db, user_id=user.id, claim_id=claim_id, lock=True)
    await delete_together(db, user.id, [claim])
    return Response(status_code=status.HTTP_204_NO_CONTENT)
