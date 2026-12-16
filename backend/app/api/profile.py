"""Candidate profile and job-search preferences CRUD scoped to current user."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.db.models import CandidateProfile, User
from app.db.session import get_db
from app.jobs.commute import CITIES
from app.resume.schemas import (
    CandidateProfileResponse,
    CandidateProfileUpdateRequest,
    ProfilePreferencesSchema,
)

router = APIRouter(prefix="/api/profile", tags=["profile"])


def _to_profile_response(profile: CandidateProfile) -> CandidateProfileResponse:
    return CandidateProfileResponse(
        id=profile.id,
        version=profile.version,
        preferences=ProfilePreferencesSchema.model_validate(profile.preferences_json or {}),
        expanded_roles=dict(profile.expanded_roles_json or {}),
        skill_aliases=dict(profile.skill_aliases_json or {}),
        updated_at=profile.updated_at,
    )


async def _get_or_create_profile(db: AsyncSession, user: User) -> CandidateProfile:
    stmt = (
        select(CandidateProfile)
        .where(CandidateProfile.user_id == user.id)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
    )
    profile = (await db.execute(stmt)).scalar_one_or_none()
    if profile is not None:
        return profile

    profile = CandidateProfile(
        user_id=user.id,
        version=1,
        preferences_json=ProfilePreferencesSchema().model_dump(),
        expanded_roles_json={},
        skill_aliases_json={},
    )
    db.add(profile)
    await db.commit()
    await db.refresh(profile)
    return profile


@router.get("", response_model=CandidateProfileResponse)
async def get_profile(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CandidateProfileResponse:
    """Return the current user's candidate profile and search preferences."""
    profile = await _get_or_create_profile(db, user)
    return _to_profile_response(profile)


@router.put("", response_model=CandidateProfileResponse)
async def update_profile(
    body: CandidateProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CandidateProfileResponse:
    """Update the current user's preferences, expanded roles, and skill aliases."""
    stmt = (
        select(CandidateProfile)
        .where(CandidateProfile.user_id == user.id)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
    )
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if existing is None:
        profile = CandidateProfile(
            user_id=user.id,
            version=1,
            preferences_json=body.preferences.model_dump(),
            expanded_roles_json=body.expanded_roles,
            skill_aliases_json=body.skill_aliases,
        )
        db.add(profile)
    else:
        profile = existing
        profile.version += 1
        profile.preferences_json = body.preferences.model_dump()
        profile.expanded_roles_json = body.expanded_roles
        profile.skill_aliases_json = body.skill_aliases
        profile.updated_at = datetime.now(UTC)

    await db.commit()
    await db.refresh(profile)
    return _to_profile_response(profile)


@router.get("/locations")
async def locations() -> list[str]:
    """No search queries or hometowns are transmitted to a geocoding service."""
    return list(CITIES)


@router.get("/locations/centres")
async def city_centres() -> dict[str, list[float]]:
    """The browser matches a position locally. No coordinates are uploaded."""
    return CITIES
