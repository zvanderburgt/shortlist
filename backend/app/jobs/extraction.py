"""Shared posting-only extraction and per-owner discovery cache."""

import hashlib
import json
import uuid
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import DiscoveryExtraction
from app.jobs.schemas import ExtractedJob, Facts, ManualJob
from app.llm.openai_compat import OpenAICompatClient
from app.prompts.loader import load_prompt


class DiscoveryScoring(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["off", "fast"]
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


def input_hash(posting, model):
    prompt = load_prompt("extract_jd", "v2")
    fields = [
        prompt.prompt_hash,
        model,
        posting["title"],
        posting["company"],
        posting["description"],
    ]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def merge(facts, posting):
    return facts.model_copy(
        update=posting.model_dump(include=set(Facts.model_fields), exclude_none=True)
    )


async def cached(db, owner, body, model):
    key = input_hash(body.model_dump(), model)
    record = await db.get(DiscoveryExtraction, (owner, key))
    return ExtractedJob.model_validate(record.facts) if record else None


async def extract(
    body: ManualJob, user_id: uuid.UUID, client: OpenAICompatClient, model: str, *, timeout=None
) -> ExtractedJob:
    prompt = load_prompt("extract_jd", "v2")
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
    return result.parsed
