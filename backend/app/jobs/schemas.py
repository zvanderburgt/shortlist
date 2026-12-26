"""Manual postings and the independent structured extraction contract."""

import hashlib
import html
import json
import unicodedata
import uuid
from datetime import date, datetime
from typing import Annotated, Literal, get_args
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    OnErrorOmit,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.resume.schemas import Seniority


def plain(value: str) -> str:
    value = unicodedata.normalize("NFKC", html.unescape(value))
    text = value
    if "<" in value:
        soup = BeautifulSoup(value, "html.parser")
        for tag in soup(["script", "style", "template", "noscript", "iframe", "svg", "head"]):
            tag.decompose()
        text = soup.get_text(" ")
    return " ".join(
        "".join(" " if unicodedata.category(c).startswith("C") else c for c in text).split()
    )


Salary = Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)]


class Facts(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    location: str | None = Field(None, min_length=1, max_length=255)
    locations: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(
        default_factory=list, max_length=100
    )
    salary_min: Salary | None = None
    salary_max: Salary | None = None
    salary_currency: str | None = Field(None, min_length=1, max_length=16)
    salary_period: str | None = Field(None, min_length=1, max_length=32)
    seniority: Seniority | None = None
    work_mode: Literal["remote", "onsite", "hybrid"] | None = None
    canada_eligible: bool | None = Field(None, strict=True)
    posted_at: date | None = None

    @model_validator(mode="after")
    def salary_range(self):
        if self.salary_min is not None and self.salary_max is not None:
            if self.salary_min > self.salary_max:
                raise ValueError("Invalid salary range")
        return self

    @field_validator("locations")
    @classmethod
    def clean_locations(cls, values):
        return [place for value in values if (place := cls.clean_location(value))]

    @field_validator("location")
    @classmethod
    def clean_location(cls, value):
        if not value:
            return None
        cleaned = plain(value)
        if len(cleaned) > 255:
            raise ValueError("Location too long")
        return cleaned or None


def canonical_url(url: HttpUrl) -> str:
    parts = urlsplit(str(url))
    query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_")
        and k.lower() not in {"gclid", "fbclid", "ref", "gh_src"}
    )
    key = urlunsplit(
        parts._replace(fragment="", query=urlencode(query), path=parts.path.rstrip("/"))
    )
    return key


class ManualJob(Facts):
    # Private, one-way estimates. Never included in the extraction schema.
    commute_minutes: float | None = Field(default=None, ge=0, le=10000)
    commute_km: float | None = Field(default=None, ge=0, le=10000)
    title: str = Field(min_length=1, max_length=300)
    company: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=50000)
    url: HttpUrl | None = None

    @field_validator("title", "company", "description")
    @classmethod
    def sanitize(cls, value: str, info: ValidationInfo) -> str:
        cleaned = plain(value)
        limits = {"title": 300, "company": 255, "description": 50000}
        if info.field_name == "company" and len(cleaned.casefold()) > 255:
            raise ValueError("Company too long")
        if not cleaned or len(cleaned) > limits[info.field_name]:
            raise ValueError("Expected visible job text")
        return cleaned

    @field_validator("url")
    @classmethod
    def reference_only(cls, value):
        if value and (value.username or value.password):
            raise ValueError("Exclude credentials from job links")
        return value

    def identity(self) -> str:
        if self.url:
            key = canonical_url(self.url)
        else:
            key = json.dumps(
                [self.title, self.company, self.description, self.location], ensure_ascii=False
            ).casefold()
        return hashlib.sha256(key.encode()).hexdigest()


class SourcePosting(ManualJob):
    description_blocks: str | None = Field(default=None, exclude=True)

    @model_validator(mode="before")
    @classmethod
    def retain_structure(cls, data):
        if not isinstance(data, dict) or not isinstance(data.get("description"), str):
            return data
        value = unicodedata.normalize("NFKC", html.unescape(data["description"]))
        if "<" in value:
            soup = BeautifulSoup(value, "html.parser")
            for tag in soup(["script", "style", "template", "noscript", "iframe", "svg", "head"]):
                tag.decompose()
            for tag in soup(["p", "li", "br", "h1", "h2", "h3", "h4", "div", "section", "tr"]):
                tag.insert_before("\n")
                tag.insert_after("\n")
            value = soup.get_text(" ")
        value = "".join(
            " " if c != "\n" and unicodedata.category(c).startswith("C") else c for c in value
        )
        blocks = "\n".join(" ".join(line.split()) for line in value.splitlines() if line.strip())
        return dict(data, description_blocks=blocks if "\n" in blocks else None)

    # Keep provider-only fields out of the manual scoring request.
    expires_at: datetime | None = Field(default=None, exclude=True)
    source_metadata: dict = Field(default_factory=dict, exclude=True)


Skill = Annotated[str, Field(min_length=1, max_length=100)]


class Duty(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    quote: str = Field(min_length=1, max_length=240)
    priority: Literal["required", "preferred"]


class ExtractedJob(Facts):
    required_skills: list[Skill] = Field(max_length=100)
    preferred_skills: list[Skill] = Field(max_length=100)
    role_family: str | None = Field(max_length=150)
    duties: list[OnErrorOmit[Duty]] = Field(default_factory=list, max_length=16)

    @field_validator("duties", mode="before")
    @classmethod
    def optional_hints(cls, value):
        # Bad optional hints must never trigger a repair call or lose scored facts.
        return value[:16] if isinstance(value, list) else []

    @model_validator(mode="after")
    def validate_facts(self):
        for term in [*self.required_skills, *self.preferred_skills, self.role_family or "unknown"]:
            if plain(term) != term:
                raise ValueError("Expected plain text")
        return self


class ManualSubmission(ManualJob):
    confirmation: str | None = Field(None, max_length=262144, exclude=True)


class ScoringWarning(BaseModel):
    warnings: list[str]
    confirmation: str
    stage: Literal["preflight", "extracted"]


class ScoreView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    profile_version: int
    passed_hard_rules: bool
    filter_reason: str | None
    baseline_score: float | None
    final_score: float | None
    breakdown_json: dict
    scored_at: datetime


class Dismissal(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    note: str = Field(default="", max_length=500)
    lower: Literal["title", "company"] | None = None
    reason: (
        Literal[
            "role",
            "seniority",
            "skills",
            "compensation",
            "commute",
            "work_mode",
            "management",
            "industry",
            "timing",
            "other",
        ]
        | None
    ) = Field(default=None, exclude_if=lambda value: value is None)


Milestone = Literal["applied", "screen", "interview", "offer", "accepted", "rejected", "withdrawn"]


class NextAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=120)
    due: date
    note: str = Field(default="", max_length=1000)


class OutcomeUpdate(BaseModel):
    """Replace the timeline read by the editor. Omitting a date clears it."""

    model_config = ConfigDict(extra="forbid")
    original: dict[Milestone, date]
    outcomes: dict[Milestone, date]
    timezone: str = Field(default="UTC", max_length=100)
    tracking_revision: int | None = Field(default=None, ge=0)
    submitted_variant_id: uuid.UUID | None = None
    external_resume: bool = False
    next_action: NextAction | None = None

    @model_validator(mode="after")
    def chronological(self):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            zone = ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Select a valid IANA time zone.") from None
        dates = self.outcomes
        if self.model_fields_set & {"next_action", "submitted_variant_id", "external_resume"}:
            if self.tracking_revision is None:
                raise ValueError("Include the last saved revision to change application details.")
        if self.external_resume and self.submitted_variant_id:
            raise ValueError("Choose either a saved résumé or an external one.")
        if (self.external_resume or self.submitted_variant_id) and "applied" not in dates:
            raise ValueError("Enter the application date to record the submitted résumé.")
        if len(dates.keys() & {"accepted", "rejected", "withdrawn"}) > 1:
            raise ValueError("Choose only one final outcome.")
        ordered = [dates[k] for k in get_args(Milestone) if k in dates]
        today = datetime.now(zone).date()
        if any(d > today for d in ordered):
            raise ValueError("Record only milestones that have already happened.")
        if ordered != sorted(ordered):
            raise ValueError("Check the order of the application dates.")
        return self


class ApplicationUpdate(BaseModel):
    state: Literal["in_progress", "completed", "dismissed"]
    dismissal: Dismissal | None = None


class JobView(BaseModel):
    outcomes: dict[Milestone, date] = Field(default_factory=dict)
    tracking_revision: int
    submitted_variant_id: uuid.UUID | None
    submitted_version: int | None
    external_resume: bool
    next_action: NextAction | None
    activity_at: datetime
    application_state: Literal["in_progress", "completed", "dismissed"]
    dismissal: Dismissal | None
    package_built: bool = False
    id: uuid.UUID
    title: str
    company: str
    source_url: str | None
    location_raw: str | None
    work_mode: str | None
    score: ScoreView


class JobPage(BaseModel):
    items: list[JobView]
    total: int
    in_progress: int


class JobDetail(JobView):
    description_plain: str
    extracted_json: dict
