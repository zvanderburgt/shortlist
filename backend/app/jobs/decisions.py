"""Shared local criteria evaluation. No posting writes or model calls."""

import hashlib
import json
import re
from datetime import date

from app.jobs.commute import office_place, sites
from app.jobs.criteria import Criteria, compile_pattern
from app.jobs.eligibility import (
    LEVELS,
    clarification_reasons,
    contains,
    effective_facts,
    hard_rules,
)
from app.jobs.schemas import ManualJob
from app.resume.schemas import ProfilePreferencesSchema

EVALUATOR_VERSION = 4
# Independent of local filter revisions. Also used by paid review caches.
FINGERPRINT_VERSION = 3


def fingerprint(*values) -> str:
    payload = json.dumps([FINGERPRINT_VERSION, *values], sort_keys=True, separators=(",", ":"))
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


def region(job: ManualJob, rules: Criteria) -> tuple[str | None, str | None]:
    if job.work_mode == "remote":
        return None, None
    places = sites(job)
    if not any(office_place(place)[0] for place in places):
        return None, "confirm_location"
    if rules.allow_cities:
        allowed = [office_place(city) for city in rules.allow_cities]
        for place in places:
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
    hits = {
        group: [f"{group}.{i}" for i, p in enumerate(getattr(rules, group)) if matches(p, title)]
        for group in ("title_include", "title_exclude", "level_bands")
    }
    band = hits["level_bands"]
    facts = effective_facts(job, job, metadata)
    if band and facts.seniority in {"junior", "intermediate", "senior", None}:
        # Pick a point in the intersection of the advertised and requested bands.
        lower = "junior" if contains(title, "junior") else "intermediate"
        minimum = prefs.min_seniority or lower
        facts.seniority = LEVELS[
            min(LEVELS.index("senior"), max(LEVELS.index(lower), LEVELS.index(minimum)))
        ]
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
    conflict, note = region(facts, rules)
    if "canada_ineligible" in existing:
        reasons.append("canada_ineligible")
    if conflict:
        reasons.append(conflict)
    reasons.extend(r for r in existing if r not in reasons)
    unknowns = clarification_reasons(job, facts, prefs, metadata)
    if "confirm_remote_eligibility" in unknowns:
        note = "confirm_remote_eligibility"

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
    if unknowns:
        decision, reason = "watch", unknowns[0]
    elif not core:
        decision, reason = "watch", "no_core_overlap"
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
