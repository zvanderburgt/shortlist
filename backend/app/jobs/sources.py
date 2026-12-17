"""Public board catalog, source preferences and local-time scheduling."""

import json
import re
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Schedule(BaseModel):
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
        return target.astimezone(UTC)


Source = Literal[
    "Greenhouse",
    "Lever",
    "Ashby",
    "Workable",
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
        slug = parts.path.split("/")[1] if parts.path.startswith("/") else ""
        if (
            parts.scheme != "https"
            or host not in HOSTS
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}", slug)
        ):
            raise ValueError(
                "Use a public HTTPS board from Greenhouse, Lever, Ashby or Workable."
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


class Sources(BaseModel):
    preferences: Preferences
    catalog: list[Board]
    hosts: dict[str, Source]


catalog_path = Path(__file__).resolve().parent / "employers.json"
CATALOG = [
    Board.model_validate(row) for row in json.loads(catalog_path.read_text(encoding="utf-8"))
]
