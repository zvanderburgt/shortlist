"""Provider inputs for full-context writing, built only from posting() and library()."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field

from app.resume.export import chronology, section
from app.resume.writing import summary_safe


def safe_json(value) -> str:
    return json.dumps(value).replace("<", r"\u003c").replace(">", r"\u003e")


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
