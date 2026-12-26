"""Candidate profile and job-search preferences CRUD scoped to current user."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.db.models import CandidateProfile, CriteriaPreset, User
from app.db.session import get_db
from app.jobs import simulation
from app.jobs.commute import CITIES
from app.jobs.criteria import SOFTWARE, Criteria, PresetUpdate, PresetView, PresetWrite, name_key
from app.jobs.decisions import evaluate, known_skills
from app.jobs.schemas import ManualJob
from app.resume.experience import evidence as experience_evidence
from app.resume.master import commit_experience
from app.resume.schemas import (
    CandidateProfileResponse,
    CandidateProfileUpdateRequest,
    ProfilePreferencesSchema,
)

router = APIRouter(prefix="/api/profile", tags=["profile"])


@router.post("/simulate")
async def simulate_filters(
    body: simulation.Scenario,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await simulation.simulate(db, user.id, body)


def _to_profile_response(profile: CandidateProfile) -> CandidateProfileResponse:
    return CandidateProfileResponse(
        id=profile.id,
        version=profile.version,
        preferences=ProfilePreferencesSchema.model_validate(profile.preferences_json or {}),
        expanded_roles=dict(profile.expanded_roles_json or {}),
        skill_aliases=dict(profile.skill_aliases_json or {}),
        updated_at=profile.updated_at,
    )


def _profile_conflict() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail="Reload preferences and compare résumé sources and contact details.",
    )


async def _current_profile(
    db: AsyncSession, user: User, *, writing: bool = False
) -> CandidateProfile | None:
    stmt = (
        select(CandidateProfile)
        .where(CandidateProfile.user_id == user.id)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
    )
    sqlite = db.get_bind().dialect.name == "sqlite"
    if writing and sqlite:
        # SQLite ignores FOR UPDATE. Acquire its write lock before reading.
        await db.execute(update(User).where(User.id == user.id).values(id=User.id))
    profile = await db.scalar(stmt.with_for_update() if writing else stmt)
    if profile is not None:
        return profile

    # Serialize first creation when there is no profile row to lock yet.
    if not sqlite:
        await db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    elif not writing:
        await db.execute(update(User).where(User.id == user.id).values(id=User.id))
    # Never lock an existing profile after the owner. If another request created
    # it while we waited, a writer must start again with the new version.
    profile = await db.scalar(stmt)
    if writing and profile is not None:
        raise _profile_conflict()
    return profile


async def _get_or_create_profile(db: AsyncSession, user: User) -> CandidateProfile:
    profile = await _current_profile(db, user)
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
    existing = await _current_profile(db, user, writing=True)
    # Legacy callers can still save search preferences if they leave both
    # disclosure settings untouched. Explicit null broadens access too.
    if body.version is None:
        conflict = bool({"resume_sources", "resume_contact"} & body.preferences.model_fields_set)
    else:
        conflict = existing is None or existing.version != body.version
    if conflict:
        raise _profile_conflict()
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
        preferences = body.preferences.model_dump()
        for key in ("criteria", "resume_sources", "resume_contact"):
            if key not in body.preferences.model_fields_set:
                preferences[key] = profile.preferences_json.get(key)
        profile.preferences_json = preferences
        profile.expanded_roles_json = body.expanded_roles
        profile.skill_aliases_json = body.skill_aliases
        profile.updated_at = datetime.now(UTC)

    await db.flush()
    await db.refresh(profile, attribute_names=["updated_at"])
    saved = _to_profile_response(profile)
    await commit_experience(db, user.id)
    return saved


@router.get("/locations")
async def locations() -> list[str]:
    """No search queries or hometowns are transmitted to a geocoding service."""
    return list(CITIES)


@router.get("/locations/centres")
async def city_centres() -> dict[str, list[float]]:
    """The browser matches a position locally. No coordinates are uploaded."""
    return CITIES


@router.get("/presets")
async def presets(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(
        select(CriteriaPreset)
        .where(CriteriaPreset.user_id == user.id)
        .order_by(CriteriaPreset.name_key)
    )
    return {"software": SOFTWARE, "personal": [PresetView.model_validate(r) for r in rows]}


async def owned_preset(db, owner, preset_id, revision):
    row = await db.scalar(
        select(CriteriaPreset)
        .where(CriteriaPreset.user_id == owner, CriteriaPreset.id == preset_id)
        .with_for_update()
    )
    if row is None:
        raise HTTPException(404, "Preset not found.")
    if row.revision != revision:
        raise HTTPException(409, "Preset changed. Reload presets and try again.")
    return row


async def store_preset(db, row, body):
    row.name = body.name
    row.name_key = name_key(body.name)
    row.criteria = body.criteria.model_dump()
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "You already have a preset with that name.") from None
    return PresetView.model_validate(row)


@router.post("/presets", status_code=201)
async def create_preset(
    body: PresetWrite, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> PresetView:
    return await store_preset(db, CriteriaPreset(user_id=user.id), body)


@router.put("/presets/{preset_id}")
async def update_preset(
    preset_id: uuid.UUID,
    body: PresetUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PresetView:
    row = await owned_preset(db, user.id, preset_id, body.revision)
    row.revision += 1
    return await store_preset(db, row, body)


@router.delete("/presets/{preset_id}", status_code=204)
async def delete_preset(
    preset_id: uuid.UUID,
    revision: int = Query(ge=1),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await owned_preset(db, user.id, preset_id, revision)
    await db.delete(row)
    await db.commit()


class CriteriaPreview(BaseModel):
    criteria: Criteria
    posting: ManualJob


@router.post("/criteria/preview")
async def preview_criteria(
    body: CriteriaPreview,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    profile = await db.scalar(
        select(CandidateProfile)
        .where(CandidateProfile.user_id == user.id)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
    )
    prefs = ProfilePreferencesSchema.model_validate(profile.preferences_json if profile else {})
    claims = await experience_evidence(db, user.id)
    evidence = known_skills(
        [c.claim_text for c in claims], profile.skill_aliases_json if profile else {}
    )
    return evaluate(body.posting, body.criteria, prefs, evidence, datetime.now(UTC).date())
