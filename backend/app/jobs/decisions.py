"""Shared local criteria evaluation. No posting writes or model calls."""

import hashlib
import json
import re
from datetime import date

from app.jobs.commute import normalize, office_mode, office_place
from app.jobs.criteria import Criteria, compile_pattern
from app.jobs.schemas import ManualJob
from app.jobs.scoring import LEVELS, contains, hard_rules
from app.resume.schemas import ProfilePreferencesSchema

EVALUATOR_VERSION = 2


def fingerprint(*values) -> str:
    payload = json.dumps([EVALUATOR_VERSION, *values], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def matches(pattern: str, text: str) -> bool:
    return compile_pattern(pattern).isinstance_python(text)


def known_skills(claims: list[str], aliases: dict[str, list[str]]) -> str:
    evidence = "\n".join(claims)
    grounded = []
    for canonical, variants in aliases.items():
        group = [canonical, *variants]
        if any(contains(evidence, term) for term in group):
            grounded.extend(group)
    return "\n".join([evidence, *grounded])


def region(job: ManualJob, rules: Criteria, metadata: dict) -> tuple[str | None, str | None]:
    location = normalize(job.location or "")
    countries = metadata.get("countries", [])
    virtual = job.work_mode == "remote"
    canada = "CA" in countries or bool(re.search(r"\b(canada|ontario)\b", location))
    canada = canada or location in {"ca", "on", "remote on"} or location.endswith(" on")
    foreign = r"(?:us|usa|united states|uk|united kingdom|europe|australia)"
    # An office country without a restriction does not disqualify virtual applicants.
    restricted = re.search(
        rf"\b{foreign} (?:residents )?only\b"
        rf"|\bmust (?:reside|live|be based) in (?:the )?{foreign}\b",
        normalize(job.description),
    ) or re.fullmatch(rf"(?:remote {foreign}(?: only)?|{foreign} (?:only|remote))", location)
    if restricted or job.canada_eligible is False:
        return "canada_ineligible", None
    if virtual:
        eligible = (
            canada
            or job.canada_eligible
            or re.search(
                r"\b(remote (in |across )?(canada|ontario)|open to canadian residents)\b",
                normalize(job.description),
            )
        )
        return None, None if eligible else "confirm_remote_eligibility"
    if (countries and "CA" not in countries) or re.fullmatch(foreign, location):
        return "canada_ineligible", None
    if location in {"", "canada", "ca", "ontario", "on", "unknown", "unspecified"}:
        return None, "confirm_location"
    if rules.allow_cities:
        allowed = [office_place(city) for city in rules.allow_cities]
        for place in re.split(r"\s*[|;/]\s*|\s+or\s+", job.location, flags=re.I):
            city, province = office_place(place)
            if city and any(
                city == name and (not province or not region or province == region)
                for name, region in allowed
            ):
                return None, place
        return "outside_commute_band", None
    return None, None


def evaluate(
    job: ManualJob,
    rules: Criteria,
    prefs: ProfilePreferencesSchema,
    evidence: str,
    today: date,
    metadata: dict | None = None,
) -> dict:
    title = job.title
    text = title + "\n" + job.description
    level = next((s for s in LEVELS if contains(title, s)), None)
    hits = {
        group: [f"{group}.{i}" for i, p in enumerate(getattr(rules, group)) if matches(p, title)]
        for group in ("title_include", "title_exclude", "level_bands")
    }
    band = hits["level_bands"]
    facts = job.model_copy(update={"seniority": job.seniority or level})
    if band and facts.seniority in {"junior", "intermediate", "senior", None}:
        # Pick a point in the intersection of the advertised and requested bands.
        lower = "junior" if contains(title, "junior") else "intermediate"
        minimum = prefs.min_seniority or lower
        facts.seniority = LEVELS[
            min(LEVELS.index("senior"), max(LEVELS.index(lower), LEVELS.index(minimum)))
        ]
    facts.work_mode = office_mode(job) or facts.work_mode
    if not facts.work_mode and (
        (metadata or {}).get("virtual")
        or re.search(r"\b(remote|virtual)\b", job.location or "", re.I)
    ):
        facts.work_mode = "remote"
    existing = hard_rules(job, facts, prefs, today, discovery=True, metadata=metadata)
    reasons = [r for r in existing if r in {"blocked_company", "blocked_term", "stale"}]
    rule_ids = hits["title_include"] + hits["title_exclude"] + band
    if rules.title_include and not hits["title_include"]:
        reasons.append("title_not_included")
    if hits["title_exclude"]:
        reasons.append("title_excluded")
    # A senior range cannot exempt an unrelated Staff, Principal or Lead marker.
    checked_title = re.sub(r"\b(senior|sr)\b", "", title, flags=re.I) if band else title
    levels = [
        f"level_reject.{index}"
        for index, pattern in enumerate(rules.level_reject)
        if matches(pattern, checked_title)
        or (facts.seniority and matches(pattern, facts.seniority))
    ]
    if levels:
        rule_ids.extend(levels)
        reasons.append("level_excluded")
    reasons.extend(r for r in existing if r in {"above_max_seniority", "below_min_seniority"})
    requirements_text = re.sub(
        r"\bno (?:security clearance|protected b(?: clearance)?|french) (?:is )?required\b",
        " ",
        text,
        flags=re.I,
    )
    required = [
        rule.name for rule in rules.requirements if matches(rule.pattern, requirements_text)
    ]
    if required:
        reasons.append("mandatory_requirement")
    conflict, note = region(facts, rules, metadata or {})
    if conflict:
        reasons.append(conflict)
    if "location_conflict" in existing and (
        not rules.allow_cities or facts.work_mode in {"hybrid", "onsite"}
    ):
        reasons.append("location_conflict")
    if "work_mode_conflict" in existing:
        reasons.append("work_mode_conflict")

    result = dict(
        evaluator_version=EVALUATOR_VERSION,
        rule_ids=rule_ids,
        reasons=reasons,
        requirements=required,
        region_note=note,
        gaps=[],
        core=[],
        adjacent=[],
        stack_score=None,
    )
    if reasons:
        return dict(result, decision="reject", reason=reasons[0])

    core = [rule.name for rule in rules.core if matches(rule.pattern, text)]
    adjacent = [rule.name for rule in rules.adjacent if matches(rule.pattern, text)]
    gaps = [
        rule.name
        for rule in rules.gaps
        if matches(rule.pattern, text) and not matches(rule.pattern, evidence)
    ]
    score = round(100 * (0.72 * len(core) / len(rules.core) + 0.28 * min(len(adjacent) / 10, 1)))
    if note == "confirm_remote_eligibility":
        decision, reason = "watch", note
    elif not core:
        decision, reason = "reject", "no_core_overlap"
    elif len(core) == 1:
        decision, reason = "watch", "thin_stack_signal"
    elif len(core) >= rules.match_min_core_hits and score >= rules.match_min_score:
        decision, reason = "match", "core_stack_match"
    else:
        decision, reason = "watch", "partial_overlap"
    return dict(
        result,
        decision=decision,
        reason=reason,
        core=core,
        adjacent=adjacent,
        gaps=gaps,
        stack_score=score,
    )
