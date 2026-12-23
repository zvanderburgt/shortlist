"""Render only reviewed server-side selections, with no model requests."""

import calendar
import re
from html import escape
from typing import NamedTuple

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


class Line(NamedTuple):
    text: str
    dates: str | None = None

    def __str__(self):
        return " · ".join(filter(None, self))


def heading_line(heading: dict) -> Line:
    parts = []
    if heading.get("kind") == "heading":
        parts.insert(0, heading["claim_text"])
    if not heading.get("parent_id"):
        parts.insert(0, heading["employer_or_context"])
    return Line(" · ".join(filter(None, parts)), heading.get("date_range"))


def title(heading: dict) -> str:
    return str(heading_line(heading))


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


def layout(
    rows: list[dict], header: ContactHeaderSchema, approved_summary=None, *, split_dates=False
):
    # Keep the approved spelling of the first copy, including path case.
    links = {}
    for url in header.urls:
        key = re.sub(r"^https?://", "", url, flags=re.I).removesuffix("/")
        links.setdefault(key, url)
    contacts = list(
        dict.fromkeys([*header.emails, *header.phones, *header.postal_codes, *links.values()])
    )
    name = header.full_name or "Resume"
    skills, education, summary, highlights = [], [], [], []
    roles = {}
    for row in sorted(rows, key=lambda r: r["originals"][0].get("kind") == "stack"):
        item = row["originals"][0]
        text = item["claim_text"]
        if item.get("category") == "skill":
            skills.append(Line(text))
        elif item.get("category") == "education":
            parts = dict.fromkeys(filter(None, [item["employer_or_context"], text]))
            dates = item.get("date_range")
            education.append(Line(" · ".join(parts), dates if dates not in parts else None))
        else:
            source, *parents = row["originals"]
            kind = section(row)
            if kind in ("summary", "highlights"):
                (summary if kind == "summary" else highlights).append(Line(text))
                continue
            role = parents[-1] if parents else source
            key = role["id"] if parents else row["group"]
            _, bullets, projects = roles.setdefault(key, (role, [], {}))
            if len(parents) == 2:
                project = parents[0]
                _, bullets = projects.setdefault(project["id"], (project, []))
                text = text.removeprefix(project["claim_text"] + ": ") or text
            bullets.append(Line(text))
    sections = []
    if approved_summary or summary:
        sections.append(
            (2, Line("Summary"), [Line(approved_summary)] if approved_summary else summary)
        )
    if roles:
        sections.append((2, Line("Experience"), []))
    for role, bullets, projects in sorted(
        roles.values(), key=lambda r: chronology(r[0]), reverse=True
    ):
        sections.append((3, heading_line(role), bullets))
        for project, items in projects.values():
            sections.append((4, heading_line(project), items))
    if highlights:
        sections.append((2, Line("Key Achievements"), highlights))
    if skills:
        sections.append((2, Line("Technical Skills"), skills))
    if education:
        sections.append((2, Line("Education"), education))
    if not split_dates:
        sections = [(level, str(label), list(map(str, items))) for level, label, items in sections]
    return name, contacts, sections


def render(rows: list[dict], header: ContactHeaderSchema, summary=None) -> tuple[str, str]:
    name, contacts, sections = layout(rows, header, summary, split_dates=True)
    html = HTML.render(name=name, contacts=contacts, sections=sections)
    lines = ["# " + markdown(name)]
    if contacts:
        lines.append(" · ".join(map(markdown, contacts)))
    for level, context, bullets in sections:
        lines.append("#" * level + " " + markdown(str(context)))
        if bullets:
            lines.append("\n".join("- " + markdown(str(b)) for b in bullets))
    return "\n\n".join(lines) + "\n", html
