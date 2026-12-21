"""Local qualification coverage and independent preference diagnostics."""

import re
from datetime import date, datetime

from app.db.models import ProfileClaim
from app.jobs.commute import commute_fit
from app.jobs.eligibility import LEVELS, contains, context_overlap, geography, hard_rules
from app.jobs.schemas import ExtractedJob, ManualJob
from app.resume.schemas import CandidateProfileUpdateRequest

__all__ = ["LEVELS", "baseline", "contains", "geography", "hard_rules", "role_key"]
WEIGHTS = {"required": 4667, "preferred": 2000, "alignment": 2000, "practical": 1333}


def role_key(role: str) -> str:
    original = role.casefold()
    role = re.sub(r"\b(software|developer|engineer)\b", "", original).strip() or original
    return re.sub(r"[\s_-]", "", role)


def _months(span: str | None) -> range:
    """Count explicit end months; year-only ranges use the difference in years."""
    today = date.today()
    now = today.year * 12 + today.month - 1
    parts = re.split(
        r"\s+(?:to|-)\s+|[–—]|(?<=\d)-(?=\d{4}\b|present|current)", (span or "").lower()
    )
    if len(parts) != 2:
        return range(0)
    bounds = []
    for part in parts:
        part = part.strip()
        if part in {"present", "current", "now"}:
            bounds.append(now)
            continue
        for fmt in ("%Y", "%Y-%m", "%Y-%m-%d", "%b %Y", "%B %Y", "%m/%Y"):
            try:
                parsed = datetime.strptime(part, fmt)
            except ValueError:
                continue
            end_month = bool(bounds) and fmt != "%Y"
            bounds.append(parsed.year * 12 + parsed.month - 1 + int(end_month))
            break
        else:
            return range(0)
    return range(bounds[0], min(bounds[1], now))


NEGATED = re.compile(r"\b(?:no|never|without|not|cannot|\w+n['’]t)\b(?:[^.;]|\.(?=\w))*", re.I)
_YEARS = re.compile(
    r"(?:at least |minimum (?:of )?)?(\d+)(?:\+|\s*[-–]\s*\d+)?\s*(?:years?|yrs?)\b['’]?\s*"
    r"(?:of )?(?:experience\b\s*)?(?:(?:in|with|using) )?",
    re.I,
)


def _normalize(text: str) -> str:
    text = " ".join(text.casefold().replace("’", "'").split())
    text = re.sub(
        r"\bfull[- ]stack(?: software)? (?:developer|engineer)\b", "full stack developer", text
    )
    text = re.sub(r"\b(bachelor|master)(?:'?s(?: degree)?| degree)\b", r"\1 degree", text)
    text = re.sub(r"\bb\.?sc\b\.?|\bbachelor of science\b", "bachelor degree", text)
    return re.sub(r"\bm\.?sc\b\.?|\bmaster of science\b", "master degree", text)


def split_duration(text: str) -> tuple[str, int]:
    duration = _YEARS.search(text)
    years = int(duration[1]) if duration else 0
    if duration and duration.start() == 0:
        text = text[duration.end() :]
    elif duration and not text[duration.end() :].strip(" ).,"):
        text = re.sub(r"(?:\s+for)?[\s,(–-]*$", "", text[: duration.start()], flags=re.I)
    return text, years


# A specific tool can establish a broad requirement, never the reverse.
_CATEGORIES = {
    "javascript framework": ("react", "angular", "vue", "vue.js", "svelte", "next.js"),
    "relational database": (
        "sql server",
        "mysql",
        "postgresql",
        "sqlite",
        "mariadb",
        "oracle database",
    ),
}
_EXAMPLES = {
    "javascript framework": {"redux", "typescript", "material ui"},
    "relational database": {"sql"},
}


def _category(text: str) -> str:
    match = re.fullmatch(
        r"(js framework|javascript framework|relational database)s?"
        r"(?: \(e\.g\.,? (.+)\)| (?:like|such as) (.+))?",
        text,
    )
    if not match:
        return text
    category = match[1].replace("js framework", "javascript framework")
    examples = match[2] or match[3]
    if examples:
        # Do not discard a second obligation following the examples.
        terms = re.split(r", (?:and |or )?| and | or ", examples)
        if not set(terms) <= set(_CATEGORIES[category]) | _EXAMPLES[category]:
            return text
    return category


def _alternatives(text: str) -> frozenset[str]:
    category = _category(text)
    if category in _CATEGORIES:
        return frozenset([category])
    # Only expand comma lists of short technology names with an explicit final OR.
    if re.fullmatch(r"(?:[\w.+#/-]+(?:\(\w+\))?, )+[\w.+#/-]+,? or [\w.+#/-]+", text):
        text = re.sub(r", (?:or )?", " or ", text)
    options = set()
    for term in text.split(" or "):
        if term in {"javascript/typescript", "typescript/javascript"}:
            options.update(("javascript", "typescript"))
        elif term in {"js/ts", "ts/js"}:
            options.update(("js", "ts", "javascript", "typescript"))
        else:
            options.add(_category(term))
    return frozenset(options)


def requirement(item: str) -> tuple[frozenset[str], int]:
    text, years = split_duration(_normalize(item))
    text = re.sub(r"^(?:experience (?:in|with)|proficiency in|knowledge of) ", "", text)
    if years:
        text = text.removesuffix(" experience")
        # In "as an engineering or technical program manager", engineering
        # alone is not a role.
        if " or " not in text:
            text = re.sub(r"^as (?:an? )?", "", text)
    return _alternatives(text), years


def qualification_coverage(required, preferred, skill_aliases, claims, *, components=False):
    aliases = {}
    names = {}
    for name, alternatives in skill_aliases.items():
        key = _normalize(name)
        names[key] = {_normalize(t) for t in [name, *alternatives] if t.strip()}
        for term in names[key]:
            aliases[term] = key
    evidence = []
    for claim in claims:
        if not claim.verified_by_user:
            continue
        text = _normalize(claim.claim_text)
        text = NEGATED.sub("", text)
        contextual = claim.category in {"role", "project", "metric"}
        if contextual or claim.category == "education":
            text += " | " + _normalize(claim.employer_or_context or "")
        evidence.append(
            (str(claim.id), text, _months(claim.date_range) if contextual else range(0), contextual)
        )

    def match(key, years):
        ids, months = set(), set()
        terms = set(names.get(key, [key]))
        if key in _CATEGORIES:
            terms.add(key + "s")
            if key == "javascript framework":
                terms.update(("js framework", "js frameworks"))
        for instance in _CATEGORIES.get(key, ()):
            terms.update(names.get(aliases.get(instance), [instance]))
        for uid, text, span, contextual in evidence:
            if key:
                if key == "equivalent experience" or not any(contains(text, t) for t in terms):
                    continue
            elif not (years and contextual):
                continue
            ids.add(uid)
            if years:
                months.update(span)
        return bool(ids) and len(months) >= years * 12, ids

    seen = {}

    def skills(items):
        matches, partial, gaps = {}, {}, []
        requirements = {}
        for item in items:
            keys, years = requirement(item)
            options = frozenset(aliases.get(t, t) for t in keys)
            if years > seen.get(options, -1) and (
                options not in requirements or years > requirements[options][0]
            ):
                requirements[options] = (years, item)
        seen.update({k: v[0] for k, v in requirements.items()})
        for options, (years, item) in requirements.items():
            met, some = set(), set()
            for option in options:
                full, ids = match(option, years)
                (met if full else some).update(ids)
            if components and not (met or some):
                # A part of a compound requirement can flag evidence for review,
                # but can never establish the complete qualification.
                for option in options:
                    for part in re.split(r",\s*|\s+and\s+|:\s+", option):
                        if part != option and len(part) >= 2:
                            some.update(match(aliases.get(part, part), years)[1])
            if met:
                matches[item] = sorted(met)
            elif some:
                partial[item] = sorted(some)
            else:
                gaps.append(item)
        count = len(matches) + len(partial) + len(gaps)
        ratio = (len(matches) + len(partial) / 2) / count if count else None
        return {"matches": matches, "partial": partial, "gaps": gaps, "ratio": ratio}

    return skills(required), skills(preferred)


def _salary_fit(job, prefs):
    low, high = prefs.target_salary_min_cad, prefs.target_salary_max_cad
    if low is None and high is None:
        low = prefs.min_salary_cad
    if low is None and high is None:
        return None
    if (job.salary_currency or "").upper() != "CAD" or (job.salary_period or "").lower() not in {
        "year",
        "annual",
        "annually",
        "yearly",
    }:
        return None
    start, end = job.salary_min, job.salary_max
    if low is not None and end is not None and end < low:
        return False
    if high is not None and start is not None and start > high:
        return True
    if start is not None and end is not None:
        return True
    # A lone bound outside the target may still allow overlap.
    value = start if start is not None else end
    if value is not None and (low is None or value >= low) and (high is None or value <= high):
        return True
    return None


def baseline(
    job: ExtractedJob,
    profile: CandidateProfileUpdateRequest,
    claims: list[ProfileClaim],
    *,
    posting: ManualJob | None = None,
) -> dict:
    prefs = profile.preferences
    required, preferred = qualification_coverage(
        job.required_skills, job.preferred_skills, profile.skill_aliases, claims
    )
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
    level_fit = 1 if job.seniority and (prefs.min_seniority or prefs.max_seniority) else 0.5
    if job.seniority and prefs.desired_seniority:
        level_fit = int(job.seniority in prefs.desired_seniority)
    modes = prefs.preferred_work_modes or prefs.work_modes
    practical = {
        "location": geography(job, prefs),
        "canada_eligible": job.canada_eligible,
        "work_mode": job.work_mode in modes if job.work_mode and modes else None,
        "salary": _salary_fit(job, prefs),
    }
    commute = commute_fit(job, prefs, posting)
    # A soft commute replaces a missing city match. Keep positive matches.
    factors = [
        0.5 if value is None else float(value)
        for key, value in practical.items()
        if not (commute is not None and key == "location" and value is None)
    ]
    if posting and (overlap := context_overlap(posting, prefs)) is not None:
        factors.append(overlap)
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
    coverage = required["ratio"]
    return {
        "qualification": round(coverage * 100, 2) if coverage is not None else None,
        "preference_fit": round(100 * (ratios["alignment"] * 0.6 + ratios["practical"] * 0.4), 2),
        "required": required,
        "preferred": preferred,
        "role": role,
        "seniority_fit": level_fit,
        "practical": practical,
        "commute": commute,
        "weights": {k: w / 100 for k, w in WEIGHTS.items()},
        "points": points,
    }
