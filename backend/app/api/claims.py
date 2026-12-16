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
from app.resume.grouping import claim_reviews
from app.resume.schemas import (
    ClaimBulkVerifyRequest,
    ClaimBulkVerifyResponse,
    ClaimCategory,
    ClaimCreateRequest,
    ClaimResponse,
    ClaimUpdateRequest,
    ClaimVerifyRequest,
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
        source_doc_id=body.source_doc_id,
        category=body.category,
        employer_or_context=body.employer_or_context,
        date_range=body.date_range,
        claim_text=body.claim_text,
        verified_by_user=body.verified_by_user,
    )
    db.add(claim)
    await db.commit()
    await db.refresh(claim)
    return (await claim_reviews(db, user.id, [claim]))[0]


@router.post("/verify-bulk", response_model=ClaimBulkVerifyResponse)
async def bulk_verify_claims(
    body: ClaimBulkVerifyRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClaimBulkVerifyResponse:
    """Verify or unverify multiple claims owned by the current user."""
    stmt = select(ProfileClaim).where(
        ProfileClaim.user_id == user.id,
        ProfileClaim.id.in_(body.claim_ids),
    )
    claims = list((await db.execute(stmt)).scalars().all())
    now = datetime.now(UTC)
    for claim in claims:
        claim.verified_by_user = body.verified
        claim.updated_at = now

    await db.commit()
    for claim in claims:
        await db.refresh(claim)

    return ClaimBulkVerifyResponse(
        updated_count=len(claims),
        claims=await claim_reviews(db, user.id, claims),
    )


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
