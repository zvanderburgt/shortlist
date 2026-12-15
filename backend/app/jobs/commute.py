"""City-centre estimates using an offline GeoNames Canada subset (see README)."""

import json
import math
import re
import unicodedata
from pathlib import Path

from app.jobs.schemas import ExtractedJob, ManualJob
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
    job: ExtractedJob, prefs: ProfilePreferencesSchema, posting: ManualJob | None
) -> dict | None:
    if not prefs.hometown or not prefs.commute_radius or job.work_mode == "remote":
        return None
    unit = prefs.commute_unit
    km = distance(prefs.hometown, job.location or "")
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
