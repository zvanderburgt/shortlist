"""Prepare only the reviewed passages for an experience session. No I/O."""

import re
from pathlib import PurePath
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, ValidationError

from app.api.support import SENSITIVE
from app.resume import CLAIM_CONTEXT_LIMIT
from app.resume.assembly import scrub
from app.resume.authoring import Block
from app.resume.constraints import separate_notes
from app.resume.grouping import DEGREE, SECTIONS, SKILLS, clean, key, master_experience
from app.resume.pii import sha256_text
from app.resume.support import LEAD, PUBLIC, excluded, split_material
from app.resume.tailoring import Contract
from app.resume.validator import PhraseDigest, prohibited

BATCH_CHARS = 12_000
EDUCATION = re.compile(
    r"(?i)^(?:education(?: and training| & training)?|academic background|degrees?)\b"
)
LABEL = re.compile(
    r"(?i)^(?:contact(?: details| information)?|personal (?:information|details)|"
    r"address|phone|mobile|e-?mail|portfolio|name|linkedin|references|location)\s*:"
)
NON_SOURCE = re.compile(r"(?i)^(?:project (?:index|library)|supporting references|index|notes?)$")
DENIED = re.compile(
    r"(?i)^(?:job (?:posting|description|advertisement)|previous application|"
    r"generated (?:draft|resume|application)|cover letter|application log|variant log|"
    r"logs?|instructions?|open questions?|confidential|private|do not claim)\b"
)


class Note(Contract):
    filename: str = Field(min_length=1, max_length=255)
    text: str = Field(min_length=1, max_length=200_000)
    kind: Literal["project_notes", "owner", "master_resume", "agent_report"]


def _public(name, text, kind, restrictions):
    if not text.strip() or "\x00" in text or excluded(name):
        return "", "Empty, unreadable or excluded source. Supply a public excerpt."
    if PurePath(name).suffix.lower() not in {"", ".txt", ".md", ".markdown", ".docx", ".pdf"}:
        return "", "Unsupported file. Use PDF, DOCX, Markdown or plain text."
    # split_material treats pipes as private table rows. Keep ordinary résumé
    # headings such as “Engineer | Acme | 2020–24” when no table is present.
    resume = kind in {"master_resume", "primary"}
    if resume and not re.search(r"(?m)^\s*\||\|\s*:?-{3}", text) and "\ue000" not in text:
        text = text.replace("|", "\ue000")
    limits = {"banned_facts": [], "open_questions": []}
    public, hints, blocked = split_material(text, limits=limits)
    if blocked:
        return "", "Job postings, logs and previous applications cannot supply experience."
    # A Markdown master often contains a plain-text Experience section.
    # Keep its header private, then restore an explicit public section boundary.
    public = re.sub(r"(?im)^# +master r[ée]sum[ée]\b.*$", "# Master resume", public)
    if "# Master resume" in public:
        public = re.sub(
            r"(?im)^((?:(?:work|professional) )?experience|skills|education|projects):?$",
            r"## \1",
            public,
        )
    # A supporting résumé can have an unlabeled name directly above a
    # contact row, without a primary document to supply a known name.
    lines = public.splitlines()
    if len(lines) >= 2 and re.fullmatch(r"(?:[^\W\d_]+[ -]){1,4}[^\W\d_]+", lines[0].lstrip("# ")):
        if "[REDACTED_" in scrub(lines[1], set()) or LABEL.match(lines[1]):
            public = "\n".join(lines[1:])
    public, extra = separate_notes(public.replace("\ue000", "|"))
    for ban in limits["banned_facts"] + extra["banned_facts"]:
        restrictions.add(PhraseDigest.from_phrase(ban))
    if hints or "[[" in text or re.search(r"(?im)^#+\s+project (?:index|library)\b", text):
        return (
            public,
            "Index, links or corrections withheld. Add any missing public notes separately.",
        )
    if not public.strip():
        return "", "No public passages found. Add a reviewed public excerpt."
    return public, None


def _filter(public, names, rules):
    career, education = [], []
    depth = private = None
    hidden = False
    for raw in scrub(public, names).splitlines():
        line = raw.strip()
        if not line:
            continue
        label = clean(line).lstrip("# ").rstrip(":")
        level = len(line) - len(line.lstrip("#"))
        if private and ((level and level <= private) or (key(label) in SECTIONS and not level)):
            private = None
        if (level or ":" not in label) and (
            DENIED.match(label)
            or key(label)
            in {"contact", "contact information", "personal details", "project index", "references"}
        ):
            private = private or level or 2
        if private:
            hidden = True
            continue
        if depth and ((level and level <= depth) or key(label) in SECTIONS):
            depth = None
        if EDUCATION.match(label):
            depth = level or 2
            if ":" not in line or not line.partition(":")[2].strip():
                continue
        if (
            not label
            or line.startswith((">", "|"))
            or "[[" in line
            or "[REDACTED_" in line.upper()
            or SENSITIVE.search(line)
            or LABEL.search(label)
            or LEAD.search(label)
            or DENIED.search(label)
            or NON_SOURCE.fullmatch(label)
            or PUBLIC.fullmatch(label)
            or re.search(r"!?\[[^\]]*\]\(|<[^>]+>", line)
            or prohibited(line, rules)
        ):
            hidden = True
            continue
        degree = DEGREE.match(label) and not re.match(
            r"(?i)^(?:associate|master) (?!of |degree|in )", label
        )
        if depth or degree:
            education.append(line)
        else:
            career.append(line)
    if all(
        key(clean(line).lstrip("# ").rstrip(":")) in SECTIONS
        or PUBLIC.fullmatch(clean(line).lstrip("# "))
        for line in career
    ):
        career.clear()
    return "\n".join(career), "\n".join(education), hidden


def material(doc, notes, names, bans):
    """Apply every submitted prohibition before admitting even the first passage."""
    inputs = [(n.filename, n.text, n.kind) for n in notes]
    if doc:
        inputs.insert(0, (doc.filename, doc.redacted_text, "primary"))
    if doc and len(doc.redacted_text) > 200_000:
        raise HTTPException(422, "Limit each source to 200,000 characters.")
    if not inputs or sum(len(text) for _, text, _ in inputs) > 400_000:
        raise HTTPException(422, "Include at least one source and at most 400,000 characters.")
    restrictions = set()
    public = [_public(name, text, kind, restrictions) for name, text, kind in inputs]
    warnings, sources, saved, passages, education = [], [], [], {}, {}
    seen = {}
    for (name, raw, kind), (visible, notice) in zip(inputs, public, strict=True):
        source = "primary" if kind == "primary" else f"n{len(saved)}"
        text, local, hidden = _filter(visible, names, [*bans, *restrictions])
        name = scrub(name, names) if not SENSITIVE.search(name) else "Redacted filename"
        digest = sha256_text("\n".join(filter(None, [text, local])))
        if digest in seen:
            # A duplicate file cannot remove the agent attestation requirement.
            previous = seen[digest]
            if kind == "agent_report" and previous == "primary":
                raise HTTPException(
                    422,
                    "Duplicate primary and agent report. Keep only the agent report.",
                )
            if kind == "agent_report":
                saved[int(previous[1:])]["kind"] = kind
            text = local = ""
            notice = "Duplicate source withheld."
        elif text or local:
            seen[digest] = source
        else:
            notice = notice or "No usable public passages. Check the source or paste an excerpt."
        if notice:
            warnings.append(f"{name} — {notice}")
        if local:
            warnings.append(f"{name} — Education stays local.")
            education[source] = local
        if text:
            passages[source] = text
        if source != "primary":
            saved.append(
                dict(
                    filename=name,
                    kind=kind,
                    text="\n".join(filter(None, [text, local])),
                    source_hash=digest,
                )
            )
        withheld = bool(hidden or notice or local or visible.strip() != raw.strip())
        if withheld and not notice and not local:
            warnings.append(f"{name} — Some lines were withheld. Check the reviewed text.")
        sources.append(dict(name=name, text=text, withheld=withheld))
    return (
        dict(
            notes=saved, education=education, passages=passages, restrictions=sorted(restrictions)
        ),
        sources,
        warnings,
    )


def passages_with_wraps(text):
    """Keep a wrapped qualification with the statement it limits."""
    pending = []
    for line in text.splitlines():
        label = key(line.lstrip("# ")).rstrip(":")
        boundary = line.startswith("#") or label in SECTIONS or label.startswith("stack:")
        if pending and (
            boundary
            or re.match(r"^[-*•]\s+", line)
            or (
                line[:1].isupper()
                and (
                    pending[-1].endswith((".", "!", "?")) or not re.match(r"^[-*•]\s+", pending[0])
                )
            )
        ):
            yield "\n".join(pending)
            pending = []
        if boundary:
            yield line
        elif line:
            pending.append(line)
    if pending:
        yield "\n".join(pending)


def batches(passages):
    """Pack complete lines in source order. Never clip a line to fit the model."""
    groups = []
    size = count = 0
    for source, text in passages.items():
        for line in passages_with_wraps(text):
            if len(line) > BATCH_CHARS:
                raise HTTPException(
                    422, "Split long paragraphs into lines of at most 12,000 characters."
                )
            lines = line.count("\n") + 1
            if lines > 150:
                raise HTTPException(422, "Split wrapped passages into at most 150 lines.")
            if not groups or size + len(line) + 1 > BATCH_CHARS or count + lines > 150:
                groups.append({})
                size = count = 0
            count += lines
            group = groups[-1]
            group[source] = f"{group[source]}\n{line}" if source in group else line
            size += len(line) + 1
    if len(groups) > 40:
        raise HTTPException(422, "Narrow the selection to at most 40 batches.")
    return groups


def _local(
    source, index, quote, text, category, context="", kind="bullet", dates=None, parent=None
):
    if len(text) > 450 or len(context) > CLAIM_CONTEXT_LIMIT or len(dates or "") > 100:
        raise HTTPException(
            422,
            f"Split long details (450), contexts ({CLAIM_CONTEXT_LIMIT:,}) or dates (100).",
        )
    return Block(
        id=f"local-{source}-{index}-{category}",
        source=source,
        quote=quote,
        text=text,
        category=category,
        kind=kind,
        context=context,
        dates=dates,
        parent_id=parent,
        verified=True,
    )


def originals(passages, destination, *, education=False):
    """Reuse structured parsing locally. Deep gets all career lines, including these."""
    blocks = []
    for source, text in passages.items():
        try:
            prose, parsed = (text, []) if education else master_experience(text)
        except ValidationError:
            raise HTTPException(422, "Check the length of headings, dates and details.") from None
        ids = {}
        lines = text.splitlines()
        normalized = [clean(line).lstrip("# ") for line in lines]
        cursor = 0
        for i, item in enumerate(parsed):
            # The shared parser normalizes Markdown and adds headings in plain text.
            words = [clean(line).lstrip("# ") for line in item.evidence.splitlines()]
            start = next(
                (n for n in range(cursor, len(lines)) if normalized[n : n + len(words)] == words),
                None,
            )
            if start is None and item.kind == "heading" and item.category == "project":
                # Plain "Additional projects" rows supply both the title and bullet.
                start = next(
                    (
                        n
                        for n in range(cursor, len(lines))
                        if normalized[n].startswith(item.claim_text + ": ")
                    ),
                    None,
                )
                if start is not None:
                    words = []
            if start is None:
                raise HTTPException(422, "Check the source formatting around a role or project.")
            cursor = start + len(words)
            quote = "\n".join(lines[start:cursor]) if words else lines[start]
            block = _local(
                source,
                len(blocks),
                quote,
                item.claim_text,
                item.category,
                item.employer_or_context,
                item.kind or "bullet",
                item.date_range,
                ids.get(item.parent_index),
            )
            ids[i] = block.id
            blocks.append(block)
        category = {"project": "project", "detail": "skill"}.get(destination, "role")
        heading = None
        for line in prose.splitlines() if education else passages_with_wraps(prose):
            label = clean(line).lstrip("# ")
            section = key(label.rstrip(":"))
            if not label or PUBLIC.fullmatch(label):
                continue
            if section in SECTIONS:
                category = (
                    "skill" if section in SKILLS else "project" if section == "projects" else "role"
                )
                heading = None
                continue
            if education:
                blocks.append(_local(source, len(blocks), line, label, "education", "Education"))
                continue
            if line.startswith("#") and category != "skill":
                heading = _local(source, len(blocks), line, label, category, label, "heading")
                blocks.append(heading)
            else:
                kind = "stack" if section.startswith("stack:") else "bullet"
                blocks.append(
                    _local(
                        source,
                        len(blocks),
                        line,
                        label,
                        category,
                        heading.context if heading else "",
                        kind,
                        parent=heading.id if heading else None,
                    )
                )
    return blocks
