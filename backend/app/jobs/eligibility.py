"""Local eligibility checks shared by discovery, criteria and manual screening."""

import re
from datetime import date
from typing import get_args

from app.jobs.commute import normalize, office_fit, office_mode, office_place, sites
from app.jobs.schemas import Facts, ManualJob
from app.resume.schemas import ProfilePreferencesSchema, Seniority

LEVELS = get_args(Seniority)
FOREIGN = r"(?:us|u s|usa|u s a|united states|uk|united kingdom|europe|latin america|australia)"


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
    if not sites(job) or not prefs.target_locations:
        return None
    # Manual postings use commute as a soft score, not a discovery cutoff.
    match = office_fit(job, prefs.model_copy(update={"hometown": None}))
    if (
        match
        or job.work_mode in {"hybrid", "onsite"}
        and not (prefs.hometown and prefs.commute_radius)
    ):
        return match
    return None


# Identify the advertised position, not a manager or office named in its title.
_EXECUTIVE = re.compile(
    r"\b(?:[ase]?vp|vice president|president|chief (?:[\w&]+ ){1,4}officer|chief of staff|"
    r"ceo|cto|cfo|coo|cio|cmo|cpo|ciso|dean|provost|chancellor|"
    r"(?:executive|managing) director|head of)\b(?!['’]s\b)"
)


def position_title(title):
    title = re.sub(
        r"\b(assistant|support|coordinator|administrator|secretary)"
        r"(?:\s+(?:to|for)\b|\s*[,|–—-]).*",
        r"\1",
        title.casefold(),
    )
    title = re.split(r"\b(?:reporting to|office of)\b", title, maxsplit=1)[0]
    title = normalize(title.replace("’", "'"))
    # A team reporting into the CTO's office is not itself an executive role.
    return re.sub(_EXECUTIVE.pattern + r" office\b", "", title).strip()


def title_level(title):
    title = position_title(title)
    if _EXECUTIVE.search(title):
        return "executive"
    if re.search(
        r"^(?:(?:senior|sr|associate|assistant) )?director\b|"
        r"\b(?:engineering|technology|software) (?:director|manager)\b|"
        r"\bmanager (?:of )?engineering\b",
        title,
    ):
        return "lead"
    title = re.sub(r"\blead generation\b", " ", title)
    if title in {"executive", "executive management"}:
        return "executive"
    if contains(title, "sr"):
        return "senior"
    return next((s for s in LEVELS if s != "executive" and contains(title, s)), None)


def effective_facts(job: ManualJob, facts: Facts, metadata: dict | None) -> Facts:
    posting = job.model_copy(update=facts.model_dump(include=set(Facts.model_fields)))
    mode = office_mode(posting) or facts.work_mode
    if not mode and (
        (metadata or {}).get("virtual")
        or re.search(r"\b(remote|virtual)\b", " ".join(sites(facts)), re.I)
        or re.search(r"\b(?<!not )fully remote\b|\bremote across Canada\b", job.description, re.I)
    ):
        mode = "remote"
    level = facts.seniority or title_level(job.title)
    return facts.model_copy(update={"work_mode": mode, "seniority": level})


def country(job: ManualJob, facts: Facts, metadata: dict | None) -> bool | None:
    countries = (metadata or {}).get("countries", [])
    locations = [normalize(site).replace("(", "").replace(")", "") for site in sites(facts)]
    jurisdictions = [site for site in locations if site not in {"remote", "virtual", "unknown"}]
    description = normalize(job.description)
    restricted = re.search(
        rf"\b{FOREIGN} (?:residents )?only\b"
        rf"|\bmust (?:reside|live|be based) in (?:the )?{FOREIGN}\b(?! (?:or|and) canada)",
        description,
    )
    if facts.canada_eligible is False or restricted:
        return False
    if jurisdictions and all(
        re.fullmatch(rf"(?:remote {FOREIGN}(?: only)?|{FOREIGN} (?:only|remote))", site)
        for site in jurisdictions
    ):
        return False
    if facts.work_mode != "remote":
        if (countries and "CA" not in countries) or (
            locations and all(re.fullmatch(FOREIGN, site) for site in locations)
        ):
            return False
    if (
        facts.canada_eligible
        or "CA" in countries
        or any(
            re.fullmatch(
                r"(?:remote )?(?:worldwide|global|anywhere in the world)(?: remote)?", site
            )
            for site in locations
        )
        or any(re.search(r"\bcanada\b", site) or office_place(site)[1] for site in locations)
        or re.search(
            r"\b(remote (in |across )?(canada|ontario)|open to canadian residents|"
            r"(?:work from|based|located|candidates) anywhere in canada)\b",
            description,
        )
    ):
        return True
    return None


def clarification_reasons(
    job: ManualJob, facts: Facts, prefs: ProfilePreferencesSchema, metadata: dict | None = None
) -> list[str]:
    facts = effective_facts(job, facts, metadata)
    reasons = []
    if facts.work_mode == "remote":
        if country(job, facts, metadata) is None:
            reasons.append("confirm_remote_eligibility")
    elif (
        facts.work_mode
        and (prefs.target_locations or prefs.hometown)
        and office_fit(facts, prefs) is None
    ):
        reasons.append("confirm_location")
    if prefs.require_salary and facts.salary_min is None and facts.salary_max is None:
        reasons.append("confirm_salary")
    return reasons


# Only disjoint, identifiable occupations are a conflict. Generic titles and
# adjacent specialties are left for ranking rather than requiring title overlap.
OCCUPATIONS = (
    r"software|developer|programmer|frontend|backend|full stack|devops|data engineer",
    r"nurse|physician|pharmacist|dentist",
    r"graphic designer|art director|illustrator",
    r"warehouse (?:worker|associate|supervisor)|forklift operator|truck driver",
    r"sales engineer|solutions consultant|account manager",
    r"technical support|help desk|desktop support",
    r"plumber|electrician|carpenter|welder",
    r"account executive|sales representative|sales manager|cashier|retail associate",
    r"accountant|bookkeeper|financial analyst",
    r"recruiter|human resources|talent acquisition",
    r"chef|bartender|cook|waiter",
    r"dean(?!'s)|provost|professor|lecturer|school teacher",
    r"product designer|ux designer|ui designer",
    r"copywriter|content writer|marketing manager",
    r"product manager|program manager|project manager",
)


def occupations(title: str) -> set[str]:
    title = position_title(title)
    return {group for group in OCCUPATIONS if re.search(rf"\b(?:{group})\b", title)}


def context_overlap(job: ManualJob, prefs: ProfilePreferencesSchema) -> float | None:
    terms = set(re.findall(r"\b[\w+#]{4,}\b", prefs.work_context.casefold())) - {
        "with",
        "from",
        "that",
        "this",
        "work",
        "working",
        "want",
        "looking",
        "team",
        "role",
    }
    if not terms:
        return None
    words = set(re.findall(r"\b[\w+#]{4,}\b", f"{job.title} {job.description}".casefold()))
    return len(terms & words) / len(terms)


def hard_rules(
    body: ManualJob,
    facts: Facts,
    prefs: ProfilePreferencesSchema,
    today: date,
    *,
    discovery: bool = False,
    metadata: dict | None = None,
) -> list[str]:
    facts = effective_facts(body, facts, metadata)
    reasons = []
    if body.company.casefold() in {v.strip().casefold() for v in prefs.blocked_companies}:
        reasons.append("blocked_company")
    text = f"{body.title} {body.company} {body.description}"
    if any(contains(text, term) for term in prefs.blocked_terms + prefs.dealbreakers):
        reasons.append("blocked_term")
    if facts.posted_at and (today - facts.posted_at).days > 30:
        reasons.append("stale")
    if country(body, facts, metadata) is False:
        reasons.append("canada_ineligible")
    if facts.work_mode in {"hybrid", "onsite"}:
        fit = office_fit(facts, prefs) if discovery else geography(facts, prefs)
        if fit is False:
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
    elif prefs.max_seniority in {"intern", "junior", "intermediate"} and re.search(
        r"\bstaff (?:[\w-]+,? ){0,3}(?:engineer(?:ing)?|developer)\b", body.title, re.I
    ):
        reasons.append("above_max_seniority")
    if (
        prefs.min_salary_cad is not None
        and facts.salary_max is not None
        and facts.salary_max < prefs.min_salary_cad
        and (facts.salary_currency or "").upper() == "CAD"
        and (facts.salary_period or "").lower() in {"year", "annual", "yearly", "annually"}
    ):
        reasons.append("below_min_salary")
    actual = occupations(body.title)
    targets = [occupations(role) for role in prefs.target_roles]
    if any(contains(body.title, role) for role in prefs.avoid_roles) or (
        actual and targets and all(target and target.isdisjoint(actual) for target in targets)
    ):
        reasons.append("role_conflict")
    return reasons
