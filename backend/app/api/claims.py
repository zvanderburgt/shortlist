"""Profile claims review, edit, verify, and CRUD endpoints scoped to current user."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.db.models import ProfileClaim, SourceDocument, User
from app.db.session import get_db
from app.resume.grouping import claim_reviews, clean, key, valid_parent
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
    ExperienceResult,
    SourceDocumentSummary,
)

router = APIRouter(prefix="/api/claims", tags=["claims"])


async def _get_owned_claim(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    claim_id: str,
) -> ProfileClaim:
    stmt = select(ProfileClaim).where(
        ProfileClaim.id == claim_id,
        ProfileClaim.user_id == user_id,
    )
    claim = (await db.execute(stmt)).scalar_one_or_none()
    if claim is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Claim not found.",
        )
    return claim


async def _validate_links(db: AsyncSession, claim: ProfileClaim):
    if claim.kind == "heading" and claim.category not in {"role", "project"}:
        raise HTTPException(422, "Only roles and projects can be headings.")
    if claim.parent_id:
        parent = await _get_owned_claim(db, user_id=claim.user_id, claim_id=claim.parent_id)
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
        user_id=user.id,
        **body.model_dump(exclude_none=True),
        original_text=body.claim_text,
    )
    claim.provenance = body.provenance or "owner"
    await _validate_links(db, claim)
    db.add(claim)
    await db.commit()
    await db.refresh(claim)
    return (await claim_reviews(db, user.id, [claim]))[0]


@router.post("/experience", response_model=ExperienceResult, status_code=201)
async def add_experience(
    body: ExperienceEntry,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save one source and its user-written drafts together, entirely locally."""
    raw = "\n".join(filter(None, [body.context, body.date_range, body.details]))
    scrubbed = scrub_resume_pii(raw)
    context = scrub_resume_pii(body.context).redacted_text.strip()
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
    if not context or len(context) > 255 or len(dates or "") > 100:
        raise HTTPException(422, "Please shorten the title, employer or dates.")
    previous = await db.scalars(
        select(ProfileClaim.claim_text).where(
            ProfileClaim.user_id == user.id,
            ProfileClaim.employer_or_context == context,
            ProfileClaim.date_range == dates,
        )
    )
    known = {key(line) for line in previous}
    new = []
    for line in facts:
        if key(line) not in known:
            known.add(key(line))
            new.append(line)
    if not new:
        raise HTTPException(409, "These facts are already saved for this entry.")
    doc = SourceDocument(
        user_id=user.id,
        filename=f"{body.kind.title()} — {context}"[:255],
        mime_type="text/plain",
        sha256=scrubbed.raw_sha256,
        raw_text=raw,
        redacted_text=scrubbed.redacted_text,
        redacted_sha256=scrubbed.redacted_sha256,
        contact_header_json=scrubbed.contact_header.to_dict(),
    )
    db.add(doc)
    await db.flush()
    claims = [
        ProfileClaim(
            user_id=user.id,
            source_doc_id=doc.id,
            category="role" if body.kind == "job" else "project",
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
    await db.commit()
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


@router.post("/delete-bulk", status_code=204)
async def delete_claims(
    body: ClaimSelection, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Response:
    for claim in await selected_claims(db, user.id, body):
        await db.delete(claim)
    await db.commit()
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
        claim.verified_by_user = body.verified
        claim.updated_at = now

    await db.flush()
    reviews = await claim_reviews(db, user.id, claims)
    await db.commit()
    return ClaimBulkVerifyResponse(updated_count=len(claims), claims=reviews)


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
    claim = await _get_owned_claim(db, user_id=user.id, claim_id=claim_id)
    fields = body.model_fields_set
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
        claim.as_of = body.as_of or datetime.now(UTC).date()
        claim.verified_by_user = False
    with db.no_autoflush:
        await _validate_links(db, claim)
    if "verified_by_user" in fields and body.verified_by_user is not None:
        claim.verified_by_user = body.verified_by_user

    claim.updated_at = datetime.now(UTC)
    await db.commit()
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
    claim = await _get_owned_claim(db, user_id=user.id, claim_id=claim_id)
    claim.verified_by_user = body.verified
    claim.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(claim)
    return (await claim_reviews(db, user.id, [claim]))[0]


@router.delete("/{claim_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_claim(
    claim_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Delete a claim owned by the current user."""
    claim = await _get_owned_claim(db, user_id=user.id, claim_id=claim_id)
    await db.delete(claim)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
