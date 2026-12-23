"""Scope interview decisions to a role/project. Never score a question or a denial."""

from datetime import datetime
from typing import Literal

from pydantic import Field, StrictBool
from sqlalchemy import select

from app.db.models import ProfileClaim
from app.resume.support import independent, supporting_citations
from app.resume.tailoring import Contract
from app.resume.validator import PhraseDigest, prohibited

Topic = Literal[
    "scale",
    "decision",
    "validation",
    "ownership",
    "operations",
    "collaboration",
    "on_call",
    "methods",
]
Use = Literal["private", "local", "matching", "resume"]


class Decision(Contract):
    updated_at: datetime | None = None


class Answer(Decision):
    topic: Topic
    state: Literal["answered", "unknown", "skipped", "denied", "reset"]
    facts: list[str] = Field(default_factory=list, max_length=10)
    phrase: str = Field(default="", max_length=120)
    use: Use = "private"


class Permissions(Decision):
    use: Use
    excluded: list[str] = Field(max_length=30)
    confirm_correction: StrictBool = False


def has_support(claim):
    """An orphaned excerpt cannot be revived by bulk verification."""
    data = claim.experience or {}
    if not data.get("support_only") or supporting_citations(claim):
        return True
    return independent(claim)


def corrected_exclusions(claim):
    """Only an explicitly approved, exact co-authorship correction can
    resolve a leading ownership phrase on this one fact. A second match,
    an inherited restriction, or an interview denial remains binding.
    """
    text = claim.claim_text
    if (
        claim.provenance != "owner_correction"
        or claim.kind in {"heading", "stack"}
        or not text.casefold().startswith(("co-designed ", "co-authored ", "co-developed "))
    ):
        return []
    return [
        rule
        for rule in (claim.experience or {}).get("excluded", [])
        if text[3:].casefold().startswith(rule.casefold())
        and " " in rule.strip()
        and prohibited(text, [rule])
        and not prohibited(text[3 + len(rule) :], [rule])
    ]


def limits(claim):
    memory = claim.experience or {}
    return [
        *memory.get("excluded", []),
        *(a["phrase"] for a in memory.get("answers", {}).values() if a.get("phrase")),
        *(
            PhraseDigest(*rule)
            for source in memory.get("sources", {}).values()
            for rule in source.get("restrictions", [])
        ),
    ]


def resolved(claim, topic, current):
    answer = (claim.experience or {}).get("answers", {}).get(topic)
    if not answer:
        return False
    return answer["state"] != "answered" or any(k in current for k in answer["ids"])


def ancestry(item, rows):
    chain = []
    while item and len(chain) < 3:
        chain.append(item)
        parent = (item.experience or {}).get("anchor") or item.parent_id
        if not parent:
            return chain
        item = rows.get(parent)
    return []  # Broken, too deep or cyclic.


async def evidence(db, owner, purpose="local", *, lock=False, memory=None):
    """Use the most restrictive permission in the verified ancestry."""
    query = (
        select(ProfileClaim)
        .where(ProfileClaim.user_id == owner, ProfileClaim.verified_by_user.is_(True))
        .execution_options(populate_existing=True)
        .order_by(ProfileClaim.id)
    )
    rows = {
        c.id: c
        for c in await db.scalars(query.with_for_update(read=purpose == "local") if lock else query)
    }
    if memory is not None:
        memory.update(rows)
    permissions = {"private": 0, "local": 1, "matching": 2, "resume": 3}

    def allowed(c):
        chain = ancestry(c, rows)
        for item in chain:
            memory = item.experience or {}
            if (
                not has_support(item)
                or permissions[memory.get("use", "resume")] < permissions[purpose]
            ):
                return False
            rules = limits(item)
            if any(
                prohibited(value, rules) for value in (c.employer_or_context, c.date_range or "")
            ):
                return False
            approved = memory.get("correction_approval")
            if item is c and approved and approved["text"] == c.claim_text:
                for rule in corrected_exclusions(c):
                    if rule in approved["rules"]:
                        rules.remove(rule)
            if prohibited(c.claim_text, rules):
                return False
        return bool(chain)

    return [c for c in rows.values() if allowed(c)]
