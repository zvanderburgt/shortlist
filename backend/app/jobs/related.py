"""Optional, requirement-level evidence matching. Never writes to the claims ledger."""

import asyncio
import json
import re
import time
from collections import Counter
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.db.models import SkillEvidence, SourceDocument, User
from app.jobs.decisions import fingerprint
from app.jobs.scoring import NEGATED, WEIGHTS, requirement
from app.llm.errors import BudgetExceededError, LLMError
from app.prompts.loader import load_prompt
from app.resume.constraints import banned_facts
from app.resume.experience import evidence as experience_evidence
from app.resume.pii import scrub_resume_pii
from app.resume.validator import prohibited

CREDIT = {"covered": 1, "transferable": 0.75, "related": 0.5}
BATCH = 24
GROUPS = ("required", "preferred")
# A related activity can never supply a credential or specific authority.
PROTECTED = re.compile(
    r"\b(?:certifi\w*|licen[sc]\w*|clearance|degree|diploma|bachelor|master|phd|cpa|"
    r"fluency|fluent|bilingual|native speaker|people management|direct reports|"
    r"equivalent experience|security reviews?|security code reviews?)\b",
    re.I,
)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    requirement: int
    level: Literal["covered", "transferable", "related", "none"]
    claim: int
    quote: str = Field(max_length=240)
    reason: str = Field(max_length=240)


class Decisions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decisions: list[Decision] = Field(max_length=BATCH)


def apply(assessment, evidence):
    """Keep even full category coverage outside the exact matches used for tailoring."""
    for group in GROUPS:
        skills = assessment[group]
        for item in list(skills["gaps"]):
            keys, years = requirement(item)
            best = max(
                (evidence[k] for k in sorted(keys) if k in evidence),
                key=lambda x: CREDIT[x["level"]],
                default=None,
            )
            if not best:
                continue
            credit = 0.5 if years else CREDIT[best["level"]]
            skills.setdefault("related", {})[item] = dict(best, credit=credit, years=years)
            skills["gaps"].remove(item)
        if related := skills.get("related"):
            direct, partial = len(skills["matches"]), len(skills["partial"])
            count = direct + partial + len(related) + len(skills["gaps"])
            ratio = (direct + partial / 2 + sum(r["credit"] for r in related.values())) / count
            skills["ratio"] = ratio
            assessment["points"][group] = round(WEIGHTS[group] * ratio) / 100
            if group == "required":
                assessment["qualification"] = round(ratio * 100, 2)


async def protections(db, owner):
    headers = await db.scalars(
        select(SourceDocument.contact_header_json).where(SourceDocument.user_id == owner)
    )
    names = {h["full_name"] for h in headers if h and h.get("full_name")}
    banned = sorted(await banned_facts(db, owner))
    return banned, names


async def inputs(db, owner, *, opportunity=False):
    config = await db.scalar(select(User.matching).where(User.id == owner))
    if (
        not config
        or config.get("opportunity_review" if opportunity else "related_experience") is not True
        or (opportunity and config.get("mode") != "fast")
    ):
        return [], [], set()
    banned, names = await protections(db, owner)
    facts = await experience_evidence(db, owner, "matching")
    rows = ((c.id, c.claim_text) for c in facts if c.kind != "heading")
    claims = [
        (uid, text) for uid, text in rows if safe(text, names, banned) and not NEGATED.search(text)
    ]
    return claims, banned, names


def safe(text, names, banned):
    return (
        not prohibited(text, banned)
        and scrub_resume_pii(text).redacted_text == text
        and all(
            scrub_resume_pii(text, full_name=name, header_lines=0).redacted_text == text
            for name in names
        )
    )


async def resolve(db, owner, assessments, client, model, *, deadline=None, report=None):
    """Use a clean session. Release read transactions before provider requests."""
    keys = sorted(
        {
            key
            for a in assessments
            for g in GROUPS
            for item in a[g]["gaps"]
            for key in requirement(item)[0]
            if key and not PROTECTED.search(key)
        }
    )
    if not keys:
        return {}
    claims, banned, names = await inputs(db, owner)
    if not claims:
        return {}
    prompt = load_prompt("match_skills")
    signature = fingerprint(model, prompt.prompt_hash, claims, banned)
    hashes = {k: fingerprint(signature, k) for k in keys if safe(k, names, banned)}
    stored = {}
    ids = list(hashes.values())
    for start in range(0, len(ids), 500):
        rows = await db.scalars(
            select(SkillEvidence).where(
                SkillEvidence.user_id == owner,
                SkillEvidence.input_hash.in_(ids[start : start + 500]),
            )
        )
        for row in rows:
            stored[row.input_hash] = {} if row.dismissed else row.result
    await db.commit()

    async def still_allowed():
        latest = await inputs(db, owner)
        await db.commit()
        return latest == (claims, banned, names)

    missing = [k for k, h in hashes.items() if h not in stored]
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    if deadline is None:
        deadline = time.monotonic() + 60
    for offset in range(0, len(missing), BATCH):
        remaining = deadline - time.monotonic()
        if not client or remaining < 1:
            break
        batch = missing[offset : offset + BATCH]
        payload = json.dumps(
            dict(claims=dict(enumerate(t for _, t in claims)), requirements=dict(enumerate(batch))),
            ensure_ascii=False,
        )
        try:
            async with asyncio.timeout(remaining):
                answer = await client.complete_structured(
                    user_id=owner,
                    model=model,
                    slot="fast",
                    task_type=prompt.task_type,
                    messages=prompt.render_messages(
                        payload=payload.replace("<", r"\u003c").replace(">", r"\u003e")
                    ),
                    response_schema=Decisions,
                    still_allowed=still_allowed,
                    prompt_version=prompt.version,
                    prompt_hash=prompt.prompt_hash,
                    timeout_seconds=remaining,
                )
        except (LLMError, HTTPException, TimeoutError, ValueError) as exc:
            # Manual scores can stand alone. Discovery must also stop subsequent paid work.
            if report is not None:
                status = getattr(exc, "status_code", None)
                if isinstance(exc, BudgetExceededError):
                    if exc.cap_type == "stopped":
                        report["fallback"] = "stopped"
                    else:
                        report.update(fallback="budget", cap=exc.cap_type)
                elif status == 429:
                    report["fallback"] = "rate_limited"
                elif status in {401, 403, 404, 422, 428}:
                    report["fallback"] = "fast_unavailable"
            break
        counts = Counter(d.requirement for d in answer.parsed.decisions)
        records = []
        for d in answer.parsed.decisions:
            if not 0 <= d.requirement < len(batch) or counts[d.requirement] != 1:
                continue
            key = batch[d.requirement]
            result = {}
            if d.level != "none":
                if not 0 <= d.claim < len(claims):
                    continue
                uid, text = claims[d.claim]
                if (
                    not d.quote.strip()
                    or d.quote not in text
                    or not d.reason.strip()
                    or not safe(d.reason, names, banned)
                ):
                    continue
                result = dict(level=d.level, claim_id=uid, reason=d.reason)
            records.append(dict(user_id=owner, input_hash=hashes[key], result=result))
        if await inputs(db, owner) != (claims, banned, names):
            return {}
        if records:
            await db.execute(insert(SkillEvidence).values(records).on_conflict_do_nothing())
        for row in await db.scalars(
            select(SkillEvidence).where(
                SkillEvidence.user_id == owner,
                SkillEvidence.input_hash.in_([hashes[k] for k in batch]),
            )
        ):
            stored[row.input_hash] = {} if row.dismissed else row.result
        await db.commit()
    if not await still_allowed():
        return {}
    valid = dict(claims)
    return {
        k: dict(stored[h], key=h)
        for k, h in hashes.items()
        if stored.get(h) and stored[h]["claim_id"] in valid
    }
