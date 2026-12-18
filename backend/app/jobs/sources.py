"""Public board catalog, source preferences and local-time scheduling."""

import json
import re
from datetime import UTC, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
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
}
HOST_ALIASES = {
    "boards.greenhouse.io": "job-boards.greenhouse.io",
    "boards.eu.greenhouse.io": "job-boards.eu.greenhouse.io",
}


class Board(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(max_length=2048)

    @field_validator("url")
    @classmethod
    def board_root(cls, value: str) -> str:
        parts = urlsplit(value)
        host = HOST_ALIASES.get(parts.netloc.lower(), parts.netloc.lower())
        if parts.scheme == "https" and HOSTS.get(host) == "Dayforce":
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
        slug = parts.path.split("/")[1] if parts.path.startswith("/") else ""
        if (
            parts.scheme != "https"
            or host not in HOSTS
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}", slug)
        ):
            raise ValueError(
                "Use a public HTTPS board from Greenhouse, Lever, Ashby, Workable or Dayforce."
            )
        return f"https://{host}/{slug}"


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(default=0, ge=0)
    disabled: list[Source] = Field(default_factory=list, max_length=10)
    followed: list[Board] = Field(default_factory=list, max_length=500)
    followed_only: bool = False
    schedule: Schedule = Field(default_factory=Schedule)

    @model_validator(mode="after")
    def unique_boards(self):
        if len({b.url for b in self.followed}) != len(self.followed):
            raise ValueError("You already follow this board.")
        return self


class SourceSettings(Preferences):
    # Stored separately from the legacy preferences JSON so every override has a cursor.
    overrides: dict[str, Schedule] = Field(default_factory=dict, max_length=1000)


class Sources(BaseModel):
    preferences: SourceSettings
    catalog: list[Board]
    hosts: dict[str, Source]


catalog_path = Path(__file__).resolve().parent / "employers.json"
CATALOG = [
    Board.model_validate(row) for row in json.loads(catalog_path.read_text(encoding="utf-8"))
]
