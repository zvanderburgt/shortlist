"""Pure local gate and baseline. All scores are in hundredths until presentation."""

import re
from datetime import date
from typing import get_args

from app.db.models import ProfileClaim
from app.jobs.commute import commute_fit, office_fit
from app.jobs.schemas import ExtractedJob, Facts, ManualJob
from app.resume.schemas import CandidateProfileUpdateRequest, ProfilePreferencesSchema, Seniority

LEVELS = get_args(Seniority)
WEIGHTS = {"required": 4667, "preferred": 2000, "alignment": 2000, "practical": 1333}


def contains(text: str, term: str) -> bool:
    return bool(
        term.strip()
        and re.search(
            rf"(?<![\w+#]){re.escape(term.strip().casefold())}(?![\w+#])", text.casefold()
        )
    )


def geography(job: Facts, prefs: ProfilePreferencesSchema) -> bool | None:
    if job.work_mode == "remote":
        if not prefs.canada_remote_ok:
            return False
        return job.canada_eligible
    if not job.location or not prefs.target_locations:
        return None

    def parts(place: str) -> set[str]:
        return {
            "ontario" if p.strip().casefold() == "on" else p.strip().casefold()
            for p in place.split(",")
            if p.strip()
        }

    actual = parts(job.location)
    targets = [parts(t) for t in prefs.target_locations if t.strip()]
    if not actual or not targets or actual & {"unknown", "unspecified", "remote", "n/a"}:
        return None
    for target in targets:
        if target and target <= actual:
            return True
        if actual <= target and actual - {"ontario", "canada"}:
            return True
    if prefs.hometown and prefs.commute_radius:
        return None
    # A province alone can't disprove a city match. Remote may still be possible.
    if job.work_mode not in ("onsite", "hybrid"):
        return None
    if actual <= {"canada", "ontario"} or any(actual <= t for t in targets):
        return None
    if {"ontario"} in targets and len(actual) == 1:
        return None
    return False


def hard_rules(
    body: ManualJob,
    facts: Facts,
    prefs: ProfilePreferencesSchema,
    today: date,
    *,
    discovery: bool = False,
    metadata: dict | None = None,
) -> list[str]:
    reasons = []
    if body.company.casefold() in {v.strip().casefold() for v in prefs.blocked_companies}:
        reasons.append("blocked_company")
    text = f"{body.title} {body.company} {body.description}"
    if any(contains(text, term) for term in prefs.blocked_terms + prefs.dealbreakers):
        reasons.append("blocked_term")
    if facts.posted_at and (today - facts.posted_at).days > 30:
        reasons.append("stale")
    office = discovery and facts.work_mode in {"hybrid", "onsite"}
    countries = (metadata or {}).get("countries", [])
    if facts.canada_eligible is False or (office and countries and "CA" not in countries):
        reasons.append("canada_ineligible")
    if office:
        if office_fit(facts, prefs) is False:
            reasons.append("location_conflict")
    elif geography(facts, prefs) is False and facts.work_mode != "remote":
        reasons.append("location_conflict")
    if facts.work_mode and (
        (prefs.work_modes and facts.work_mode not in prefs.work_modes)
        or (facts.work_mode == "remote" and not prefs.canada_remote_ok)
    ):
        reasons.append("work_mode_conflict")
    if facts.seniority:
        level = LEVELS.index(facts.seniority)
        if prefs.min_seniority and level < LEVELS.index(prefs.min_seniority):
            reasons.append("below_min_seniority")
        if prefs.max_seniority and level > LEVELS.index(prefs.max_seniority):
            reasons.append("above_max_seniority")
    return reasons


def role_key(role: str) -> str:
    original = role.casefold()
    role = re.sub(r"\b(software|developer|engineer)\b", "", original).strip() or original
    return re.sub(r"[\s_-]", "", role)


def baseline(
    job: ExtractedJob,
    profile: CandidateProfileUpdateRequest,
    claims: list[ProfileClaim],
    *,
    posting: ManualJob | None = None,
) -> dict:
    prefs = profile.preferences
    aliases = {}
    for name, alternatives in profile.skill_aliases.items():
        for term in [name, *alternatives]:
            aliases[term.strip().casefold()] = name.casefold()
    seen = set()

    def skills(items: list[str]) -> dict:
        matches, gaps = {}, []
        for skill in items:
            key = aliases.get(skill.casefold(), skill.casefold())
            if key in seen:
                continue
            seen.add(key)
            terms = [skill, *(a for a, canonical in aliases.items() if canonical == key)]
            evidence = sorted(
                str(c.id)
                for c in claims
                if c.verified_by_user and any(contains(c.claim_text, t) for t in terms)
            )
            if evidence:
                matches[skill] = evidence
            else:
                gaps.append(skill)
        count = len(matches) + len(gaps)
        return {"matches": matches, "gaps": gaps, "ratio": len(matches) / count if count else None}

    required = skills(job.required_skills)
    preferred = skills(job.preferred_skills)
    adjacent = profile.expanded_roles.get("adjacent", [])
    adjacent = [r for r in adjacent if isinstance(r, str)] if isinstance(adjacent, list) else []
    family = role_key(job.role_family or "")
    role = "unknown"
    if family and (prefs.target_roles or adjacent):
        if family in map(role_key, prefs.target_roles):
            role = "target"
        elif family in map(role_key, adjacent):
            role = "adjacent"
        else:
            role = "other"
    role_fit = {"target": 1, "adjacent": 0.75, "other": 0, "unknown": 0.5}[role]
    # Any explicit level reaching Stage 2 is within configured bounds.
    level_fit = 1 if job.seniority and (prefs.min_seniority or prefs.max_seniority) else 0.5
    salary = None
    if prefs.min_salary_cad is not None:
        if job.salary_max is not None:
            salary = job.salary_max >= prefs.min_salary_cad
        elif job.salary_min is not None and job.salary_min >= prefs.min_salary_cad:
            salary = True
    practical = {
        "location": geography(job, prefs),
        "canada_eligible": job.canada_eligible,
        "work_mode": True if job.work_mode and prefs.work_modes else None,
        "salary": salary,
    }
    commute = commute_fit(job, prefs, posting)
    # A soft commute replaces a missing city match. Keep positive matches.
    factors = [
        0.5 if value is None else int(value)
        for key, value in practical.items()
        if not (commute is not None and key == "location" and value is None)
    ]
    if commute is not None:
        credit = commute["credit"]
        factors.append(0.5 if credit is None else credit)
    ratios = {
        "required": required["ratio"],
        "preferred": preferred["ratio"],
        "alignment": (role_fit * 2 + level_fit) / 3,
        "practical": sum(factors) / len(factors),
    }
    points = {
        k: round(w * (0.5 if ratios[k] is None else ratios[k])) / 100 for k, w in WEIGHTS.items()
    }
    return {
        "required": required,
        "preferred": preferred,
        "role": role,
        "seniority_fit": level_fit,
        "practical": practical,
        "commute": commute,
        "weights": {k: w / 100 for k, w in WEIGHTS.items()},
        "points": points,
    }
