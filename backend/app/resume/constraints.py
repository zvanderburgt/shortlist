"""Keep private notes and negative evidence out of extraction and the claims ledger."""

import re

from sqlalchemy import select

from app.db.models import SourceDocument
from app.resume.grouping import SECTIONS


def separate_notes(text: str) -> tuple[str, dict[str, list[str]]]:
    limits = {"banned_facts": [], "open_questions": []}
    public = []
    private_depth = limit_depth = None
    limit = None
    text = re.sub(r"\A\s*---\n.*?\n---\s*\n", "", text, count=1, flags=re.S)
    for raw in text.splitlines():
        line = raw.strip().replace("**", "")
        if line.startswith(">"):
            continue
        heading = re.match(r"^#{1,6}\s+", line)
        title, _, inline = line.lstrip("# -*•").partition(":")
        title = re.split(r"\s*\(|\s+[–—-]\s+", title.casefold(), maxsplit=1)[0].strip()
        # Plain labels behave like section headings, never like a document root.
        level = len(heading.group().strip()) if heading else 2
        # A bare "Skills" line can be part of confidential notes. Reopen
        # public text only at an explicit peer or higher Markdown heading.
        if private_depth and heading and level <= private_depth:
            private_depth = None
        if (
            limit_depth
            and level <= limit_depth
            and (heading or (not private_depth and line.casefold().rstrip(":") in SECTIONS))
        ):
            limit = limit_depth = None

        # Track constraints independently so ending a nested prohibition never
        # exposes the remainder of its enclosing private section.
        if title in {"do not claim", "gaps and open questions", "open questions", "gaps"}:
            limit = "banned_facts" if title == "do not claim" else "open_questions"
            limit_depth = level
            line = inline.strip()
        elif title == "safe to claim":
            limit = limit_depth = None
            continue
        elif title in {
            "contact",
            "project library",
            "variants",
            "variant log",
            "build tooling",
            "evidence check",
            "job posting",
        } or re.match(r"^(?:master resume|private notes|confidential)\b", title):
            private_depth = min(private_depth or level, level)
            if title.startswith("master resume") and level == 1:
                private_depth = 2
            continue

        if limit:
            value = line.lstrip("-*• ")
            if value and not value.startswith("#"):
                limits[limit].append(value)
        elif not private_depth:
            public.append(raw)
    return "\n".join(public), limits


async def banned_facts(db, user_id) -> list[str]:
    rows = await db.execute(
        select(
            SourceDocument.constraints_json,
            SourceDocument.redacted_text,
            SourceDocument.confirmed_at,
        ).where(SourceDocument.user_id == user_id)
    )
    return document_restrictions(rows)


def document_restrictions(documents) -> list[str]:
    facts = []
    for doc in documents:
        stored = doc.constraints_json
        # Older extractions missed qualified constraint headings.
        current = separate_notes(doc.redacted_text)[1] if doc.confirmed_at else {}
        # Existing imports treated questions as restrictions. Don't silently
        # loosen that decision on upgrade or on a repeat extraction.
        for limits in (stored or {}, current):
            facts.extend(limits.get("banned_facts", []))
            if (stored or {}).get("policy_version") != 2:
                facts.extend(limits.get("open_questions", []))
    return list(dict.fromkeys(facts))
