"""Render only reviewed server-side selections, with no model requests."""

import calendar
import re
from html import escape

from jinja2 import Environment, PackageLoader, StrictUndefined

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


def render(rows: list[dict], header: ContactHeaderSchema) -> tuple[str, str]:
    contacts = [*header.emails, *header.phones, *header.postal_codes, *header.urls]
    name = header.full_name or "Resume"
    summary = None
    legacy = {}
    roles = {}
    for row in rows:
        text = row["proposed_text"]
        if row["id"] == "summary":
            summary = text
        elif row["originals"][0].get("kind") or row["originals"][0].get("parent_id"):
            source, *parents = row["originals"]
            role = parents[-1] if parents else source
            key = role["id"] if parents else (role["employer_or_context"], role.get("date_range"))
            _, bullets, projects = roles.setdefault(key, (role, [], {}))
            if len(parents) == 2:
                project = parents[0]
                _, bullets = projects.setdefault(project["id"], (project, []))
            bullets.append(text)
        else:
            legacy.setdefault(row["employer_or_context"], []).append(text)
    sections = []
    for role, bullets, projects in sorted(
        roles.values(), key=lambda r: chronology(r[0]), reverse=True
    ):
        sections.append((2, title(role), bullets))
        for project, items in sorted(
            projects.values(), key=lambda p: chronology(p[0]), reverse=True
        ):
            sections.append((3, title(project), items))
    sections.extend((2, context, items) for context, items in legacy.items())
    html = HTML.render(name=name, contacts=contacts, summary=summary, sections=sections)
    lines = ["# " + markdown(name)]
    if contacts:
        lines.append(" · ".join(map(markdown, contacts)))
    if summary:
        lines.append(markdown(summary))
    for level, context, bullets in sections:
        lines.append("#" * level + " " + markdown(context))
        if bullets:
            lines.append("\n".join("- " + markdown(b) for b in bullets))
    return "\n\n".join(lines) + "\n", html
