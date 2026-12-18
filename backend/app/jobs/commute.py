"""City-centre estimates using an offline GeoNames Canada subset (see README)."""

import json
import math
import re
import unicodedata
from pathlib import Path

from app.jobs.schemas import Facts, ManualJob
from app.resume.schemas import ProfilePreferencesSchema

CITIES = json.loads(Path(__file__).with_name("cities.json").read_text(encoding="utf8"))
PROVINCES = dict(
    zip(
        (
            "alberta",
            "british columbia",
            "manitoba",
            "new brunswick",
            "newfoundland and labrador",
            "nova scotia",
            "ontario",
            "prince edward island",
            "quebec",
            "saskatchewan",
            "yukon",
            "northwest territories",
            "nunavut",
        ),
        "ab bc mb nb nl ns on pe qc sk yt nt nu".split(),
        strict=True,
    )
)


def normalize(value: str) -> str:
    plain = unicodedata.normalize("NFKD", value.casefold()).encode("ascii", "ignore").decode()
    return re.sub(r"[.,\s-]+", " ", plain).strip()


def index_cities() -> dict:
    index = {}
    for label, point in CITIES.items():
        city, province = label.rsplit(", ", 1)
        index[normalize(label)] = point
        key = normalize(city)
        # Do not silently choose a province when a city name is ambiguous.
        index[key] = None if key in index else point
        for name, abbr in PROVINCES.items():
            if abbr == province.lower():
                index[key + " " + name] = point
    return index


INDEX = index_cities()
CITY_PROVINCE = {
    normalize(city): province.lower()
    for city, province in (label.rsplit(", ", 1) for label in CITIES)
    if INDEX.get(normalize(city))
}


def sites(job: Facts) -> list[str]:
    return [
        site.strip()
        for place in [job.location or "", *job.locations]
        for site in re.split(r"[|;/]|\s+or\s+", place, flags=re.I)
        if site.strip()
    ]


def office_mode(job: ManualJob) -> str | None:
    """An office requirement takes precedence over a board's virtual flag."""
    if job.work_mode in {"hybrid", "onsite"}:
        return job.work_mode
    label = " | ".join([job.title, *sites(job)])
    if re.search(
        r"\bhybrid\b(?![ -]+(?:cloud|vehicle|engine|infrastructure|systems?)\b)", label, re.I
    ) or re.search(
        r"\b(?:hybrid (?:role|position|work(?:place|ing)? (?:model|schedule|arrangement)|schedule)|"
        r"(?:role|position|job|work (?:mode|model|arrangement))[: ]+(?:is )?(?:a )?hybrid|"
        r"(?:\d+|one|two|three|four) days? (?:per week |a week )?"
        r"(?:in (?:the )?office|on[- ]?site))\b",
        job.description,
        re.I,
    ):
        return "hybrid"
    if re.search(r"\bon[- ]?site\b", label, re.I):
        return "onsite"
    return None


def office_place(value: str) -> tuple[str, str | None]:
    """Canonical city and province; don't guess between namesakes."""
    place = normalize(
        re.sub(r"\b(?:hybrid|on[- ]?site|remote|in[- ]office)\b|[()]", " ", value, flags=re.I)
    )
    place = place.removeprefix("canada ").removeprefix("ca ").removesuffix(" canada")
    if place in {"canada", "ca", "unknown", "unspecified"}:
        return "", None
    if place.endswith(" ca") and place.split()[-2] in PROVINCES.values():
        place = place.removesuffix(" ca")
    for name, code in PROVINCES.items():
        if place in (name, code):
            return "", code
        for suffix in (name, code):
            if place.endswith(" " + suffix):
                return place.removesuffix(" " + suffix), code
            if place.startswith(suffix + " "):
                return place.removeprefix(suffix + " "), code
    return place, CITY_PROVINCE.get(place)


def office_fit(job: Facts, prefs: ProfilePreferencesSchema) -> bool | None:
    """Discovery accepts a selected office or a reachable city in the home province."""
    if not prefs.target_locations and not prefs.hometown:
        return None
    targets = [
        office_place(t)
        for t in prefs.target_locations
        if t.strip() and not re.search(r"\bremote\b", t, re.I)
    ]
    home = office_place(prefs.hometown) if prefs.hometown else None
    if home:
        targets.append(home)
    if not targets:
        return False
    conflict = False
    for site in sites(job):
        city, province = office_place(site)
        if not city and not province:
            continue
        if not city and any(region == province for _, region in targets):
            continue  # The province matches but we don't yet know the office city.
        conflict = True
        for target, region in targets:
            if region and province and region != province:
                continue
            if (city and city == target) or (not target and region and region == province):
                return True
        if home and prefs.commute_radius and province and province == home[1] and city:
            trip = commute_fit(
                job.model_copy(update={"location": f"{city}, {province}", "locations": []}),
                prefs,
                None,
            )
            if trip and trip["credit"] == 1:
                return True
    return False if conflict else None


def distance(origin: str, destination: str) -> float | None:
    a, b = [INDEX.get(normalize(place).removesuffix(" canada")) for place in (origin, destination)]
    if not a or not b:
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, [*a, *b])
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0088 * math.asin(math.sqrt(min(h, 1)))


def commute_fit(
    job: Facts, prefs: ProfilePreferencesSchema, posting: ManualJob | None
) -> dict | None:
    if not prefs.hometown or not prefs.commute_radius or job.work_mode == "remote":
        return None
    unit = prefs.commute_unit
    distances = (
        distance(prefs.hometown, " ".join(filter(None, office_place(site)))) for site in sites(job)
    )
    km = min((d for d in distances if d is not None), default=None)
    estimate = getattr(posting, "commute_" + unit, None)
    source = "manual" if estimate is not None else "unknown"
    if estimate is None and km is not None:
        # Approximate roads as 25% longer, averaging 60 km/h plus 5 minutes.
        source = "straight_line" if unit == "km" else "rough_drive"
        estimate = round(km, 1) if unit == "km" else round(5 + 1.25 * km)
    credit = (
        None if estimate is None else prefs.commute_radius / max(estimate, prefs.commute_radius)
    )
    return {
        "from": prefs.hometown,
        "estimate": estimate,
        "unit": unit,
        "source": source,
        "straight_line_km": round(km, 1) if km is not None else None,
        "target": prefs.commute_radius,
        "credit": credit,
    }
