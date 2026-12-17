"""Discovery estimates. Keep manual extraction, scores and tailoring independent."""

import asyncio
import re
import time
from datetime import UTC, date, datetime
from typing import NamedTuple

from sqlalchemy import select, update

from app.config import get_settings
from app.db.models import CandidateProfile, Job, Listing, ListingReview, ProfileClaim, User
from app.jobs import gaps, handled
from app.jobs.commute import INDEX, PROVINCES, commute_fit, normalize
from app.jobs.decisions import evaluate, fingerprint, known_skills
from app.jobs.embeddings import digest, vectors
from app.jobs.schemas import ManualJob
from app.jobs.scoring import LEVELS, geography, hard_rules
from app.llm.errors import BudgetExceededError
from app.resume.pii import scrub_resume_pii
from app.resume.schemas import CandidateProfileUpdateRequest, ProfilePreferencesSchema

STOP = set(
    """and the for from into using with that this you your our they have will has was work working
    developed built team teams company managed led delivered created across projects
     experience years skills technical including used
    new designed redacted_email redacted_phone redacted_url redacted_postal_code""".split()
)


def terms(text, *, role=False):
    return {
        t
        for t in re.findall(r"\.?[\w]+(?:[+#]+|(?:\.[\w]+)*)", text.casefold())
        if (len(t) > 2 or t in {"ai", "hr", "it", "ui", "ux", "rn", "c#", "qa", "go", "js", "c++"})
        and (role or t not in STOP)
        and not t[0].isdigit()
    }


def clean(text):
    return scrub_resume_pii(text).redacted_text.strip() if text.strip() else ""


def expand_terms(direct, aliases):
    expanded = direct.copy()
    for name, others in aliases.items():
        group = [name, *others]
        if any(terms(alias) and terms(alias) <= direct for alias in group):
            expanded.update(terms(" ".join(group)))
    return expanded


class RankingContext(NamedTuple):
    preferences: ProfilePreferencesSchema
    adjacent: list[str]
    vocabulary: set[str]
    preview: str
    version: int
    skills: str
    signature: str


async def profile_inputs(db, owner, *, lock=False):
    stmt = (
        select(CandidateProfile)
        .where(CandidateProfile.user_id == owner)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    p = await db.scalar(stmt.with_for_update(read=True) if lock else stmt)
    profile = (
        CandidateProfileUpdateRequest(
            preferences=p.preferences_json,
            expanded_roles=p.expanded_roles_json,
            skill_aliases=p.skill_aliases_json,
        )
        if p
        else CandidateProfileUpdateRequest()
    )
    claims = (
        select(ProfileClaim.claim_text)
        .where(ProfileClaim.user_id == owner, ProfileClaim.verified_by_user.is_(True))
        .order_by(ProfileClaim.id)
    )
    confirmed = list(await db.scalars(claims.with_for_update(read=True) if lock else claims))
    signature = fingerprint(profile.model_dump(mode="json"), confirmed)
    return profile, confirmed, p.version if p else 0, signature


async def current(db, owner, ctx):
    _, _, version, signature = await profile_inputs(db, owner, lock=True)
    return (version, signature) == (ctx.version, ctx.signature)


async def context(db, owner):
    profile, confirmed, version, signature = await profile_inputs(db, owner)
    adjacent = profile.expanded_roles.get("adjacent", [])
    adjacent = [s for s in adjacent if isinstance(s, str)] if isinstance(adjacent, list) else []
    targets = profile.preferences.target_roles
    evidence = clean("\n".join(confirmed))
    preview = clean("\n".join([*targets, *adjacent, evidence]))[:3200]
    vocabulary = set()
    for claim in confirmed:
        vocabulary.update(expand_terms(terms(clean(claim)), profile.skill_aliases))
    skills = known_skills(confirmed, profile.skill_aliases) if profile.preferences.criteria else ""
    return RankingContext(
        profile.preferences,
        adjacent,
        vocabulary,
        preview,
        version,
        skills,
        signature,
    )


def excerpt(posting):
    return clean(posting["title"] + "\n" + posting["description"][:1600])[:1000]


def legacy_filters(job, prefs, title, today):
    level = next((s for s in LEVELS if s in title), None)
    # Staff engineering titles exceed an intermediate ceiling. Avoid assigning
    # a precise level to Staff, which varies across employers and professions.
    staff_above_limit = (
        not level
        and prefs.max_seniority in {"intern", "junior", "intermediate"}
        and re.search(
            r"\bstaff (?:[\w-]+,? ){0,3}(?:engineer(?:ing)?|developer)\b", job.title, re.I
        )
    )
    # A feed may advertise a role as remote while restricting its country.
    places = prefs.target_locations or ([prefs.hometown] if prefs.hometown else [])
    if (
        job.work_mode == "remote"
        and job.location
        and places
        and all(
            normalize(p) in INDEX
            or normalize(p) in PROVINCES
            or normalize(p) == "canada"
            or normalize(p).endswith(" canada")
            for p in places
        )
        and re.fullmatch(
            r"(?:us|usa|united states|uk|united kingdom|europe|latin america|australia) only",
            normalize(job.location),
        )
    ):
        job.canada_eligible = False
    job.seniority = level
    reasons = hard_rules(job, job, prefs, today)
    if staff_above_limit:
        reasons.append("above_max_seniority")
    return reasons


def restore_posting(posting):
    # Already sanitized at ingestion. Restore the date without parsing HTML twice.
    job = ManualJob.model_construct(**posting)
    if isinstance(job.posted_at, str):
        job.posted_at = date.fromisoformat(job.posted_at)
    return job


def estimate(posting, ctx, today, decision=None):
    prefs, adjacent, vocab, _, version = ctx[:5]
    job = restore_posting(posting)
    title = terms(job.title, role=True)
    if prefs.criteria:
        decision = decision or evaluate(job, prefs.criteria, prefs, ctx.skills, today)
        reasons = []
        if decision["decision"] == "reject":
            reasons = decision["reasons"] or [decision["reason"]]
    else:
        reasons = legacy_filters(job, prefs, title, today)
    role, role_fit = "", 0.0
    for roles, weight in [(prefs.target_roles, 1), (adjacent, 0.8)]:
        for role_name in roles:
            tokens = terms(role_name, role=True)
            if tokens:
                value = weight * len(tokens & title) / len(tokens)
                if value > role_fit:
                    role, role_fit = role_name, value
    if not prefs.target_roles and not adjacent:
        role_fit = 0.5
    overlap = sorted(vocab & (title | terms(job.description)), key=lambda t: (t not in title, t))
    evidence = min(1, len(overlap) / min(8, len(vocab))) if vocab else 0.5
    location = geography(job, prefs)
    commute = commute_fit(job, prefs, job)
    practical = 1 if location else 0.5
    if commute and commute["credit"] is not None:
        practical = commute["credit"]
    points = {
        "role": round(45 * role_fit),
        "evidence": round(35 * evidence),
        "location": round(12 * practical),
        "mode": 8 if job.work_mode and prefs.work_modes else 4,
    }
    return {
        "rules": sum(points.values()),
        "points": points,
        "role": role,
        "matched": overlap[:8],
        "filters": reasons,
        "profile_version": version,
    }


def feedback_key(value):
    return " ".join(value.casefold().split())


async def dismissal_preferences(db, owner):
    """Collect only explicit ranking choices. Notes never enter scoring or prompts."""
    jobs = select(Job.title, Job.company, Job.dismissal["lower"].as_string()).where(
        Job.user_id == owner, Job.application_state == "dismissed"
    )
    listings = (
        select(
            Listing.posting["title"].as_string(),
            Listing.posting["company"].as_string(),
            ListingReview.dismissal["lower"].as_string(),
        )
        .join(ListingReview, ListingReview.group_id == Listing.group_id)
        .where(
            Listing.user_id == owner,
            ListingReview.user_id == owner,
            ListingReview.state == "dismissed",
        )
    )
    preferences = {"title": set(), "company": set()}
    for title, company, lower in await db.execute(jobs.union_all(listings)):
        if lower:
            preferences[lower].add(feedback_key(title if lower == "title" else company))
    return preferences


async def rank(factory, owner, settings=None):
    started = time.monotonic()
    settings = settings or get_settings()
    async with factory() as db:
        ctx = await context(db, owner)
        config = await db.scalar(select(User.matching).where(User.id == owner)) or {"mode": "off"}
        lower = await dismissal_preferences(db, owner)
        dismissed = select(ListingReview.group_id).where(
            ListingReview.user_id == owner, ListingReview.state == "dismissed"
        )
        stmt = (
            select(
                Listing.id,
                Listing.group_id,
                Listing.posting,
                Listing.source_metadata,
                Listing.decision_hash,
                Listing.decision_detail,
                Listing.evaluated_at,
            )
            .where(
                Listing.user_id == owner,
                Listing.available(datetime.now(UTC)),
                Listing.group_id.not_in(handled.excluded_groups(owner)),
                Listing.group_id.not_in(dismissed),
            )
            .order_by(Listing.misses, Listing.first_seen_at, Listing.id)
        )
        rows = await db.stream(stmt.execution_options(yield_per=64))
        groups = {}
        changes = []
        observations = []
        now = datetime.now(UTC)
        today = now.date()
        prefs = ctx.preferences
        async for uid, group, posting, metadata, prior_hash, prior, evaluated_at in rows:
            if group not in groups:
                result = signature = stamp = None
                if prefs.criteria:
                    job = restore_posting(posting)
                    stale = bool(job.posted_at and (today - job.posted_at).days > 30)
                    signature = fingerprint(ctx.signature, str(uid), posting, metadata, stale)
                    if signature == prior_hash and prior:
                        result, stamp = prior, evaluated_at
                    else:
                        result = evaluate(job, prefs.criteria, prefs, ctx.skills, today, metadata)
                        stamp = now
                    if result["gaps"]:
                        example = {k: posting.get(k) for k in ("title", "company", "url")}
                        observations.append((group, result["gaps"], example))
                detail = estimate(posting, ctx, today, result)
                penalty = 0
                for field, values in lower.items():
                    if values and feedback_key(posting[field]) in values:
                        detail["lowered_for"] = field
                        penalty = 10
                        break
                local = dict(
                    fit=-1 if detail["filters"] else max(0, detail["rules"] - penalty),
                    fit_detail=detail,
                    decision=result["decision"] if result else None,
                    decision_detail=result,
                    decision_hash=signature,
                    evaluated_at=stamp,
                )
                groups[group] = (local, posting["title"], posting["description"][:1600])
            changes.append(dict(id=uid, **groups[group][0]))
        if changes:
            if not await current(db, owner, ctx):
                return dict(count=0, mode=config["mode"], compared=0, fallback="profile_changed")
            for offset in range(0, len(changes), 128):
                await db.execute(update(Listing), changes[offset : offset + 128])
            if observations:
                await gaps.observe(db, owner, observations, prefs.criteria, now)
            await db.commit()
    rules_ms = round((time.monotonic() - started) * 1000)
    report = {"count": len(groups), "mode": config["mode"], "rules_ms": rules_ms, "compared": 0}
    eligible = sorted((v for v in groups.values() if v[0]["fit"] >= 0), key=lambda v: -v[0]["fit"])[
        :32
    ]
    preview = ctx.preview
    if config["mode"] != "off" and eligible:
        if not preview:
            report["fallback"] = "missing_profile"
        elif config["mode"] == "cloud" and digest(preview) != config.get("approved_hash"):
            report["fallback"] = "review_profile"
        else:
            try:
                texts = [preview] + [excerpt(dict(title=t, description=d)) for _, t, d in eligible]
                async with asyncio.timeout(28):
                    encoded, misses = await vectors(factory, settings, owner, config, texts)
                for (local, _, _), vec in zip(eligible, encoded[1:], strict=True):
                    detail = local["fit_detail"]
                    detail["similarity"] = round(max(0, min(1, float(encoded[0] @ vec))), 4)
                    detail["mode"] = config["mode"]
                report.update(compared=len(eligible), computed=misses)
            except BudgetExceededError:
                report["fallback"] = "budget"
            except Exception:
                # Never include remote payloads, credentials or personal input in reports.
                report["fallback"] = "embedding_unavailable"
    if report["compared"]:
        blends = []
        for row in changes:
            item = row["fit_detail"]
            if "similarity" in item:
                fit = round(0.75 * item["rules"] + 25 * item["similarity"])
                if item.get("lowered_for"):
                    fit = max(0, fit - 10)
                blends.append(dict(id=row["id"], fit=fit, fit_detail=item))
        async with factory.begin() as db:
            if await current(db, owner, ctx):
                await db.execute(update(Listing), blends)
            else:
                report["fallback"] = "profile_changed"
    report["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    return report
