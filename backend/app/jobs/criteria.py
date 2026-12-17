"""Versioned local rules. Only these fields can be saved in a reusable preset."""

import re
import unicodedata
import uuid
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from pydantic_core import SchemaError, SchemaValidator, core_schema


def name_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def visible(value: str) -> str:
    if not value.isprintable() or not name_key(value):
        raise ValueError("Use a visible name on a single line.")
    return value


@lru_cache(maxsize=256)
def compile_pattern(pattern: str) -> SchemaValidator:
    # Pydantic's Rust engine searches in linear time and rejects backreferences
    # and lookaround. Bound counted repetition to limit compiled program size.
    repeats = re.findall(r"\{(\d+)(?:,(\d*))?\}", pattern)
    if len(repeats) > 1 or any(int(n) > 80 for pair in repeats for n in pair if n):
        raise ValueError("Use at most one counted repetition with bounds up to 80.")
    try:
        return SchemaValidator(
            core_schema.str_schema(pattern="(?i)" + pattern, regex_engine="rust-regex")
        )
    except SchemaError:
        raise ValueError("Invalid or unsupported regular expression.") from None


def valid_pattern(value: str) -> str:
    if not value.isprintable() or compile_pattern(value).isinstance_python(""):
        raise ValueError("Use a single-line pattern that does not match empty text.")
    return value


Name = Annotated[str, Field(min_length=1, max_length=80), AfterValidator(visible)]
Pattern = Annotated[str, Field(min_length=1, max_length=320), AfterValidator(valid_pattern)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NamedPattern(StrictModel):
    name: Name
    pattern: Pattern


class Criteria(StrictModel):
    version: Literal[1] = 1
    title_include: list[Pattern] = Field(default_factory=list, max_length=32)
    title_exclude: list[Pattern] = Field(default_factory=list, max_length=32)
    level_reject: list[Pattern] = Field(default_factory=list, max_length=16)
    level_bands: list[Pattern] = Field(default_factory=list, max_length=16)
    requirements: list[NamedPattern] = Field(default_factory=list, max_length=16)
    allow_cities: list[Name] = Field(default_factory=list, max_length=100)
    core: list[NamedPattern] = Field(min_length=1, max_length=32)
    adjacent: list[NamedPattern] = Field(default_factory=list, max_length=48)
    gaps: list[NamedPattern] = Field(default_factory=list, max_length=48)
    match_min_core_hits: int = Field(default=4, strict=True, ge=2, le=32)
    match_min_score: int = Field(default=55, strict=True, ge=0, le=100)

    @model_validator(mode="after")
    def consistent(self):
        if self.match_min_core_hits > len(self.core):
            raise ValueError("Minimum core hits must fit the number of core skills.")
        for label, rules in (
            ("core and adjacent skills", self.core + self.adjacent),
            ("requirements", self.requirements),
            ("gaps", self.gaps),
        ):
            if len({name_key(r.name) for r in rules}) != len(rules):
                raise ValueError(f"Use distinct names for {label}.")
            if len({r.pattern for r in rules}) != len(rules):
                raise ValueError(f"Use distinct patterns for {label}.")
        if len({name_key(c) for c in self.allow_cities}) != len(self.allow_cities):
            raise ValueError("Remove duplicate cities.")
        return self


class PresetWrite(StrictModel):
    name: Name
    criteria: Criteria


class PresetUpdate(PresetWrite):
    revision: int = Field(strict=True, ge=1)


class PresetView(PresetUpdate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


def named(patterns: dict[str, str]) -> list[NamedPattern]:
    return [NamedPattern(name=name, pattern=pattern) for name, pattern in patterns.items()]


SOFTWARE = Criteria(
    title_include=[
        r"\b(software|developer|engineer|programmer|api|integration)\b",
        r"\b(full[- ]?stack|front[- ]?end|back[- ]?end)\b",
    ],
    title_exclude=[
        r"\b(intern|internship|co[- ]?op|student|qa|sdet|test automation)\b",
        r"\b(manager|director|architect|analyst|consultant|specialist|designer|support)\b",
        r"\b(firmware|embedded|hardware|devops|sre|sales|marketing|recruiter)\b",
        r"\b(network|security|data|machine learning|ml) engineer\b",
    ],
    level_reject=[r"\b(senior|sr|lead|principal|staff|advanced|iii|iv|distinguished|expert)\b"],
    level_bands=[r"\b(junior|intermediate|mid[- ]level)\s*(to|or|/|[-–—])\s*(senior|sr)\b"],
    requirements=named(
        {
            "Security clearance required": (
                r"\b(protected b( clearance)?|security clearance) (is )?(required|mandatory)\b"
                r"|\bmust (hold|have|possess|obtain) (a )?(valid )?"
                r"(protected b|security clearance)\b"
            ),
            "Bilingual French required": (
                r"\b(bilingual( in)? (english and french|french and english|french|en/fr)"
                r"|french( and english)?|english and french) (is |are )?(mandatory|required)\b"
                r"|\bmust (speak|be fluent in) french\b"
            ),
        }
    ),
    core=named(
        {
            "C#": r"\bc#|\bcsharp\b",
            ".NET": r"\.net\b|\bdotnet\b",
            "ASP.NET Core": r"\basp[. ]net\b",
            "REST API": r"\b(rest(ful)? api|api design|web api|microservices? api)",
            "React": r"\breact\b",
            "TypeScript": r"\btypescript\b",
            "SQL Server": r"\b(sql server|t-sql|azure sql)\b",
            "Azure": r"\bazure\b",
        }
    ),
    adjacent=named(
        {
            "Angular": r"\bangular\b",
            "Blazor": r"\bblazor\b",
            "EF Core": r"\b(entity framework|ef core)\b",
            "Docker": r"\bdocker\b",
            "Kubernetes": r"\b(kubernetes|k8s|aks|eks)\b",
            "CI/CD": r"\b(ci/cd|continuous integration|continuous delivery)\b",
            "GitHub Actions": r"\bgithub actions\b",
            "Azure DevOps": r"\bazure devops\b",
            "AI and LLMs": r"\b(openai|llms?|large language models?|generative ai|agentic)\b",
            "OpenAPI": r"\b(openapi|swagger)\b",
            "SignalR": r"\b(signalr|websockets?)\b",
            "Python": r"\bpython\b",
            "Messaging": r"\b(rabbitmq|service bus|kafka|event[- ]driven)\b",
            "Infrastructure as code": r"\b(bicep|terraform|arm templates?)\b",
            "Observability": (
                r"\b(serilog|application insights|observability|opentelemetry|logging)\b"
            ),
            "Testing": r"\b(unit test|automated test|integration test|test automation)",
            "Frontend UI": r"\b(css|html5?|svg|accessibility|wcag)\b",
        }
    ),
    gaps=named(
        {
            "Python services": r"\b(fastapi|django|flask|python services?)\b",
            "AWS": r"\b(aws|amazon web services|ec2|s3|fargate)\b",
            "Go": r"\b(golang|go language)\b",
            "Kotlin": r"\bkotlin\b",
            "Kubernetes": r"\b(kubernetes|k8s|eks|aks|gke)\b",
            "PostgreSQL / PostGIS": r"\b(postgres(ql)?|postgis)\b",
            "Redis / caching": r"\b(redis|memcached?)\b",
            "Kafka / event streaming": r"\b(kafka|event streaming|event sourcing)\b",
            "GraphQL": r"\bgraphql\b",
            "Terraform": r"\bterraform\b",
            "Accessibility / i18n": r"\b(wcag|i18n|internationalization)\b",
            "Mobile": r"\b(react native|flutter|swift)\b",
            "ML / optimization": (
                r"\b(machine learning|optimization algorithm|operations research)\b"
            ),
            "Blazor Server": r"\bblazor server\b",
        }
    ),
)
