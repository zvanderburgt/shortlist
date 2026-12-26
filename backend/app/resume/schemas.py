"""Pydantic v2 schemas for resume intake, claims, candidate profiles, and LLM usage ops."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from app.jobs.criteria import Criteria

ClaimCategory = Literal["role", "project", "skill", "education", "metric"]


class ContactHeaderSchema(BaseModel):
    """Local-only contact header extracted from pasted resume text (never sent to LLMs)."""

    full_name: str | None = None
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    postal_codes: list[str] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)

    @classmethod
    def approved(cls, header):
        return bool(
            header
            and header.get("approved_for_export")
            and any(cls.model_validate(header).model_dump().values())
        )

    @classmethod
    def available(cls, doc):
        return cls.approved(doc.contact_header_json) and bool(
            doc.confirmed_at
            or doc.contact_header_json.get("local_export_revision") == doc.redacted_sha256
        )

    @field_validator("full_name")
    @classmethod
    def normalize_name(cls, value):
        return (value or "").strip() or None

    @field_validator("emails", "phones", "postal_codes", "urls")
    @classmethod
    def drop_blank_lines(cls, values):
        return [v.strip() for v in values if v.strip()]


class ScrubPreviewRequest(BaseModel):
    """Request body for POST /api/intake/scrub-preview."""

    raw_text: str = Field(min_length=1, max_length=200_000)
    full_name: str | None = Field(default=None, max_length=200)
    filename: str = Field(default="pasted-resume.txt", min_length=1, max_length=255)

    @field_validator("raw_text")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("raw_text cannot be empty or whitespace-only")
        return value


class ScrubPreviewResponse(BaseModel):
    """Response returned by POST /api/intake/scrub-preview and document detail reads."""

    source_doc_id: uuid.UUID
    filename: str
    raw_sha256: str
    redacted_text: str
    redacted_sha256: str
    contact_header: ContactHeaderSchema
    has_contact: bool = False
    redaction_counts: dict[str, int]
    intake_lines: dict[str, list[int]] = Field(default_factory=dict)
    warnings: list[str]
    confirmed_at: datetime | None = None
    uploaded_at: datetime


class SourceDocumentSummary(BaseModel):
    """Lightweight summary for listing user source documents (never exposes raw_text)."""

    source_doc_id: uuid.UUID
    filename: str
    mime_type: str
    has_contact: bool = False
    redacted_sha256: str
    confirmed_at: datetime | None
    uploaded_at: datetime


class UpdateRedactionRequest(BaseModel):
    """Request body for PATCH /api/intake/documents/{source_doc_id}/redaction."""

    redacted_text: str = Field(min_length=1, max_length=200_000)
    contact_header: ContactHeaderSchema | None = None
    approve_contact: bool = False

    @field_validator("redacted_text")
    @classmethod
    def reject_blank_redacted_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("redacted_text cannot be empty or whitespace-only")
        return value


class ConfirmRedactionRequest(BaseModel):
    """Explicit user confirmation of the reviewed redacted text prior to any LLM call."""

    redacted_sha256: str = Field(min_length=64, max_length=64)
    confirm_redaction_reviewed: bool


class ConfirmRedactionResponse(BaseModel):
    """Confirmation state for a source document."""

    source_doc_id: uuid.UUID
    redacted_sha256: str
    confirmed_at: datetime


class ExtractClaimsRequest(BaseModel):
    """Request body for POST /api/intake/extract-claims."""

    source_doc_id: uuid.UUID
    redacted_sha256: str = Field(min_length=64, max_length=64)
    confirm_redaction_reviewed: bool
    replace_unverified_from_source: bool = False


ClaimKind = Literal["heading", "bullet", "stack"]


class ClaimMetadata(BaseModel):
    parent_id: str | None = Field(default=None, min_length=1, max_length=64)
    kind: ClaimKind | None = None
    provenance: Literal["document", "repository", "owner", "owner_correction"] | None = None
    as_of: date | None = None


class ExtractedClaimItem(BaseModel):
    """Single factual claim produced by the LLM structured extractor."""

    kind: ClaimKind | None = None
    parent_index: int | None = Field(default=None, ge=0)
    evidence: str | None = Field(default=None, min_length=1, max_length=4000)

    category: ClaimCategory
    employer_or_context: str = Field(min_length=1, max_length=255)
    date_range: str | None = Field(default=None, max_length=100)
    claim_text: str = Field(min_length=1, max_length=4000)

    @field_validator("employer_or_context", "claim_text")
    @classmethod
    def strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field cannot be blank")
        return cleaned

    @field_validator("date_range")
    @classmethod
    def strip_optional_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ExtractedClaimsPayload(BaseModel):
    """Structured JSON schema expected from the extract_claims LLM prompt."""

    claims: list[ExtractedClaimItem] = Field(default_factory=list, max_length=200)


class ClaimResponse(ClaimMetadata):
    """Serialized ProfileClaim returned by claim endpoints."""

    experience: dict | None = None

    model_config = ConfigDict(from_attributes=True)

    id: str
    original_text: str | None = None
    review_group: str | None = None
    review_key: str | None = None
    source_doc_id: uuid.UUID | None
    category: ClaimCategory
    employer_or_context: str
    date_range: str | None
    claim_text: str
    verified_by_user: bool
    created_at: datetime
    updated_at: datetime


class ClaimCreateRequest(ClaimMetadata):
    """Manual claim creation request for POST /api/claims."""

    category: ClaimCategory
    employer_or_context: str = Field(min_length=1, max_length=255)
    date_range: str | None = Field(default=None, max_length=100)
    claim_text: str = Field(min_length=1, max_length=4000)
    source_doc_id: uuid.UUID | None = None
    verified_by_user: bool = False

    @field_validator("employer_or_context", "claim_text")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field cannot be blank")
        return cleaned


class ClaimUpdateRequest(ClaimMetadata):
    """Partial update request for PATCH /api/claims/{claim_id}."""

    category: ClaimCategory | None = None
    employer_or_context: str | None = Field(default=None, min_length=1, max_length=255)
    date_range: str | None = Field(default=None, max_length=100)
    claim_text: str | None = Field(default=None, min_length=1, max_length=4000)
    verified_by_user: bool | None = None


class ClaimVerifyRequest(BaseModel):
    """Request body for POST /api/claims/{claim_id}/verify."""

    verified: bool = True
    attest: StrictBool = False
    updated_at: datetime | None = None


class ExperienceEntry(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    kind: Literal["job", "project"]
    title: str = Field(min_length=1, max_length=200)
    employer: str = Field(default="", max_length=200)
    date_range: str | None = Field(default=None, max_length=100)
    details: str = Field(min_length=1, max_length=100_000)

    @model_validator(mode="after")
    def validate_entry(self):
        if self.kind == "job" and not self.employer:
            raise ValueError("Enter an employer for this job.")
        if len(self.context) > 255:
            raise ValueError("Keep the combined employer and title under 256 characters.")
        if any(
            len(value.splitlines()) > 1
            for value in (self.title, self.employer, self.date_range or "")
        ):
            raise ValueError("Use a single line for each heading field.")
        return self

    @property
    def context(self) -> str:
        return f"{self.employer} — {self.title}" if self.employer else self.title


class ExperienceResult(BaseModel):
    document: SourceDocumentSummary
    claims: list[ClaimResponse]


class ClaimSelection(BaseModel):
    claim_ids: list[str] = Field(min_length=1, max_length=5000)
    updated_at: dict[str, datetime] | None = None


class ExperienceHeader(ClaimSelection):
    model_config = ConfigDict(str_strip_whitespace=True)
    heading_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=4000)
    employer_or_context: str = Field(min_length=1, max_length=255)
    date_range: str | None = Field(default=None, max_length=100)


class ClaimBulkVerifyRequest(ClaimSelection):
    verified: bool = True


class ClaimBulkVerifyResponse(BaseModel):
    """Response for POST /api/claims/verify-bulk."""

    updated_count: int
    claims: list[ClaimResponse]


class LlmUsageSummary(BaseModel):
    """Usage summary for a single logical LLM completion (including any repair)."""

    attempts: int
    repair_used: bool
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    latency_ms: int


class ExtractClaimsResponse(BaseModel):
    """Response for POST /api/intake/extract-claims."""

    source_doc_id: uuid.UUID
    prompt_version: str
    prompt_hash: str
    model_id: str
    claims: list[ClaimResponse]
    usage: LlmUsageSummary


Seniority = Literal["intern", "junior", "intermediate", "senior", "lead", "principal", "executive"]


class ProfilePreferencesSchema(BaseModel):
    """Structured Phase 1 job-search preferences stored in candidate_profiles.preferences_json."""

    model_config = ConfigDict(extra="allow")

    resume_sources: list[str] | None = None
    resume_contact: str | None = None
    criteria: Criteria | None = None
    target_roles: list[str] = Field(default_factory=list)
    min_seniority: Seniority | None = None
    max_seniority: Seniority | None = None
    blocked_terms: list[str] = Field(default_factory=list)
    target_locations: list[str] = Field(default_factory=list)
    canada_remote_ok: bool = True
    work_modes: list[Literal["remote", "hybrid", "onsite"]] = Field(
        default_factory=lambda: ["remote", "hybrid"]
    )
    hometown: str | None = Field(default=None, max_length=150)
    commute_radius: float | None = Field(default=None, gt=0, le=10000)
    commute_unit: Literal["km", "minutes"] = "minutes"
    min_salary_cad: int | None = Field(default=None, ge=0, le=2147483647)
    require_salary: bool = False
    target_salary_min_cad: int | None = Field(default=None, ge=0, le=2147483647)
    target_salary_max_cad: int | None = Field(default=None, ge=0, le=2147483647)
    desired_seniority: list[Seniority] = Field(default_factory=list)
    preferred_work_modes: list[Literal["remote", "hybrid", "onsite"]] = Field(default_factory=list)
    avoid_roles: list[str] = Field(default_factory=list)
    work_context: str = Field(default="", max_length=2000)

    @field_validator(
        "min_salary_cad", "target_salary_min_cad", "target_salary_max_cad", mode="before"
    )
    @classmethod
    def salary(cls, value):
        if value is None or isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, str):
            if not value.strip():
                return None
            match = re.fullmatch(
                r"\s*(?:CAD\s*)?\$?\s*(\d{1,10}|\d{1,3}(?:,\d{3}){1,3})(\.\d{1,3})?\s*([kK]?)\s*",
                value,
                re.I,
            )
            if match:
                amount = Decimal(match[1].replace(",", "") + (match[2] or "")) * (
                    1000 if match[3] else 1
                )
                if amount == amount.to_integral_value():
                    return int(amount)
        raise ValueError("Enter whole CAD dollars, e.g. 85,000 or 85.5K")

    dealbreakers: list[str] = Field(default_factory=list)
    blocked_companies: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def ordered_bounds(self):
        low, high = self.target_salary_min_cad, self.target_salary_max_cad
        if low is not None and high is not None and low > high:
            raise ValueError("Minimum target salary exceeds maximum target salary")
        levels = get_args(Seniority)
        if self.min_seniority and self.max_seniority:
            if levels.index(self.min_seniority) > levels.index(self.max_seniority):
                raise ValueError("Minimum seniority exceeds maximum seniority")
        return self


class CandidateProfileUpdateRequest(BaseModel):
    """Request body for PUT /api/profile."""

    # Concurrency metadata must not affect the ranking input fingerprint.
    version: int | None = Field(default=None, ge=1, strict=True, exclude=True)

    preferences: ProfilePreferencesSchema = Field(default_factory=ProfilePreferencesSchema)
    expanded_roles: dict[str, Any] = Field(default_factory=dict)
    skill_aliases: dict[str, list[str]] = Field(default_factory=dict)


class CandidateProfileResponse(BaseModel):
    """Response body for GET/PUT /api/profile."""

    id: uuid.UUID
    version: int
    preferences: ProfilePreferencesSchema
    expanded_roles: dict[str, Any]
    skill_aliases: dict[str, list[str]]
    updated_at: datetime


class GenerationDiagnostics(BaseModel):
    thinking: str
    output_limit: int
    reservation_only: bool
    usage_estimated: bool = False
    reasoning_tokens: int | None = None
    visible_tokens: int | None = None
    finish_reason: str | None = None
    first_text_ms: int | None = None
    claims_extracted: int | None = None


class LlmRunItem(BaseModel):
    """Non-sensitive llm_runs ledger entry for Ops visibility."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task_type: str
    slot: Literal["fast", "deep"] | None = None
    diagnostics: GenerationDiagnostics | None = None
    prompt_template: str | None = None
    prompt_available: bool = False
    opencode_go: bool = False
    codex_device: bool = False
    chatgpt: bool = False
    model_id: str
    prompt_version: str | None
    prompt_hash: str | None
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    latency_ms: int | None
    status: str
    error_code: str | None
    created_at: datetime


class LlmUsageOpsResponse(BaseModel):
    """Response body for GET /api/ops/llm-usage."""

    daily_requests: int
    max_daily_requests: int | None
    daily_tokens: int
    max_daily_tokens: int | None
    daily_cost_usd: Decimal
    daily_usd_cap: Decimal | None
    monthly_cost_usd: Decimal
    monthly_usd_cap: Decimal | None
    recent_runs: list[LlmRunItem]
