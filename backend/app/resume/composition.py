"""Local checks applied both before model review and when replaying saved prose."""

import re
from typing import Literal

from pydantic import Field, StrictInt

from app.resume import responsibilities
from app.resume.assembly import assessment, fit
from app.resume.export import section
from app.resume.tailoring import ClaimId, Contract
from app.resume.validator import WORD, normalize, prohibited
from app.resume.writing import QUALIFIED, achievement_line, legacy_polish, polish, summary_safe


class Review(Contract):
    supported_indices: list[StrictInt] = Field(max_length=21)
    promote_ids: list[ClaimId] = Field(max_length=3)
    gaps: list[
        Literal[
            "testing",
            "operations",
            "performance",
            "security",
            "collaboration",
            "AI validation",
            "integrations",
            "ownership",
            "data modeling",
        ]
    ] = Field(max_length=9)


# Generate permitted surface forms from the complete source. A subsequence
# check can transfer a verb across objects or drop an actor or measurement.
BUILD = re.compile(r"^(?:Built|Developed) (.+)$", re.I)
LANGUAGE = re.compile(r"^(APIs?|services?|applications?) (?:in|using) ([\w.+#]+)$", re.I)
ACTIVITY = re.compile(
    r"^(?:Built|Developed|Implemented|Managed|Maintained|Tested|Used|Designed) (.+)$", re.I
)
PROTECTED = re.compile(
    r"\d|[%$€£]|\b(?:zero|none|nil|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"team|we|our|they|jointly|collaborated|partnered|sole|solo|independently|"
    r"prototype|pilot|only|under supervision|failed|unsuccessfully)\b",
    re.I,
)


def surface_forms(record, summary):
    raw = record["originals"][0]["claim_text"]
    source = raw.rstrip(".!?")
    edited = legacy_polish(raw).rstrip(".!?")
    # Do not case-fold measured statements (e.g. MB versus Mb).
    yield source
    if edited != source:
        yield edited
    # New edits are complete forms only. Do not use them as inputs for
    # another rewrite or for an inferred summary about part of the object.
    direct = polish(raw).rstrip(".!?")
    if not summary and direct != edited:
        yield direct
    # Swapping the leading verb leaves the entire measurement and actor intact.
    match = BUILD.fullmatch(edited)
    if match:
        alternate = "Built" if edited.lower().startswith("developed ") else "Developed"
        yield f"{alternate} {match[1]}"
    if PROTECTED.search(source) or QUALIFIED.search(source):
        return
    yield edited[:1].lower() + edited[1:]
    role = record["originals"][-1]
    title = None
    if role.get("kind") == "heading" and role.get("category") == "role":
        title = role["claim_text"].split(" · ")[0]
    action = ACTIVITY.fullmatch(edited)
    if not action:
        return
    obj = action[1]
    objects = [obj]
    language = LANGUAGE.fullmatch(obj)
    if language:
        objects.append(f"{language[2]} {language[1]}")
    if match and language:
        for verb in ("Built", "Developed", "built", "developed"):
            yield f"{verb} {objects[-1]}"
    if not summary or re.search(r"\b(?:and|but|while|whereas|by|for)\b|[;:]", obj, re.I):
        return
    for noun in objects:
        yield f"Experience with {noun}"
        if title:
            for prefix in ("focused on", "with experience in"):
                yield f"{title} {prefix} {noun}"


def grounded_clause(clause, record, summary):
    for form in surface_forms(record, summary):
        if clause == form:
            return True
        if summary and not PROTECTED.search(form) and normalize(clause) == normalize(form):
            return True
    return False


def shared_action(text, records):
    """Elide one repeated verb only for two simple, unqualified objects."""
    if (
        len(records) != 2
        or not records[0].get("supports")
        or records[0]["supports"] != records[1].get("supports")
    ):
        return False
    parts = []
    for row in records:
        source = row["originals"][0]["claim_text"].removesuffix(".")
        if QUALIFIED.search(source) or PROTECTED.search(source):
            return False
        match = re.fullmatch(
            r"(Built|Developed|Maintained|Implemented|Tested|Documented) "
            r"([A-Za-z]+(?: [A-Za-z]+){0,2})",
            source,
        )
        if not match or re.search(
            r"\b(?:and|or|for|as|but|with|in|from|on|by|to|of|at|using|during|before|after|via)\b",
            match[2],
            re.I,
        ):
            return False
        parts.append(match.groups())
    (verb, first), (other, second) = parts
    return verb == other and first != second and text == f"{verb} {first} and {second}"


def bound_assertions(text, records, summary):
    # Each combined bullet must preserve a complete assertion per citation.
    # Match whole sources before splitting so internal conjunctions survive.
    if len(records) == 1:
        return grounded_clause(text, records[0], summary)
    if summary:
        sentences = re.split(r"(?<=[.!?])\s+", text)
        return all(
            any(grounded_clause(part.rstrip(".!?"), r, True) for r in records) for part in sentences
        )
    if shared_action(text, records):
        return True
    for form in surface_forms(records[0], False):
        if not text.startswith(form):
            continue
        rest = text[len(form) :]
        # "and" can carry the first subject or qualifier into the next action.
        if rest.startswith(" and ") and (PROTECTED.search(form) or QUALIFIED.search(form)):
            continue
        boundary = re.match(r"(?:[.!?;]\s+| and )", rest)
        if boundary and bound_assertions(rest[boundary.end() :], records[1:], False):
            return True
    return False


def optional_excerpt(item, rows):
    """Allow a first action or a shorter list only after explicit approval."""
    if item.kind != "bullet" or len(item.source_ids) != 1:
        return False
    row = rows[item.source_ids[0]]
    source = row["originals"][0]["claim_text"]
    if section(row) != "experience" or PROTECTED.search(source) or QUALIFIED.search(source):
        return False
    first, *rest = re.split(
        r"(?:; | and )(?=(?:built|developed|maintained|managed|tested|documented|implemented) )",
        source,
        maxsplit=1,
        flags=re.I,
    )
    proposal = item.text.rstrip(".")
    if rest and ACTIVITY.fullmatch(first) and proposal == first:
        return True
    # A list can lose important context even if each retained term is sourced.
    # Keep the leading action and subject, then require whole trailing entries.
    lead, colon, details = source.rstrip(".").partition(": ")
    lead = lead.removesuffix(" administration")
    if not colon or not ACTIVITY.fullmatch(lead) or not proposal.startswith(lead + " "):
        return False
    entries = details.replace(", and ", " and ").split(", ")
    return any(
        proposal.replace(", and ", " and ") == lead + " " + ", ".join(entries[i:])
        for i in range(1, len(entries) - 1)
    )


def admissible(item, rows, banned):
    keys, text = item.source_ids, item.text
    if (
        len(set(keys)) != len(keys)
        or not set(keys) <= rows.keys()
        or not text.isprintable()
        or any(c in text for c in "<>@[]")
        or prohibited(text, banned)
    ):
        return False
    records = [rows[k] for k in keys]
    if item.kind == "bullet":
        if (
            len(keys) > 3
            or any(section(r) not in ("experience", "highlights") for r in records)
            or len({r["group"] for r in records}) != 1
            or (len(keys) > 1 and any(section(r) != "experience" for r in records))
        ):
            return False
    elif any(section(r) in ("education", "stack") or not summary_safe(r) for r in records):
        return False
    sources = [r["originals"][0]["claim_text"] for r in records]
    if text in sources or not WORD.search(text):
        return False
    if item.kind == "summary" and len(records) == 1 and text == achievement_line(records[0]):
        return True
    return bound_assertions(text.rstrip(".!?"), records, item.kind == "summary")


def rewritten(row, text):
    original, *parents = row["originals"]
    return {**row, "originals": [dict(original, claim_text=text), *parents]}


def assemble(ids, rows, edits, header, omissions, requirements, aliases, *, moving=None):
    """Fit combined bullets once but keep all source IDs for reversible revisions."""
    fitted = {k: dict(row) for k, row in rows.items()}
    folded = {}
    intro = None
    for item in edits:
        key, *others = item["source_ids"]
        if item["kind"] == "summary":
            intro = item
            continue
        fitted[key] = rewritten(fitted[key], item["text"])
        for other in others:
            if fitted[other].get("promoted"):
                fitted[key]["promoted"] = True
            folded[other] = key
            del fitted[other]
    if intro:
        intro = {**intro, "source_ids": [folded.get(k, k) for k in intro["source_ids"]]}
    if edits:
        responsibilities.refresh(fitted)
        matches = assessment(requirements, aliases, fitted.values())["required"]["matches"]
        for key, row in fitted.items():
            visible = {key, *row["supports"]}
            row["matches"] = [name for name, hits in matches.items() if visible.intersection(hits)]
    ranked = list(dict.fromkeys(folded.get(k, k) for k in ids))
    if moving:
        # Price the introduction once. Its source still counts toward the
        # selection limit, but cannot earn proof or use space a second time.
        source = moving["source_ids"][0]
        ranked.remove(source)
        saved = fitted.pop(source)
        intro = dict(moving, source_ids=[])
    page = fit(
        ranked,
        fitted,
        header,
        omissions=omissions,
        summary_option=intro,
    )
    if moving:
        fitted[source] = saved
        page.insert(sum(k in page for k in ids[: ids.index(source)]), source)
    for key, target in folded.items():
        if target in omissions:
            omissions[key] = omissions[target]
    selected = []
    for target in page:
        selected.append(target)
        selected.extend(k for k, primary in folded.items() if primary == target)
    return selected, [fitted[k] for k in page], fitted
