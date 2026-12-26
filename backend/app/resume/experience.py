"""Scope interview decisions to a role/project. Never score a question or a denial."""

from datetime import datetime
from typing import Literal

from pydantic import Field, StrictBool
from sqlalchemy import select

from app.db.models import ProfileClaim, SourceDocument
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
    supersede: StrictBool = False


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


def draft_issue(c, doc):
    memory = getattr(c, "experience", None) or {}
    if "draft_document" in memory:
        if (
            not doc
            or doc.user_id != c.user_id
            or not (doc.confirmed_at or memory.get("approved_excerpt"))
        ):
            return "Source unavailable. Review and confirm the linked document."
        if doc.redacted_sha256 != memory["draft_document"]:
            return "Source changed. Review the latest redaction and recreate this draft."


def exclusion(c, rows, purpose):
    """Return an owner-facing remedy without quoting any excluded content."""
    chain = ancestry(c, rows)
    if not chain:
        return "Missing or invalid parent. Relink this entry to its role or project."
    for item in chain:
        data = item.experience or {}
        if data.get("superseded"):
            return "Superseded answer. Review the replacement or add a new answer."
        if data.get("rejected"):
            return "Rejected. Edit and confirm this entry to use it again."
        if data.get("disputed") or data.get("conflict"):
            return "Conflicting evidence. Resolve the disputed fact before using it."
        if not has_support(item):
            if data.get("sources"):
                return "Conflicting citation. Review the wording, scope and units or relink it."
            return "Citation withdrawn. Relink supporting evidence or attest a new fact."
        if not item.verified_by_user:
            return (
                "Unverified. Review and confirm this entry."
                if c is item
                else "Unverified parent. Review and confirm the linked role or project."
            )
        permissions = ("private", "local", "matching", "resume")
        use = data.get("use", "resume")
        if use not in permissions or permissions.index(use) < permissions.index(purpose):
            target = "this entry" if item is c else "the parent"
            return f"Permission is {use}. Review allowed uses for {target}."
        rules = limits(item)
        if any(prohibited(value, rules) for value in (c.employer_or_context, c.date_range or "")):
            return "Excluded phrase in the context or dates. Review the heading and its limits."
        approved = data.get("correction_approval")
        if item is c and approved and approved["text"] == c.claim_text:
            for rule in corrected_exclusions(c):
                if rule in approved["rules"]:
                    rules.remove(rule)
        if prohibited(c.claim_text, rules):
            return "Excluded phrase. Review the wording and limits on this entry and its parents."
    return None


async def evidence(
    db, owner, purpose="local", *, lock=False, memory=None, reasons=None, documents=None
):
    """Use the most restrictive permission in the verified ancestry."""
    if documents is None:
        # Use the editor's document-before-claim lock order without reading raw text.
        doc = SourceDocument
        revisions = (
            select(doc.id, doc.user_id, doc.redacted_sha256, doc.confirmed_at)
            .where(doc.user_id == owner)
            .order_by(doc.uploaded_at.desc(), doc.id)
        )
        if lock:
            revisions = revisions.with_for_update(read=True)
        documents = {str(d.id): d for d in await db.execute(revisions)}
    query = (
        select(ProfileClaim)
        .where(ProfileClaim.user_id == owner)
        .execution_options(populate_existing=True)
        .order_by(ProfileClaim.id)
    )
    if reasons is None:
        query = query.where(ProfileClaim.verified_by_user.is_(True))
    rows = {
        c.id: c
        for c in await db.scalars(query.with_for_update(read=purpose == "local") if lock else query)
    }
    if memory is not None:
        # The editor also needs excluded originals for review. Only allowed
        # claims below are eligible for use, regardless of what was loaded.
        memory.update(rows)
    allowed = []
    for c in rows.values():
        reason = exclusion(c, rows, purpose)
        if not reason:
            for parent in ancestry(c, rows):
                if reason := draft_issue(parent, documents.get(str(parent.source_doc_id))):
                    break
        if reason is None:
            allowed.append(c)
        elif reasons is not None:
            reasons[c.id] = reason
    return allowed
