"""Discovery estimates. Keep manual extraction, scores and tailoring independent."""

import asyncio
import re
import time
from datetime import UTC, datetime

from sqlalchemy import select, update

from app.config import get_settings
from app.db.models import CandidateProfile, Job, Listing, ListingReview, ProfileClaim, User
from app.jobs.commute import INDEX, PROVINCES, commute_fit, normalize
from app.jobs.embeddings import digest, vectors
from app.jobs.schemas import ManualJob
from app.jobs.scoring import LEVELS, geography, hard_rules
from app.llm.errors import BudgetExceededError
from app.resume.pii import scrub_resume_pii
from app.resume.schemas import CandidateProfileUpdateRequest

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


async def context(db, owner):
    p = await db.scalar(
        select(CandidateProfile)
        .where(CandidateProfile.user_id == owner)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
    )
    profile = (
        CandidateProfileUpdateRequest(
            preferences=p.preferences_json,
            expanded_roles=p.expanded_roles_json,
            skill_aliases=p.skill_aliases_json,
        )
        if p
        else CandidateProfileUpdateRequest()
    )
    confirmed = list(
        await db.scalars(
            select(ProfileClaim.claim_text)
            .where(ProfileClaim.user_id == owner, ProfileClaim.verified_by_user.is_(True))
            .order_by(ProfileClaim.id)
        )
    )
    adjacent = profile.expanded_roles.get("adjacent", [])
    adjacent = [s for s in adjacent if isinstance(s, str)] if isinstance(adjacent, list) else []
    targets = profile.preferences.target_roles
    evidence = clean("\n".join(confirmed))
    preview = clean("\n".join([*targets, *adjacent, evidence]))[:3200]
    vocabulary = set()
    for claim in confirmed:
        vocabulary.update(expand_terms(terms(clean(claim)), profile.skill_aliases))
    return profile.preferences, adjacent, vocabulary, preview, p.version if p else 0


def excerpt(posting):
    return clean(posting["title"] + "\n" + posting["description"][:1600])[:1000]


def estimate(posting, ctx, today):
    prefs, adjacent, vocab, _, version = ctx
    # Already validated on ingestion. Do not parse job HTML again.
    job = ManualJob.model_construct(**posting)
    title = terms(job.title, role=True)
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


async def rank(factory, owner, settings=None):
    started = time.monotonic()
    settings = settings or get_settings()
    async with factory() as db:
        ctx = await context(db, owner)
        config = await db.scalar(select(User.matching).where(User.id == owner)) or {"mode": "off"}
        ranked = (
            select(Listing.group_id)
            .join(Job, Job.canonical_url_hash == Listing.canonical_url_hash)
            .where(Job.user_id == owner, Listing.user_id == owner)
        )
        dismissed = select(ListingReview.group_id).where(
            ListingReview.user_id == owner, ListingReview.state == "dismissed"
        )
        stmt = (
            select(Listing.id, Listing.group_id, Listing.posting)
            .where(
                Listing.user_id == owner,
                Listing.misses < 3,
                Listing.group_id.not_in(ranked),
                Listing.group_id.not_in(dismissed),
            )
            .order_by(Listing.misses, Listing.first_seen_at, Listing.id)
        )
        rows = await db.stream(stmt.execution_options(yield_per=64))
        details = {}
        groups = {}
        today = datetime.now(UTC).date()
        async for uid, group, posting in rows:
            if group not in groups:
                detail = estimate(posting, ctx, today)
                groups[group] = (detail, posting["title"], posting["description"][:1600])
            details[uid] = groups[group][0]
    rules_ms = round((time.monotonic() - started) * 1000)
    report = {"count": len(groups), "mode": config["mode"], "rules_ms": rules_ms, "compared": 0}
    eligible = sorted(
        (v for v in groups.values() if not v[0]["filters"]), key=lambda v: -v[0]["rules"]
    )[:32]
    preview = ctx[3]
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
                for (detail, _, _), vec in zip(eligible, encoded[1:], strict=True):
                    detail["similarity"] = round(max(0, min(1, float(encoded[0] @ vec))), 4)
                    detail["mode"] = config["mode"]
                report.update(compared=len(eligible), computed=misses)
            except BudgetExceededError:
                report["fallback"] = "budget"
            except Exception:
                # Never include remote payloads, credentials or personal input in reports.
                report["fallback"] = "embedding_unavailable"
    changes = []
    for uid, item in details.items():
        fit = item["rules"]
        if "similarity" in item:
            fit = round(0.75 * fit + 25 * item["similarity"])
        changes.append(dict(id=uid, fit=-1 if item["filters"] else fit, fit_detail=item))
    if changes:
        async with factory.begin() as db:
            await db.execute(update(Listing), changes)
    report["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    return report
