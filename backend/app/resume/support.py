"""Local supporting-note parsing and exact owner attestations. No storage or model calls."""

import json
import re

from app.resume.grouping import clean
from app.resume.pii import sha256_text


def identity(claim):
    return sha256_text(
        json.dumps(
            [
                str(claim.user_id),
                claim.id,
                str(claim.source_doc_id),
                claim.parent_id,
                (claim.experience or {}).get("anchor"),
                claim.category,
                claim.kind,
                claim.employer_or_context,
                claim.date_range,
                claim.claim_text,
            ]
        )
    )


def independent(claim):
    signature = (claim.experience or {}).get("independent")
    return bool(signature and signature == identity(claim))


def relationship(project, role):
    return sha256_text(identity(project) + identity(role))


EXCLUDED = re.compile(
    r"(?i)\b(?:previous applications?|applications?|application packages?|cover letters?|"
    r"job (?:postings?|descriptions?|ads?)|generated (?:drafts?|resumes?|variants?)|"
    r"variants?|(?:variant |application |build |change |activity )?logs?)\b"
)
LINK = re.compile(r"\[\[([^\]\n]+)\]\]")
CORRECTION = re.compile(
    r"(?i)^>+\s*(?:owner[ -]?)?(?:correction|corrected|clarification|evidence check)"
    r"\b\s*[:–—-]?\s*(.+)$"
)
# Only named fields can become suggestions. Never return a row, adjacent cells or raw notes.
FIELDS = {
    "project": {
        "project",
        "project name",
        "master project",
        "master resume entry",
        "project title",
    },
    "role": {"role", "employer", "company", "role / employer"},
    "reference": {
        "note",
        "project note",
        "file",
        "source",
        "evidence",
        "evidence note",
        "reference",
        "link",
    },
    "fact": {"safe to claim", "safe claim", "public fact", "resume bullet"},
    "correction": {"correction", "owner correction", "corrected wording"},
}


def excluded(label):
    return bool(EXCLUDED.search(re.sub(r"[_-]", " ", label)))


def cells(line):
    # A wiki alias may contain a pipe. It is part of the same cell.
    line = line.strip().removeprefix("|").removesuffix("|")
    parts = LINK.sub(lambda m: m[0].replace("|", "\\|"), line)
    return [clean(c.replace("\\|", "|")) for c in re.split(r"(?<!\\)\|", parts)]


def split_material(text):
    """Separate non-factual sections and private mapping hints before normal redaction."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"(?ms)^[ \t]*(?:```|~~~).*?(?:^[ \t]*(?:```|~~~).*?$|\Z)", "", text)
    text = re.sub(r"(?s)<!--.*?(?:-->|\Z)", "", text)
    text = re.sub(
        r"(?s)-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|\Z)",
        "[REDACTED_KEY]",
        text,
    )
    front = re.match(r"\A\s*---\n(.*?)\n---\s*\n", text, re.S)
    if front:
        if any(excluded(v) for v in re.findall(r"(?im)^type:\s*(.+)$", front[1])):
            return "", [], True
        text = text[front.end() :]
    lines = text.splitlines()
    public, hints, index_text = [], [], []
    is_index = False
    correction_depth = safe_depth = None
    depth = columns = restricted = None
    for i, raw in enumerate(lines):
        line = raw.strip()
        heading = re.match(r"^(#{1,6})\s+(.+)", line)
        if heading:
            level = len(heading[1])
            if correction_depth and level <= correction_depth:
                correction_depth = None
            if safe_depth and level <= safe_depth:
                safe_depth = None
            if re.match(r"(?i)^owner corrections?\b", heading[2]):
                correction_depth = level
            if re.match(r"(?i)^safe to claim\b", heading[2]):
                safe_depth = level
            if depth and level <= depth:
                depth = None
            if restricted and level <= restricted:
                restricted = None
            if re.match(r"(?i)^(?:do not claim|gaps|open questions)\b", heading[2]):
                restricted = min(restricted or level, level)
            if excluded(heading[2]):
                if level == 1:
                    return "", [], True
                depth = min(depth or level, level)
        if depth:
            continue
        if "|" in LINK.sub("", line):
            if (
                i + 1 < len(lines)
                and re.fullmatch(r"[\s|:-]+", lines[i + 1])
                and ("---" in lines[i + 1])
            ):
                headers = {c.casefold() for c in cells(line)}
                # A project index can contain instructions and private context
                # between tables. Only an explicit public section offers prose.
                if {"project", "author of record"} <= headers or {
                    "master resume entry",
                    "project note",
                } <= headers:
                    is_index = True
                columns = [
                    next((k for k, names in FIELDS.items() if c.casefold() in names), None)
                    for c in cells(line)
                ]
            elif columns and not re.fullmatch(r"[\s|:-]+", line):
                values = cells(line)
                if len(columns) == len(values):
                    hint = {k: v for k, v in zip(columns, values, strict=True) if k and v}
                    if hint and not restricted:
                        hints.append(hint)
            continue
        columns = None
        correction = CORRECTION.match(line.replace("**", ""))
        if correction and not restricted:
            hints.append({"correction": correction[1]})
        if correction_depth and not restricted:
            if re.match(r"^[-*•] +", line):
                hints.append({"correction": clean(line)})
            continue
        public.append(raw)
        if restricted or safe_depth:
            index_text.append(raw)
    return "\n".join(index_text if is_index else public), hints, False
