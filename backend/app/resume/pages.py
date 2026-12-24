"""Validate compact skills and replay historical moved introductions."""

import re

from app.resume.assembly import single_skill_line
from app.resume.export import section
from app.resume.writing import QUALIFIED, achievement_line, qualified_context

# Keep each original label attached to its own comma-separated list. Don't shorten
# prose, proficiency lists, parenthetical qualifications or nested categories.
_LABEL = (
    r"languages?|programming languages?|frameworks?|libraries|tools|technologies|"
    r"back[- ]?end|front[- ]?end|web|cloud|infrastructure|platforms?|devops|ci/cd|"
    r"databases?|data|delivery|testing|quality|automation|security|monitoring|observability"
)
_LABELS = re.compile(rf"(?:{_LABEL})(?: (?:and|&|/) (?:{_LABEL}))*", re.I)
_LIMIT = re.compile(
    r"\b(?:only|novice|beginner|limited|exposure|basic|familiar|some|interested|"
    r"studying|learning|currently|conceptual|experimental|introductory|academic|"
    r"personal|school|classroom|practice|training|theory|little|minimal|trial|"
    r"pilot|prototype|project|hobby|mostly|excluding|under|non|except|former|"
    r"beginning|exploring|exploratory|intermediate|proficient|advanced|working|knowledge|"
    r"assistance|supervision|guided|partial|unverified|pending|restricted|outside|cannot|"
    r"familiarity|fundamentals|basics|hobbyist|exploration|developing|theoretical|"
    r"or|but|with|in|for|on|at|by|to|of|since|years?|months?|weeks?)\b",
    re.I,
)
_ITEM = re.compile(
    r"[a-zA-Z.][\w.+#/-]*"
    r"|(?:[A-Z][\w.+#/-]* ){1,3}(?:[A-Z][\w.+#/-]*|pipelines|tests?)"
    r"|(?:unit|contract|integration|contract and integration|end-to-end) (?:tests?|testing)"
    r"|query optimization|performance tuning"
    r"|continuous integration and (?:delivery|deployment) \(CI/CD\)"
)
_GROUP_LIMIT = re.compile(
    r"\b(?:coursework|courses?|tutorials?|labs?|certification|awareness|experience|"
    r"proficiency|rusty|read[- ]only|unconfirmed|unvalidated|self[- ]taught|"
    r"unknown|unsure|tbd|n/a|etc)\b|\.\.\.",
    re.I,
)


def _skill_entries(tools: str) -> list[str] | None:
    """Validate every group, but expose only complete top-level entries for selection."""
    entries = []
    start = depth = 0
    for index, char in enumerate(tools):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return None
        elif char == "," and depth == 0:
            if not tools.startswith(", ", index):
                return None
            entries.append(tools[start:index])
            start = index + 2
    if depth:
        return None
    entries.append(tools[start:])
    for entry in entries:
        if _ITEM.fullmatch(entry):
            continue
        name, _, group = entry.partition(" (")
        if (
            not _ITEM.fullmatch(name)
            or not group.endswith(")")
            or qualified_context(group)
            or _GROUP_LIMIT.search(group)
            or not _skill_entries(group[:-1])
        ):
            return None
    return entries


def _skill_list(row):
    if section(row) != "skill":
        return None
    source = row["originals"][0]["claim_text"]
    label, _, tools = source.partition(": ")
    if (
        len(source) <= 450
        and _LABELS.fullmatch(label)
        and not QUALIFIED.search(source)
        and not _LIMIT.search(source)
        and (entries := _skill_entries(tools))
    ):
        return label, entries
    return None


def valid_skill_edit(item, rows):
    """Replay only ordered subsets of whole entries, with every cited label intact."""
    keys = item.source_ids
    parts = item.text.split(" · ")
    if (
        item.kind != "bullet"
        or not 1 <= len(keys) <= 5
        or len(set(keys)) != len(keys)
        or len(parts) != len(keys)
        or not set(keys) <= rows.keys()
        or not single_skill_line(item.text)
    ):
        return False
    for key, part in zip(keys, parts, strict=True):
        source = _skill_list(rows[key])
        if not source:
            return False
        label, entries = source
        name, _, tools = part.partition(": ")
        selected = _skill_entries(tools)
        remaining = iter(entries)
        if name != label or not selected or not all(t in remaining for t in selected):
            return False
    return len(keys) > 1 or item.text != rows[keys[0]]["originals"][0]["claim_text"]


def intro_source(rows, intro):
    """Identify an achievement even if its introduction was initially optional."""
    if intro and len(intro["source_ids"]) == 1:
        key = intro["source_ids"][0]
        if key in rows and intro["text"] == achievement_line(rows[key]):
            return key
    return None


def move_into_summary(display, summary, key):
    """Keep a dated role and project in view when moving an achievement to the intro."""
    if not key or key not in display or not summary:
        return None
    row = display[key]
    if summary != achievement_line(row):
        return None
    if not any(
        other != key and section(r) == "experience" and r["supports"] == row["supports"]
        for other, r in display.items()
    ):
        return None
    del display[key]
    return key
