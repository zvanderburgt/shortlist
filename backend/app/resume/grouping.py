"""Conservative context recovery for source-backed resume claims."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from sqlalchemy import select

from app.db.models import SourceDocument
from app.resume import CLAIM_CONTEXT_LIMIT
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


def resume_sections(text: str) -> str:
    """Restore heading levels only for unambiguous plain-text master resumes."""
    lines = text.splitlines()
    section = ""
    additional = False
    found_role = False
    output = []
    for i, raw in enumerate(lines):
        line = raw.strip()
        if line.casefold() in SECTIONS:
            section = line.casefold()
            output.append("## " + line)
            continue
        if section not in EXPERIENCE or not line:
            output.append(raw)
            continue
        following = lines[i + 1] if i + 1 < len(lines) else ""
        if " — " in line and " · " not in line and re.search(r" · .*\d{4} *[–-]", following):
            output.append("### " + line)
            found_role = True
            additional = False
        elif output and output[-1].startswith("### "):
            output.append(raw)
        elif re.fullmatch(r"additional project(?:s| work)(?: at .+)?", line, re.I):
            if not found_role or not re.match(r"^[-*•] +", following):
                return text
            additional = True
        elif re.match(r"^[-*•] +", line):
            if additional:
                title, colon, detail = clean(line).partition(": ")
                if not colon or not detail or len(title) > 120:
                    return text
                output.append("#### " + title)
            output.append(raw)
        elif line.count(" · ") == 2 and re.search(r"\d{4} *[–-]", line):
            output.append("#### " + line)
        else:
            if not found_role or line.startswith("#"):
                return text
            # Keep the text in this role. The block parser below folds wraps
            # into their preceding paragraph or bullet before creating drafts.
            output.append(raw)
    return "\n".join(output) if found_role else text


DEGREE = re.compile(
    r"^(?:bachelor|master|doctor|associate|diploma|certificate|ph\.?d|[bm]\.?s(?:c)?|[bm]\.?a|mba|[bm]\.?eng)\b",
    re.I,
)


def education_line(line):
    """Only split a complete dated row with an unambiguous degree side."""
    separator = r" [—–] " if re.search(r" [—–] ", line) else ", "
    match = re.fullmatch(rf"(.+?){separator}(.+?)(?: · |, )((?:[A-Za-z]+ )?\d{{4}})", line)
    if not match:
        return None
    degree, school, date = match.groups()
    if separator == ", " and ", " in school:
        return None
    if bool(DEGREE.match(degree)) == bool(DEGREE.match(school)):
        return None
    if DEGREE.match(school):
        degree, school = school, degree
    return ExtractedClaimItem(
        category="education",
        kind="bullet",
        employer_or_context=school,
        claim_text=degree,
        date_range=date,
        evidence=line,
    )


def role_details(lines):
    """Yield complete paragraphs and bullets, retaining unmarked continuations."""
    pending = []
    blank = False
    for raw in lines:
        line = clean(raw)
        if not line:
            blank = True
            continue
        paragraph = (
            blank
            and pending
            and pending[-1].endswith((".", "!", "?"))
            and raw == raw.lstrip()
            and line[0].isupper()
        )
        blank = False
        heading = line.startswith("#### ")
        if (
            paragraph
            or heading
            or re.match(r"^[-*•]\s+", raw.strip())
            or line.casefold().startswith("stack:")
        ):
            if pending:
                yield "\n".join(pending)
                pending = []
        if heading:
            yield line
        else:
            pending.append(line)
    if pending:
        yield "\n".join(pending)


def master_experience(text: str) -> tuple[str, list[ExtractedClaimItem]]:
    """Consume only unambiguous master-resume role blocks; leave other prose for extraction."""
    items: list[ExtractedClaimItem] = []
    remaining = []
    experience = False
    structured = resume_sections(text)
    plain_roles = structured != text
    if not plain_roles:
        structured = re.sub(r"(?im)^education:?[ \t]*$", "## Education", text)
    for block in re.split(r"(?m)(?=^#{1,3} )", structured):
        lines = [clean(line) for line in block.splitlines() if line.strip()]
        if lines and lines[0].startswith(("## ", "# ")):
            section = key(lines[0].lstrip("# "))
            experience = section in EXPERIENCE
            if section == "education":
                other = []
                in_education = True
                for raw in block.splitlines(keepends=True)[1:]:
                    if raw.strip().strip("*").casefold().rstrip(":") in SECTIONS:
                        in_education = False
                    item = education_line(clean(raw)) if in_education else None
                    if item:
                        items.append(item)
                    else:
                        other.append(raw)
                if any(line.strip() for line in other):
                    remaining.extend([block.splitlines(keepends=True)[0], *other])
                continue
            if (
                plain_roles
                and section in SKILLS | {"achievements", "key achievements"}
                and len(lines) > 1
            ):
                entries = [s.strip() for s in block.splitlines() if s.strip()][1:]
                if all(re.match(r"^[-*•] +", s) for s in entries) and all(
                    section not in SKILLS or ":" in s for s in entries
                ):
                    for entry in lines[1:]:
                        items.append(
                            ExtractedClaimItem(
                                category="skill" if section in SKILLS else "role",
                                kind="bullet",
                                employer_or_context=(
                                    "Skills — " + entry.split(":", 1)[0]
                                    if section in SKILLS
                                    else lines[0].lstrip("# ")
                                ),
                                claim_text=entry,
                                evidence=entry,
                            )
                        )
                    continue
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
        raw_lines = iter(block.splitlines())
        for _ in range(2):
            next(s for s in raw_lines if s.strip())
        for detail in role_details(raw_lines):
            line = " ".join(detail.splitlines())
            if line.startswith("#### "):
                project, _, details = line[5:].partition(" · ")
                period, _, ownership = details.partition(" · ")
                if re.search(r"\d{4} *[–-]", ownership) and not re.search(r"\d{4}", period):
                    period, ownership = ownership, period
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
            else:
                heading = items[parent]
                items.append(
                    ExtractedClaimItem(
                        category=heading.category,
                        parent_index=parent,
                        kind="stack" if line.casefold().startswith("stack:") else "bullet",
                        employer_or_context=heading.employer_or_context,
                        date_range=heading.date_range,
                        claim_text=line,
                        evidence=detail,
                    )
                )
    prose = "".join(remaining).strip()
    if items and key(prose.lstrip("# ")) in EXPERIENCE:
        prose = ""
    return prose, items


def intake_lines(text, public, excluded, outcomes):
    """Partition nonempty reviewed lines without retaining private excerpts.

    A partial match leaves the entire line awaiting review. When identical
    text occurs on both sides of a privacy boundary, never infer a mapping.
    """
    lines = text.splitlines()
    total = Counter(lines)
    visible = Counter(public.splitlines())
    mapped = defaultdict(Counter)
    for quote, status in outcomes:
        for raw in quote.splitlines():
            mapped[clean(raw).lstrip("# ")][status] += 1
    result = defaultdict(list)
    for number, raw in enumerate(lines, 1):
        if not raw.strip():
            continue
        line = clean(raw).lstrip("# ")
        if not visible[raw]:
            status = "private"
        elif key(line) in excluded or "[REDACTED_" in raw:
            status = "blocked"
        elif total[raw] != visible[raw]:
            status = "awaiting_review"
        elif mapped[line]["mapped"]:
            status = "mapped"
            mapped[line]["mapped"] -= 1
        elif mapped[line]["duplicate"]:
            status = "duplicate"
            mapped[line]["duplicate"] -= 1
        else:
            status = "awaiting_review"
        result[status].append(number)
    return dict(result)


def narrative_reference(prose, item):
    """Bind a whole public sentence to its exact position, wording and stated scope.

    The v4 response has no passage ID. A unique match is required. A partial
    sentence cannot establish scope, ownership or the absence of a qualifier.
    """
    quote = getattr(item, "original_text", None)
    if (
        item.kind != "bullet"
        or item.category not in {"role", "project", "metric"}
        or not quote
        or "\n" in quote
        or item.claim_text != quote
    ):
        return None
    start = prose.find(quote)
    end = start + len(quote)
    if start < 0 or prose.find(quote, start + 1) >= 0:
        return None
    before = prose[prose.rfind("\n", 0, start) + 1 : start]
    after = prose[end:].partition("\n")[0]
    if before.strip() and not re.search(r"[.!?]\s+$", before):
        return None
    if after.strip():
        boundary = r"^\s" if quote[-1] in ".!?" else r"^[.!?](?:\s|$)"
        if not re.match(boundary, after):
            return None
    context = item.employer_or_context
    if key(context) not in EXPERIENCE | {"career narrative", "general experience", "narrative"}:
        if not re.search(r"(?<!\w)" + re.escape(context) + r"(?!\w)", quote):
            return None
    if item.date_range and item.date_range not in quote:
        return None
    return {"start": start, "end": end, "digest": hashlib.sha256(prose.encode()).hexdigest()}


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
        if key(text) and len(evidence.context) <= CLAIM_CONTEXT_LIMIT:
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
