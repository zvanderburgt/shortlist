"""Common contracts and evidence lineage for resume versions."""

import uuid
from datetime import datetime
from types import SimpleNamespace
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.resume.grouping import valid_parent

FULL_DRAFT_VERSIONS = ("v10", "v11", "v12", "v13")
WRITER_VERSION = FULL_DRAFT_VERSIONS[-1]
EDITABLE_VERSIONS = frozenset(FULL_DRAFT_VERSIONS) | {"v4", "v5", "v6", "v7", "v8", "v9"}
PROMPT_VERSIONS = EDITABLE_VERSIONS | {"v1", "v2", "v3"}

ClaimId = Annotated[str, Field(min_length=1, max_length=64)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def lineage(claim: dict, evidence: dict) -> list[dict]:
    """Return verified headings nearest first; reject broken or cyclic paths."""
    parents = []
    while claim.get("parent_id"):
        parent = evidence.get(claim["parent_id"])
        if (
            not parent
            or parent.get("kind") != "heading"
            or len(parents) == 2
            or not valid_parent(SimpleNamespace(**claim), SimpleNamespace(**parent))
        ):
            raise ValueError("Missing or invalid heading")
        parents.append(parent)
        claim = parent
    return parents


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


class HistoryEntry(VariantSummary):
    prompt_version: str | None = None


class VariantView(VariantSummary):
    evidence_status: Literal["current", "stale", "unknown"] = "current"
    tailoring_plan_json: dict
    validation_report_json: dict
    rendered_markdown: str | None
    rendered_html: str | None
