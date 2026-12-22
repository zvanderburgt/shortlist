"""Render only reviewed server-side selections, with no model requests."""

import calendar
import re
from html import escape

from jinja2 import Environment, PackageLoader, StrictUndefined

from app.resume.grouping import SUMMARY
from app.resume.grouping import key as normalized
from app.resume.schemas import ContactHeaderSchema

HTML = Environment(
    loader=PackageLoader("app.resume"), autoescape=True, undefined=StrictUndefined
).get_template("resume.html")


def markdown(value: str) -> str:
    # Dynamic text always follows a heading/list marker or starts a paragraph.
    flat = " ".join(value.split())
    escaped = "".join("\\" + c if c in "\\`*_[]()|~#!" else c for c in flat)
    if escaped.startswith(("- ", "+ ", "=", "---")):
        escaped = "\\" + escaped
    return escape(escaped, quote=False)


def chronology(heading: dict) -> tuple:
    dates = (heading.get("date_range") or "").lower()
    months = {name.lower(): i for i, name in enumerate(calendar.month_abbr) if name}
    stamps = [
        (int(year), int(number) if number else months.get(month[:3], 0))
        for month, year, number in re.findall(r"([a-z]*)\s*((?:19|20)\d\d)(?:-(\d\d)\b)?", dates)
    ]
    return (bool(re.search(r"\b(present|current|now|ongoing)\b", dates)), *reversed(stamps))


def title(heading: dict) -> str:
    parts = [heading.get("date_range")]
    if heading.get("kind") == "heading":
        parts.insert(0, heading["claim_text"])
    if not heading.get("parent_id"):
        parts.insert(0, heading["employer_or_context"])
    return " · ".join(filter(None, parts))


def section(row):
    item, *parents = row["originals"]
    if item.get("kind") == "stack":
        return "stack"
    if item["category"] in ("skill", "education"):
        return item["category"]
    if not parents and not item.get("date_range"):
        context = normalized(item["employer_or_context"])
        if context in SUMMARY:
            return "highlights" if context in {"key achievements", "achievements"} else "summary"
    return "experience"


def layout(rows: list[dict], header: ContactHeaderSchema, approved_summary=None):
    contacts = [*header.emails, *header.phones, *header.postal_codes, *header.urls]
    name = header.full_name or "Resume"
    skills, education, summary, highlights = [], [], [], []
    roles = {}
    for row in sorted(rows, key=lambda r: r["originals"][0].get("kind") == "stack"):
        item = row["originals"][0]
        text = item["claim_text"]
        if item.get("category") == "skill":
            skills.append(text)
        elif item.get("category") == "education":
            education.append(
                " · ".join(
                    dict.fromkeys(
                        filter(None, [item["employer_or_context"], text, item.get("date_range")])
                    )
                )
            )
        else:
            source, *parents = row["originals"]
            kind = section(row)
            if kind in ("summary", "highlights"):
                (summary if kind == "summary" else highlights).append(text)
                continue
            role = parents[-1] if parents else source
            key = role["id"] if parents else row["group"]
            _, bullets, projects = roles.setdefault(key, (role, [], {}))
            if len(parents) == 2:
                project = parents[0]
                _, bullets = projects.setdefault(project["id"], (project, []))
                text = text.removeprefix(project["claim_text"] + ": ") or text
            bullets.append(text)
    sections = []
    if approved_summary or summary:
        sections.append((2, "Summary", [approved_summary] if approved_summary else summary))
    if roles:
        sections.append((2, "Experience", []))
    for role, bullets, projects in sorted(
        roles.values(), key=lambda r: chronology(r[0]), reverse=True
    ):
        sections.append((3, title(role), bullets))
        for project, items in projects.values():
            sections.append((4, title(project), items))
    if highlights:
        sections.append((2, "Key Achievements", highlights))
    if skills:
        sections.append((2, "Technical Skills", skills))
    if education:
        sections.append((2, "Education", education))
    return name, contacts, sections


def render(rows: list[dict], header: ContactHeaderSchema, summary=None) -> tuple[str, str]:
    name, contacts, sections = layout(rows, header, summary)
    html = HTML.render(name=name, contacts=contacts, sections=sections)
    lines = ["# " + markdown(name)]
    if contacts:
        lines.append(" · ".join(map(markdown, contacts)))
    for level, context, bullets in sections:
        lines.append("#" * level + " " + markdown(context))
        if bullets:
            lines.append("\n".join("- " + markdown(b) for b in bullets))
    return "\n\n".join(lines) + "\n", html
