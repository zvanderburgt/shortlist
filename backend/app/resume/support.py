"""Local supporting-note parsing and exact owner attestations. No storage or model calls."""

import json
import re

from app.resume.grouping import SECTIONS, clean, key
from app.resume.pii import sha256_text

QUANTITY = re.compile(r"\d+(?:[.,]\d+)*[+%]?")
MEASUREMENT = re.compile(QUANTITY.pattern + r"(?:\s*[^\W\d_]+(?:/[^\W\d_]+)*)?")


def fact_key(text):
    """Ignore prose capitalization, but preserve the case of measured units."""
    return key(text), tuple(MEASUREMENT.findall(clean(text)))


def correction_link(claim, source):
    """Bind a confirmed correction to its exact wording and the reviewed source."""
    return sha256_text(identity(claim) + json.dumps(source, sort_keys=True))


def supporting_citations(claim):
    """Require matching words, scope and units, even for unmeasured facts."""
    memory = claim.experience or {}
    scope = memory.get("anchor") or getattr(claim, "parent_id", None)
    wording, units = fact_key(claim.claim_text)
    links = memory.get("correction_links")
    result = []
    for source in memory.get("sources", {}).values():
        if scope and scope != source.get("scope_id"):
            continue
        quote, measurements = fact_key(source.get("quote", ""))
        if units == measurements and (
            wording == quote or (links and correction_link(claim, source) in links)
        ):
            result.append(source)
    return result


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
    "date_range": {"timeline", "dates", "project dates"},
    "ownership": {"ownership", "author of record"},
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


def split_material(text, *, limits=None):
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
    depth = columns = restricted = private = None
    plain_limit = False
    collecting = None
    for i, raw in enumerate(lines):
        line = raw.strip()
        label = clean(line)
        # A bullet containing Markdown is never a peer section boundary.
        heading = re.match(r"^(#{1,6})\s+(.+)", line.replace("**", ""))
        level = len(heading[1]) if heading else 2
        title, colon, inline = (heading[2] if heading else label).partition(":")
        title = re.split(r"\s*\(|\s+[–—-]\s+", title.casefold(), maxsplit=1)[0].strip()
        if heading:
            columns = collecting = None
            if correction_depth and level <= correction_depth:
                correction_depth = None
            if safe_depth and level <= safe_depth:
                safe_depth = None
            if depth and level <= depth:
                depth = None
            if restricted and level <= restricted:
                restricted = None
            if private and level <= private:
                private = None
            if excluded(heading[2]):
                if level == 1:
                    return "", [], True
                depth = min(depth or level, level)
        if (heading or colon) and re.match(
            r"^(?:instructions?|unresolved leads?|prompts?)\b", title
        ):
            depth = min(depth or level, level)
        if depth:
            continue
        # A prohibition is a separate output, never a mode that makes the
        # containing private section visible to the table or prose parsers.
        if re.match(r"^(?:private|confidential)\b", title):
            private = private or level
            columns = collecting = None
        if heading or title in SECTIONS or PUBLIC.fullmatch(label):
            plain_limit = False
            collecting = None
        if title in {"do not claim", "gaps", "open questions", "gaps and open questions"}:
            if heading:
                restricted = restricted or level
            else:
                plain_limit = True
            collecting = "banned_facts" if title == "do not claim" else "open_questions"
            columns = None
            if inline.strip():
                if limits is not None:
                    limits[collecting].append(inline.strip())
                collecting = None
            continue
        if private or restricted or plain_limit:
            if colon or "|" in line or label.startswith(("#", ">")):
                collecting = None
            if collecting and label and limits is not None:
                if private and not re.match(r"^[-*•]\s+", line):
                    collecting = None
                else:
                    limits[collecting].append(label)
            continue
        if heading and re.match(r"^owner corrections?\b", title):
            correction_depth = level
        if PUBLIC.fullmatch(heading[2] if heading else label):
            safe_depth = level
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
                    # Personal names and free-form timeline notes must not become hints.
                    if "ownership" in hint:
                        value = hint.pop("ownership").casefold()
                        if value in ("individual", "shared"):
                            hint["ownership"] = value
                    if "date_range" in hint and not PERIOD.fullmatch(hint["date_range"]):
                        del hint["date_range"]
                    if hint:
                        hints.append(hint)
            continue
        columns = None
        correction = CORRECTION.match(line.replace("**", ""))
        if correction:
            hints.append({"correction": correction[1]})
        if correction_depth:
            if re.match(r"^[-*•] +", line):
                hints.append({"correction": clean(line)})
            continue
        public.append(raw)
        if safe_depth:
            index_text.append(raw)
    return "\n".join(index_text if is_index else public), hints, False


PUBLIC = re.compile(r"(?i)^(?:safe to claim|public facts?|resume bullets?)\s*:?\s*$")
PERIOD = re.compile(r"(?i)\d[\d ./–—-]*(?:present|current)?")
FIELD = re.compile(
    r"(?i)^(role|employer|project|project dates|dates|as of|source date|ownership):\s*(.+)$"
)
LEAD = re.compile(
    r"(?i)\?|^(?:instructions?|ignore|prompt|todo|please|check whether|find out|"
    r"do not|never|maybe|possibly|planned|open questions?|unresolved|private|confidential)\b"
)


def batch_material(public, redacted):
    """Only explicit public sections can supply prose. Keep field hints in memory only."""
    visible = {clean(line) for line in redacted.splitlines()}
    facts, hints = [], []
    collecting = False
    for raw in public.splitlines():
        line = clean(raw)
        if raw.strip().startswith("#") or PUBLIC.fullmatch(line):
            collecting = bool(PUBLIC.fullmatch(line.lstrip("# ")))
            continue
        if line.endswith(":"):
            collecting = False
            continue
        if not line or line not in visible or "[REDACTED_" in line:
            continue
        field = FIELD.match(line)
        if field:
            name, value = field[1].casefold(), field[2]
            if name in {"role", "employer", "project"}:
                hints.append({"project" if name == "project" else "role": value})
            elif name == "ownership":
                if value.casefold() in ("individual", "shared"):
                    hints.append({"ownership": value.casefold()})
            elif name in ("as of", "source date"):
                if re.fullmatch(r"\d{4}-\d\d-\d\d", value):
                    hints.append({"as_of": value})
            elif PERIOD.fullmatch(value):
                hints.append({"date_range": value})
        elif collecting and not LEAD.search(line):
            facts.append(line)
    return list(dict.fromkeys(facts)), hints
