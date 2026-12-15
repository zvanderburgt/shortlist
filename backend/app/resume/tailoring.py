"""Contracts for model proposals, explicit approval and stored variants."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ClaimId = Annotated[str, Field(min_length=1, max_length=64)]
Line = Annotated[str, Field(min_length=1, max_length=700, pattern=r"^[^\x00-\x1f]+$")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Suggestion(Contract):
    employer_or_context: Line
    source_claim_ids: list[ClaimId] = Field(min_length=1, max_length=12)
    proposed_text: Line


class TailoringPlan(Contract):
    summary_rewrite: Suggestion | None = None
    bullet_suggestions: list[Suggestion] = Field(max_length=50)
    reorder_suggestions: list[ClaimId] = Field(default_factory=list, max_length=100)
    gap_flags: list[Line] = Field(default_factory=list, max_length=50)


class RenderRequest(Contract):
    approved_bullet_ids: list[ClaimId] = Field(min_length=1, max_length=51)
    contact_source_doc_id: uuid.UUID | None = None

    @field_validator("approved_bullet_ids")
    @classmethod
    def distinct(cls, ids: list[str]) -> list[str]:
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate selections")
        return ids


class VariantSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    job_id: uuid.UUID
    version_num: int
    profile_version: int
    prompt_hash: str
    created_at: datetime
    gap_flags_json: list[str]
    kind: Literal["draft", "export"]


class VariantView(VariantSummary):
    tailoring_plan_json: dict
    validation_report_json: dict
    rendered_markdown: str | None
    rendered_html: str | None
