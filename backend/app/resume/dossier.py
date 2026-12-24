"""Provider inputs for full-context writing, built only from posting() and library()."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field

from app.resume.export import chronology, section
from app.resume.writing import summary_safe

# A heading is never permission to drop the rest of a block. Job boards often
# flatten the description, or put location and work authorization under benefits.
_NOISE_HEADING = re.compile(
    r"about (?:us|the company)|who we are|our (?:mission|values|culture)|"
    r"(?:our |employee )?(?:benefits|perks)(?: (?:and|&) (?:perks|benefits))?|"
    r"what we offer|equal (?:employment )?opportunity(?: statement| employer)?|"
    r"diversity and inclusion|privacy (?:policy|notice)|apply (?:now|here)|"
    r"follow us|learn more|how to apply",
    re.I,
)
_BOILERPLATE = re.compile(
    r"^(?:our mission is to |we are (?:a|the) (?:global )?leading |"
    r".{1,70}? (?:is (?:a|the) (?:global )?leading |is an open-core software company |"
    r"(?:is|are) (?:proud to be )?an equal (?:employment )?opportunity employer\b)|"
    r"we (?:celebrate diversity|do not discriminate|are committed to "
    r"(?:diversity|providing reasonable accommodations))|"
    r"all qualified applicants will receive consideration |"
    r"to request an accommodation|learn more about (?:us|our)\b|follow us on |"
    r"(?:visit|check out) our (?:website|careers page)\b|"
    r"(?:please )?(?:see|read|review) our privacy (?:policy|notice)|"
    r"apply (?:now|here)\b)",
    re.I,
)
_PERK = re.compile(
    r"^(?:(?:we offer|benefits(?: include)?[: ])\s*)?"
    r"(?:(?:competitive|comprehensive|generous|unlimited|paid|free|flexible|full) )*"
    r"(?:(?:benefits|perks)(?:$|:| include\b| package\b)|(?:medical|health|dental|vision)\b.{0,60}"
    r"(?:insurance|coverage|dental|vision|plan|benefits)|"
    r"parental leave|time off|pto\b|vacation|holidays|401\(k\)|retirement savings|"
    r"wellness (?:stipend|benefits)|employee discounts|tuition reimbursement|"
    r"home office stipend|gym membership|snacks)",
    re.I,
)
# Prefer retaining a mixed sentence to silently losing a condition or duty.
_PROTECT = re.compile(
    r"\b(?:you will|you['’]ll|team|role|candidates?|responsibil\w*|duties|"
    r"required?|requires|requirements?|preferred|qualifications?|skills?|must|need|"
    r"experience|build|develop|deliver|design|maintain|collaborate|implement|test|"
    r"work|location|based in|remote|hybrid|on[ -]?site|travel|relocation|"
    r"eligible|eligibility|visa|sponsor\w*|authori[sz]\w*|permit|clearance|"
    r"residen\w*|citizen\w*|time ?zones?|on[ -]?call|ai|llms?|copilot|"
    r"may|might|could|possibly|uncertain|unless|only|except|cannot|no|never|not)\b|"
    r"n['’]t\b",
    re.I,
)
_URL = r"\[REDACTED_URL\]|(?:https?://|www\.)[^\s)\]>]+"
_LINK = re.compile(rf"\[([^\[\]]+)\]\((?:{_URL})\)| ?(?:\((?:{_URL})\)|<(?:{_URL})>)|{_URL}", re.I)
_BULLET = re.compile(r"^(?:[-*•–—]|\d+[.)])\s+")
_ON_CALL = re.compile(r"\bon[\s‐‑–—-]*call\b", re.I)
_TIER = re.compile(
    r"(?:(?:minimum|required|preferred|optional)(?: (?:skills|qualifications|experience))?|"
    r"requirements|must[ -]haves?|nice[ -]to[ -]haves?)",
    re.I,
)


def safe_json(value) -> str:
    return json.dumps(value).replace("<", r"\u003c").replace(">", r"\u003e")


def _without_links(line: str) -> str:
    # Keep descriptive link text, including technology names.
    return _LINK.sub(r"\1", line).strip()


def _noise(text: str, company: str) -> bool:
    label = _BULLET.sub("", text).strip("#*: .")
    if not label or _NOISE_HEADING.fullmatch(label):
        return True
    if company and label.casefold() in {f"about {company}", f"how {company} will support you"}:
        return True
    if not (_BOILERPLATE.match(label) or _PERK.match(label)):
        return False
    return not _PROTECT.search(re.sub(r"^we do not discriminate", "", label, flags=re.I))


def trim_job(job: dict) -> dict:
    """Trim recognizable noise from an already scrubbed posting, without summarizing."""
    company = job["company"].strip().casefold()
    lines = []
    seen = set()
    tier = ""
    for raw in job["description_plain"].splitlines():
        line = _without_links(raw.strip())
        if not line:
            continue
        parts = re.split(r"(?<=[.!?]) +(?=[A-Z•])", line)
        keep = [part for part in parts if not _noise(part, company)]
        if not keep:
            continue
        if len(keep) != len(parts):
            line = " ".join(keep)
        if _TIER.fullmatch(heading := line.strip("#*: ")):
            # Identical wording under two different qualifications may be intentional.
            tier = heading.casefold()
        if _ON_CALL.search(line):
            key = _ON_CALL.sub("on-call", _BULLET.sub("", line)).casefold().rstrip(".")
            key = (tier, " ".join(key.split()))
            if key in seen:
                continue
            seen.add(key)
        lines.append(line)
    return {"title": job["title"], "company": job["company"], "description_plain": "\n".join(lines)}


# Only the serializer may create a heading, citation, field boundary or prompt
# delimiter. Escape the backslash too so the representation stays reversible.
_RESERVED = re.compile(r"[\\\[\]|`<>\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]")


def literal(value: str) -> str:
    return _RESERVED.sub(lambda m: f"\\u{ord(m[0]):04x}", value)


@dataclass
class _Group:
    label: str
    facts: list[dict] = field(default_factory=list)
    children: dict = field(default_factory=dict)


def _heading(item: dict) -> str:
    fields = ["Context", item["employer_or_context"]]
    if item.get("kind") == "heading":
        fields[0] = item["category"].title()
        fields.append(item["claim_text"])
    if item.get("date_range"):
        fields.append(item["date_range"])
    return " | ".join(map(literal, fields))


def _partition(rows):
    """Keep diagnostics and provider input on the same evidence boundary."""
    citable = defaultdict(list)
    positioning = []
    projects = set()
    stacks = defaultdict(list)
    for row in rows.values():
        fact, *parents = row["originals"]
        if fact.get("kind") == "heading" or fact["category"] not in {
            "role",
            "project",
            "metric",
            "skill",
        }:
            continue
        kind = section(row)
        if kind == "summary":
            positioning.append(row)
        elif kind == "stack":
            if (
                parents
                and parents[0]["category"] == "project"
                and fact.get("parent_id") == parents[0]["id"]
            ):
                stacks[parents[0]["id"]].append(row)
        else:
            citable[kind].append(row)
            if parents and parents[0]["category"] == "project":
                projects.add(parents[0]["id"])
    return citable, positioning, {k: v for k, v in stacks.items() if k in projects}


def context_ids(rows: dict) -> set[str]:
    """Local IDs of uncitable rows included in the serialized master."""
    _, positioning, stacks = _partition(rows)
    return {r["id"] for r in positioning} | {r["id"] for group in stacks.values() for r in group}


def master(rows: dict, *, focus: dict | None = None) -> tuple[str, list[str]]:
    """Serialize eligible evidence in document order. Never serialize row metadata."""
    citable, positioning, stacks = _partition(rows)
    # Stable order by the outer role, never by the dates of its projects.
    citable["experience"].sort(key=lambda row: chronology(row["originals"][-1]), reverse=True)

    lines, ids = [], []
    if positioning:
        lines.append("## Positioning (context only)")
        for row in positioning:
            lines.append("- " + literal(row["originals"][0]["claim_text"]))

    def emit(group, level):
        lines.append("#" * level + " " + group.label)
        previous = None
        for row in group.facts:
            if focus is not None:
                topic = focus.get(row["id"], "other")
                if topic != previous:
                    lines.append(f"**{topic.title()}**")
                previous = topic
            ids.append(row["id"])
            flag = "" if summary_safe(row) else "[no summary] "
            lines.append(
                f"- [{literal(row['id'])}] {flag}{literal(row['originals'][0]['claim_text'])}"
            )
        for key, child in group.children.items():
            emit(child, level + 1)
            for stack in stacks.get(key, ()):
                lines.append(
                    "- Stack (context only) | " + literal(stack["originals"][0]["claim_text"])
                )

    for kind, label in (
        ("highlights", "Highlights"),
        ("skill", "Skills"),
        ("experience", "Experience"),
    ):
        if not citable[kind]:
            continue
        root = _Group(label)
        for row in citable[kind]:
            fact, *parents = row["originals"]
            group = root
            if parents:
                for parent in reversed(parents):
                    group = group.children.setdefault(parent["id"], _Group(_heading(parent)))
            else:
                # A bare employer/context does not establish a job title or project.
                key = (row["group"], fact["employer_or_context"], fact.get("date_range"))
                group = group.children.setdefault(key, _Group(_heading(fact)))
            group.facts.append(row)
        emit(root, 2)
    return "\n".join(lines), ids
