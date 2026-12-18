"""Contracts for model proposals, explicit approval and stored variants."""

import uuid
from datetime import datetime
from types import SimpleNamespace
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.resume.grouping import valid_parent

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


def select_evidence(claims: dict, assessment: dict, job_text: str) -> dict:
    ids = dict.fromkeys(
        cid
        for group in ("required", "preferred")
        for matches in assessment.get(group, {}).get("matches", {}).values()
        for cid in matches
    )
    if ids:
        # A matched heading supplies context, not a bullet. Include its direct evidence.
        ids.update(dict.fromkeys(cid for cid, c in claims.items() if c.get("parent_id") in ids))
    else:
        words = set(job_text.casefold().split())
        ids = sorted(
            claims,
            key=lambda cid: len(words.intersection(claims[cid]["claim_text"].casefold().split())),
            reverse=True,
        )
    selected = {}
    for cid in ids:
        claim = claims.get(cid)
        if not claim or claim.get("kind") == "heading":
            continue
        try:
            parents = lineage(claim, claims)
        except ValueError:
            continue
        for c in [*reversed(parents), claim]:
            selected[c["id"]] = c
        if len(selected) >= 50:
            break
    return selected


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
