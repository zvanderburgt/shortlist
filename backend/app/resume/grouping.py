"""Conservative context recovery for source-backed resume claims."""

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select

from app.db.models import SourceDocument
from app.resume.schemas import ClaimResponse, ExtractedClaimItem


def clean(text: str) -> str:
    text = re.sub(r"^[-*•]\s+", "", text.strip()).replace("**", "")
    return " ".join(text.split())


def key(text: str) -> str:
    return clean(text).casefold().rstrip(".")


@dataclass(frozen=True)
class Evidence:
    context: str
    line: str
    skill: bool = False


EXPERIENCE = {
    "experience",
    "work experience",
    "professional experience",
    "employment history",
    "work history",
}
SKILLS = {"skills", "technical skills", "core skills", "skills & abilities", "core competencies"}
SUMMARY = {
    "key achievements",
    "achievements",
    "positioning",
    "summary",
    "professional summary",
    "profile",
}
SECTIONS = (
    EXPERIENCE
    | SKILLS
    | SUMMARY
    | {"education", "projects", "certifications", "volunteering", "awards", "references"}
)


def valid_parent(child, parent) -> bool:
    if parent.kind != "heading" or parent.category not in {"role", "project"}:
        return False
    if child.kind == "heading":
        return (
            parent.category == "role"
            and child.category == "project"
            and child.employer_or_context.startswith(parent.employer_or_context + " · ")
        )
    return (
        child.category in {parent.category, "metric"}
        and child.employer_or_context == parent.employer_or_context
        and child.date_range == parent.date_range
    )


def master_experience(text: str) -> tuple[str, list[ExtractedClaimItem]]:
    """Consume only unambiguous master-resume role blocks; leave other prose for extraction."""
    items: list[ExtractedClaimItem] = []
    remaining = []
    experience = False
    for block in re.split(r"(?m)(?=^#{1,3} )", text):
        lines = [clean(line) for line in block.splitlines() if line.strip()]
        if lines and lines[0].startswith(("## ", "# ")):
            experience = key(lines[0].lstrip("# ")) in EXPERIENCE
        if not (
            experience
            and len(lines) >= 2
            and lines[0].startswith("### ")
            and " — " in lines[0]
            and not lines[1].startswith("#")
            and " · " in lines[1]
            and re.search(r"\d{4}", lines[1])
        ):
            remaining.append(block)
            continue
        title, employer = lines[0][4:].split(" — ", 1)
        location, dates = lines[1].rsplit(" · ", 1)
        role = parent = len(items)
        items.append(
            ExtractedClaimItem(
                category="role",
                kind="heading",
                employer_or_context=employer,
                date_range=dates,
                claim_text=f"{title} · {location}",
                evidence="\n".join(lines[:2]),
            )
        )
        for raw in [s.strip() for s in block.splitlines() if s.strip()][2:]:
            line = clean(raw)
            if line.startswith("#### "):
                project, _, details = line[5:].partition(" · ")
                period, _, ownership = details.partition(" · ")
                parent = len(items)
                items.append(
                    ExtractedClaimItem(
                        category="project",
                        kind="heading",
                        parent_index=role,
                        employer_or_context=f"{employer} · {project}",
                        date_range=period or None,
                        claim_text=" · ".join(filter(None, [project, ownership])),
                        evidence=line,
                    )
                )
            elif raw.startswith(("- ", "* ", "• ")) or line.lower().startswith("stack:"):
                heading = items[parent]
                items.append(
                    ExtractedClaimItem(
                        category=heading.category,
                        parent_index=parent,
                        kind="stack" if line.casefold().startswith("stack:") else "bullet",
                        employer_or_context=heading.employer_or_context,
                        date_range=heading.date_range,
                        claim_text=line,
                        evidence=line,
                    )
                )
    prose = "".join(remaining).strip()
    if items and key(prose.lstrip("# ")) in EXPERIENCE:
        prose = ""
    return prose, items


class ResumeIndex:
    """Match complete lines, never fuzzy-match a job or infer an employer."""

    def __init__(self, text: str):
        self.lines = defaultdict(set)
        self.skills = defaultdict(set)
        section = employer = context = ""
        for raw in text.splitlines():
            line = clean(raw)
            if not line or line.startswith(">"):
                continue
            heading = re.fullmatch(r"(#{1,6})\s+(.+)", line)
            plain_section = line.casefold().rstrip(":") in SECTIONS
            if heading or plain_section:
                marks, title = heading.groups() if heading else ("", line.rstrip(":"))
                if len(marks) <= 2:
                    section, employer, context = title.casefold().rstrip(":"), "", ""
                    if section in SUMMARY:
                        context = title
                    continue
                if section in EXPERIENCE:
                    name = title.split(" · ")[0]
                    if len(marks) == 3:
                        role, _, employer = name.partition(" — ")
                        name = role if employer else name
                    context = f"{employer} — {name}" if employer else name
                    self.add(title, Evidence(context, title))
                    self.add(name, Evidence(context, title))
                continue
            if section in SKILLS:
                label, sep, value = line.partition(":")
                if sep and value.strip() and 0 < len(label) <= 60 and len(line) <= 4000:
                    evidence = Evidence(f"Skills — {label}", line, True)
                    self.add(line, evidence)
                    self.add(value, evidence)
                    for part in re.split(r",(?!(?:[^()]*)\))", value):
                        if part.strip():
                            self.skills[key(part)].add(evidence)
            elif context:
                self.add(line, Evidence(context, line))
                if section in {"positioning", "summary", "professional summary"}:
                    for sentence in re.split(r"(?<=\.)\s+", line):
                        self.add(sentence, Evidence(context, sentence))
                if line.lower().startswith("stack:"):
                    self.add(line[6:], Evidence(context, line))

    def add(self, text, evidence):
        if key(text) and len(evidence.context) <= 255:
            self.lines[key(text)].add(evidence)

    def match(self, claim):
        text = key(claim.claim_text)
        matches = self.lines.get(text)
        if (
            not matches
            and claim.category == "skill"
            and key(claim.employer_or_context) in {"general skills", "skills", "technical skills"}
        ):
            matches = self.skills.get(text)
        if matches and len(matches) == 1:
            evidence = next(iter(matches))
            # Preserve manually supplied or unrelated contexts even for exact text.
            context = key(claim.employer_or_context)
            aliases = {key(evidence.context), "general skills", "skills", "technical skills"}
            aliases.update(key(part) for part in evidence.context.split(" — ", 1))
            if key(evidence.context) in {"key achievements", "achievements"}:
                return evidence
            if context in aliases:
                return evidence
        return None

    def normalize(self, item: ExtractedClaimItem) -> ExtractedClaimItem:
        match = self.match(item)
        if not match:
            return item
        updates = {"employer_or_context": match.context}
        if match.skill:
            updates.update(claim_text=match.line, category="skill", date_range=None)
        return item.model_copy(update=updates)

    def review(self, claim):
        match = (
            None
            if getattr(claim, "parent_id", None) or getattr(claim, "kind", None) == "heading"
            else self.match(claim)
        )
        group = match.context if match else claim.employer_or_context
        # A single technology from an older run must not stand in for a whole skills list.
        line = claim.claim_text
        if (
            match
            and match.skill
            and key(line) in {key(match.line), key(match.line.partition(":")[2])}
        ):
            line = match.line
        identity = [key(group), key(line), key(claim.date_range or "")]
        return group, hashlib.sha256(json.dumps(identity).encode()).hexdigest()


async def claim_reviews(db, user_id, claims):
    ids = {c.source_doc_id for c in claims if c.source_doc_id}
    indexes = {}
    if ids:
        rows = await db.execute(
            select(SourceDocument.id, SourceDocument.redacted_text).where(
                SourceDocument.user_id == user_id, SourceDocument.id.in_(ids)
            )
        )
        indexes = {doc_id: ResumeIndex(text) for doc_id, text in rows}
    empty = ResumeIndex("")
    result = []
    for claim in claims:
        item = ClaimResponse.model_validate(claim)
        item.review_group, item.review_key = indexes.get(item.source_doc_id, empty).review(item)
        result.append(item)
    return result
