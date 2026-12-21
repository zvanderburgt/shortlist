"""Public board catalog, source preferences and local-time scheduling."""

import json
import re
from datetime import UTC, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def posted_date(value):
    try:
        if type(value) in (int, float):  # Lever createdAt is epoch milliseconds.
            stamp = datetime.fromtimestamp(value / 1000, UTC)
        elif isinstance(value, str):
            try:
                stamp = datetime.fromisoformat(value)
            except ValueError:
                stamp = parsedate_to_datetime(value)
        else:
            return None
        return (stamp.astimezone(UTC) if stamp.tzinfo else stamp).date()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def salary_fields(low, high, currency, period, *, cents=False):
    def amount(value):
        if isinstance(value, str) and re.fullmatch(r"[0-9]{1,12}", value):
            value = int(value)
        if type(value) not in (int, float):
            return None
        if cents:
            value = value // 100 if value % 100 == 0 else None
        if value is not None and 0 <= value <= 2147483647 and value == int(value):
            return int(value)
        return None

    low, high = amount(low), amount(high)
    if (low is None and high is None) or (None not in (low, high) and low > high):
        return {}
    currency = str(currency).strip().upper()
    unit = str(period).strip().lower().removeprefix("1 ").removeprefix("per ")
    unit = {
        "annual": "year",
        "annually": "year",
        "yearly": "year",
        "monthly": "month",
        "weekly": "week",
        "daily": "day",
        "hourly": "hour",
    }.get(unit, unit)
    return dict(
        salary_min=low,
        salary_max=high,
        salary_currency=currency if re.fullmatch("[A-Z]{3}", currency) else None,
        salary_period=unit if unit in {"year", "month", "week", "day", "hour"} else None,
    )


class BoardError(Exception):
    """Only fixed, safe reason codes are exposed in run history."""


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    recurrence: Literal["daily", "weekdays"] = "daily"
    enabled: bool = False
    at: str = Field(default="02:30", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    timezone: str = Field(default="America/Toronto", max_length=100)

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Select a valid IANA time zone.") from None
        return value

    def next_after(self, now: datetime) -> datetime | None:
        if not self.enabled:
            return None
        zone = ZoneInfo(self.timezone)
        day = now.astimezone(zone).date()
        # fold=0 selects the first repeated hour. A missing spring time rolls
        # forward by the DST gap (02:30 becomes 03:30 in Toronto).
        target = datetime.combine(day, time.fromisoformat(self.at), zone)
        if target.astimezone(UTC) <= now:
            target += timedelta(days=1)
        while self.recurrence == "weekdays" and target.weekday() >= 5:
            target += timedelta(days=1)
        return target.astimezone(UTC)


Source = Literal[
    "Greenhouse",
    "Lever",
    "Ashby",
    "Workable",
    "Dayforce",
    "Workday",
    "Recruitee",
    "Pinpoint",
    "Google Jobs",
    "We Work Remotely",
    "Remotive",
    "Himalayas",
]
HOSTS: dict[str, Source] = {
    "job-boards.greenhouse.io": "Greenhouse",
    "job-boards.eu.greenhouse.io": "Greenhouse",
    "jobs.lever.co": "Lever",
    "jobs.eu.lever.co": "Lever",
    "jobs.ashbyhq.com": "Ashby",
    "apply.workable.com": "Workable",
    "jobs.dayforcehcm.com": "Dayforce",
    ".myworkdayjobs.com": "Workday",
    ".recruitee.com": "Recruitee",
    ".pinpointhq.com": "Pinpoint",
}
HOST_ALIASES = {
    "boards.greenhouse.io": "job-boards.greenhouse.io",
    "boards.eu.greenhouse.io": "job-boards.eu.greenhouse.io",
}
FEED_HOSTS: dict[str, Source] = {
    "weworkremotely.com": "We Work Remotely",
    "remotive.com": "Remotive",
    "himalayas.app": "Himalayas",
}
SEARCH_HOST = "jsearch.p.rapidapi.com"
WORKDAY_HOST = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.wd[0-9]{1,3}\.myworkdayjobs\.com$"
)
TENANT_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
TENANT_SUFFIXES: dict[str, Source] = {
    ".recruitee.com": "Recruitee",
    ".pinpointhq.com": "Pinpoint",
}
RESERVED_TENANTS = {
    "www",
    "api",
    "app",
    "docs",
    "developers",
    "support",
    "help",
    "status",
    "mail",
    "cdn",
    "static",
}


def source_of(host: str | None) -> Source | None:
    if not host:
        return None
    name = HOST_ALIASES.get(host.lower(), host.lower())
    if not name.startswith(".") and name in HOSTS:
        return HOSTS[name]
    if name in FEED_HOSTS:
        return FEED_HOSTS[name]
    if name == SEARCH_HOST:
        return "Google Jobs"
    if WORKDAY_HOST.fullmatch(name):
        return "Workday"
    for suffix, provider in TENANT_SUFFIXES.items():
        if name.endswith(suffix):
            label = name[: -len(suffix)]
            if TENANT_LABEL.fullmatch(label) and label not in RESERVED_TENANTS:
                return provider
    return None


def source_for_url(url: str) -> Source | None:
    return source_of(urlsplit(url).hostname)


class Board(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(max_length=2048)

    @field_validator("url")
    @classmethod
    def board_root(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme != "https" or parts.username or parts.password:
            raise ValueError(
                "Use a public HTTPS board from Greenhouse, Lever, Ashby, Workable, "
                "Dayforce, Workday, Recruitee or Pinpoint."
            )
        try:
            port = parts.port
        except ValueError:
            raise ValueError("Invalid board port.") from None
        if port not in (None, 443):
            raise ValueError("Use the standard HTTPS port for board links.")
        raw_host = (parts.hostname or "").lower()
        host = HOST_ALIASES.get(raw_host, raw_host)
        provider = source_of(host)
        if provider == "Dayforce":
            match = re.fullmatch(
                r"/([A-Za-z]{2}-[A-Za-z]{2})/([A-Za-z0-9_-]{1,120})/([A-Za-z0-9_-]{1,120})"
                r"(?:/jobs/[0-9]{1,160})?/?",
                parts.path,
            )
            if not match:
                raise ValueError("Use a Dayforce board or posting URL including the culture.")
            culture, namespace, code = match.groups()
            root = f"https://{host}/{culture[:2].lower()}-{culture[3:].upper()}/{namespace}/{code}"
            if len(root) > 220:
                raise ValueError("Dayforce board address too long.")
            return root
        if provider == "Workday":
            if "%" in parts.path:
                raise ValueError("Use a clean Workday board or posting URL.")
            segments = [s for s in parts.path.split("/") if s]
            if any(s in {".", ".."} for s in segments):
                raise ValueError("Use a clean Workday board or posting URL.")
            if segments and re.fullmatch(r"[A-Za-z]{2}[-_][A-Za-z]{2}", segments[0]):
                segments = segments[1:]
            if not segments or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", segments[0]):
                raise ValueError("Use a Workday board URL including the career site path.")
            site = segments[0]
            rest = segments[1:]
            if rest and rest[0] not in {"job", "details"}:
                raise ValueError("Use a Workday board or job posting URL.")
            query_val = ""
            for key, val in parse_qsl(parts.query, keep_blank_values=False):
                if key == "q":
                    query_val = " ".join(val.split())
                    break
            if query_val:
                if len(query_val) > 100 or not query_val.isprintable():
                    raise ValueError("Workday search query must be printable and up to 100 chars.")
                root = f"https://{host}/{site}?{urlencode({'q': query_val})}"
            else:
                root = f"https://{host}/{site}"
            if len(root) > 220:
                raise ValueError("Workday board address too long.")
            return root
        if provider == "Recruitee":
            if "%" in parts.path:
                raise ValueError("Use a clean Recruitee board or posting URL.")
            segments = [s for s in parts.path.split("/") if s]
            if any(s in {".", ".."} for s in segments) or (
                segments and segments[0] not in {"o", "jobs"}
            ):
                raise ValueError("Use a Recruitee board or offer URL.")
            root = f"https://{host}"
            if len(root) > 220:
                raise ValueError("Recruitee board address too long.")
            return root
        if provider == "Pinpoint":
            if "%" in parts.path:
                raise ValueError("Use a clean Pinpoint board or posting URL.")
            segments = [s for s in parts.path.split("/") if s]
            if any(s in {".", ".."} for s in segments):
                raise ValueError("Use a Pinpoint board or posting URL.")
            if segments and segments[0] not in {"postings", "postings.json"}:
                if not (
                    len(segments) >= 2
                    and re.fullmatch(r"[A-Za-z]{2}(?:-[A-Za-z]{2})?", segments[0])
                    and segments[1] == "postings"
                ):
                    raise ValueError("Use a Pinpoint board or posting URL.")
            root = f"https://{host}"
            if len(root) > 220:
                raise ValueError("Pinpoint board address too long.")
            return root
        slug = parts.path.split("/")[1] if parts.path.startswith("/") else ""
        if (
            host.startswith(".")
            or host not in HOSTS
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}", slug)
        ):
            raise ValueError(
                "Use a public HTTPS board from Greenhouse, Lever, Ashby, Workable, "
                "Dayforce, Workday, Recruitee or Pinpoint."
            )
        return f"https://{host}/{slug}"


class SavedSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=100)
    country: str = Field(default="ca", pattern=r"^[a-z]{2}$")

    @field_validator("country", mode="before")
    @classmethod
    def lower_country(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("query")
    @classmethod
    def clean_query(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned or not cleaned.isprintable():
            raise ValueError("Use a single-line search query.")
        return cleaned

    @property
    def url(self) -> str:
        params = urlencode(
            {
                "query": self.query,
                "country": self.country,
                "date_posted": "week",
                "num_pages": "1",
            }
        )
        return f"https://{SEARCH_HOST}/search?{params}"

    @property
    def name(self) -> str:
        return f"{self.query} ({self.country.upper()})"

    @model_validator(mode="after")
    def bounded_url(self):
        if len(self.url) > 220:
            raise ValueError("Search query is too long.")
        return self


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(default=0, ge=0)
    disabled: list[Source] = Field(default_factory=list, max_length=20)
    followed: list[Board] = Field(default_factory=list, max_length=500)
    searches: list[SavedSearch] = Field(default_factory=list, max_length=5)
    followed_only: bool = False
    schedule: Schedule = Field(default_factory=Schedule)

    @model_validator(mode="after")
    def unique_boards(self):
        if len({b.url for b in self.followed}) != len(self.followed):
            raise ValueError("You already follow this board.")
        if len({s.url for s in self.searches}) != len(self.searches):
            raise ValueError("You already saved this search.")
        return self


class SourceSettings(Preferences):
    # Stored separately from the legacy preferences JSON so every override has a cursor.
    overrides: dict[str, Schedule] = Field(default_factory=dict, max_length=1000)


class SourceTarget(BaseModel):
    url: str
    name: str
    origin: Literal["catalog", "followed", "feed", "search"]
    reason: Literal["disabled", "followed_only", "remote_off", "needs_key"] | None


class SourceScope(BaseModel):
    targets: list[SourceTarget]


class TargetProfile(BaseModel):
    target_roles: list[str] = Field(default_factory=list)
    target_locations: list[str] = Field(default_factory=list)
    hometown: str | None = None
    work_modes: list[str] = Field(default_factory=lambda: ["remote", "hybrid"])
    canada_remote_ok: bool = True
    commute_radius: float | None = None
    commute_unit: Literal["km", "minutes"] = "minutes"


class Sources(BaseModel):
    preferences: SourceSettings
    scope: SourceScope
    target_profile: TargetProfile
    catalog: list[Board]
    hosts: dict[str, Source]
    search_key: bool = False


catalog_path = Path(__file__).resolve().parent / "employers.json"
CATALOG = [
    Board.model_validate(row) for row in json.loads(catalog_path.read_text(encoding="utf-8"))
]

# These boards are available in the finder but never joined to scheduled discovery
# until the user follows them. CATALOG, by contrast, runs by default.
OPTIONAL_BOARDS = [
    Board(name=name, url=f"https://job-boards.greenhouse.io/{slug}")
    for name, slug in [
        ("Block", "block"),
        ("Brex", "brex"),
        ("Cloudflare", "cloudflare"),
        ("Discord", "discord"),
        ("DoorDash Canada", "doordashcanada"),
        ("Dropbox", "dropbox"),
        ("Duolingo", "duolingo"),
        ("Elastic", "elastic"),
        ("Figma", "figma"),
        ("Geotab", "geotab"),
        ("Hootsuite", "hootsuite"),
        ("Lyft", "lyft"),
        ("Pinterest", "pinterest"),
        ("Reddit", "reddit"),
        ("Robinhood", "robinhood"),
        ("Twilio", "twilio"),
    ]
]
