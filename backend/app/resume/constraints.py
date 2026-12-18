"""Keep private notes and negative evidence out of extraction and the claims ledger."""

import re

from sqlalchemy import select

from app.db.models import SourceDocument
from app.resume.grouping import SECTIONS


def separate_notes(text: str) -> tuple[str, dict[str, list[str]]]:
    limits = {"banned_facts": [], "open_questions": []}
    public = []
    section = None
    text = re.sub(r"\A\s*---\n.*?\n---\s*\n", "", text, count=1, flags=re.S)
    for raw in text.splitlines():
        line = raw.strip().replace("**", "")
        if line.startswith(">"):
            continue
        heading = re.match(r"^#{1,6}\s+", line)
        title, _, inline = line.lstrip("# -*•").partition(":")
        title = title.casefold().strip()
        if title in {"do not claim", "gaps and open questions", "open questions", "gaps"}:
            section = "banned_facts" if title == "do not claim" else "open_questions"
            line = inline.strip()
        elif title in {
            "contact",
            "project library",
            "variants",
            "variant log",
            "build tooling",
            "confidential",
            "private notes",
            "evidence check",
            "job posting",
        } or title.startswith("master resume"):
            section = "private"
        elif heading or line.casefold().rstrip(":") in SECTIONS or title == "safe to claim":
            if (
                not section
                or not heading
                or len(heading.group().strip()) <= 2
                or title == "safe to claim"
            ):
                section = None
        if section in limits:
            value = line.lstrip("-*• ")
            if value and not value.startswith("#"):
                limits[section].append(value)
        elif not section:
            public.append(raw)
    return "\n".join(public), limits


async def banned_facts(db, user_id) -> list[str]:
    rows = await db.scalars(
        select(SourceDocument.constraints_json).where(
            SourceDocument.user_id == user_id, SourceDocument.constraints_json.is_not(None)
        )
    )
    return list(dict.fromkeys(line for row in rows for lines in row.values() for line in lines))
