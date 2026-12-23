"""Shared posting-only extraction and per-owner discovery cache."""

import hashlib
import json
import re
import uuid
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import DiscoveryExtraction
from app.jobs.schemas import ExtractedJob, Facts, ManualJob
from app.jobs.scoring import requirement, split_duration
from app.llm.openai_compat import OpenAICompatClient
from app.prompts.loader import load_prompt


class DiscoveryScoring(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["off", "fast"]
    related_experience: bool = Field(default=False, strict=True)
    opportunity_review: bool = Field(default=False, strict=True)
    compare_shared_passages: bool = Field(default=False, strict=True)
    semantic: bool = False
    screening: Literal["broad", "balanced", "strict"] = "balanced"
    rescue: bool = True
    newest: bool = False
    include_watch: bool = True
    resume_daily: bool = False
    skip_daily_limits: bool = Field(default=False, strict=True)
    daily_requests: int | None = Field(default=50, ge=1)
    daily_usd: Decimal | None = Field(default=Decimal("0.50"), gt=0, le=1000, decimal_places=6)


def preferences(raw):
    # Legacy consent covered embedding excerpts only.
    if raw and (
        raw.get("mode") == "fast" or (raw.get("mode") == "off" and "daily_requests" in raw)
    ):
        return DiscoveryScoring.model_validate(raw)
    return DiscoveryScoring(mode="off")


JD_VERSION = "v4"


def input_hash(posting, model, *, version=JD_VERSION):
    prompt = load_prompt("extract_jd", version)
    fields = [
        prompt.prompt_hash,
        model,
        posting["title"],
        posting["company"],
        posting["description"],
    ]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def merge(facts, posting):
    salary = {key for key in Facts.model_fields if key.startswith("salary_")}
    overrides = posting.model_dump(include=set(Facts.model_fields) - salary, exclude_defaults=True)
    # Never combine amounts from one source with another source's units or bounds.
    if posting.salary_min is not None or posting.salary_max is not None:
        overrides.update(posting.model_dump(include=salary))
    # Older cached extractions may keep an inline preference with the core skill.
    required, preferred = [], list(facts.preferred_skills)
    for item in facts.required_skills:
        match = re.fullmatch(
            r"(.+?)(?:\s*[,;]\s*|\s+|\s*\()preferably\s+(?:(?:in|with|using)\s+)?([^()]+?)\)?\.?",
            item,
            re.I,
        ) or re.fullmatch(r"(.+?)\s*\(([^()]+) preferred\)\.?", item, re.I)
        if not match:
            required.append(item)
            continue
        core, extra = match[1].strip(), match[2].strip()
        if conjunction := re.search(r"[\s,;(]+(or|and)$", core, re.I):
            core = core[: conjunction.start()].strip()
            if conjunction[1].lower() == "or":
                core += " or " + extra
        # "React (2 years minimum, 5 years preferred)" has two separate thresholds.
        if minimum := re.fullmatch(
            r"(?:minimum\s+(?:of\s+)?)?(\d+\+?\s*(?:years?|yrs?))(?:\s+minimum)?[,;]\s*(.+)",
            extra,
            re.I,
        ):
            core, extra = f"{minimum[1]} of {core}", minimum[2]
        keys, years = requirement(extra)
        if years and keys == {""}:
            base, _ = split_duration(core)
            extra = f"{years} years of {base}" if base else f"{years} years"
        required.append(core)
        preferred.append(extra)
    return facts.model_copy(
        update=dict(
            overrides, required_skills=required, preferred_skills=list(dict.fromkeys(preferred))
        )
    )


async def cached(db, owner, body, model):
    # The only new field is optional. Older facts still use local duty parsing.
    for version in (JD_VERSION, "v3"):
        key = input_hash(body.model_dump(), model, version=version)
        record = await db.get(DiscoveryExtraction, (owner, key))
        if record:
            return ExtractedJob.model_validate(record.facts)
    return None


async def extract(
    body: ManualJob, user_id: uuid.UUID, client: OpenAICompatClient, model: str, *, timeout=None
) -> ExtractedJob:
    prompt = load_prompt("extract_jd", JD_VERSION)
    job_json = body.model_dump_json(include={"title", "company", "description"})
    job_json = job_json.replace("<", r"\u003c").replace(">", r"\u003e")
    result = await client.complete_structured(
        user_id=user_id,
        model=model,
        slot="fast",
        task_type=prompt.task_type,
        messages=prompt.render_messages(job_json=job_json),
        response_schema=ExtractedJob,
        prompt_version=prompt.version,
        prompt_hash=prompt.prompt_hash,
        timeout_seconds=timeout,
    )
    facts = result.parsed
    # Keep only literal posting text, including for discovery cache entries.
    facts.duties = [duty for duty in facts.duties if duty.quote in body.description]
    return facts
