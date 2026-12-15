"""Render only reviewed server-side selections, with no model requests."""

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


def render(rows: list[dict], header: ContactHeaderSchema) -> tuple[str, str]:
    contacts = [*header.emails, *header.phones, *header.postal_codes, *header.urls]
    name = header.full_name or "Resume"
    summary = None
    sections: dict[str, list[str]] = {}
    for row in rows:
        if row["id"] == "summary":
            summary = row["proposed_text"]
        else:
            sections.setdefault(row["employer_or_context"], []).append(row["proposed_text"])
    html = HTML.render(name=name, contacts=contacts, summary=summary, sections=sections)
    lines = ["# " + markdown(name)]
    if contacts:
        lines.append(" · ".join(map(markdown, contacts)))
    if summary:
        lines.append(markdown(summary))
    for context, bullets in sections.items():
        lines.extend(["## " + markdown(context), "\n".join("- " + markdown(b) for b in bullets)])
    return "\n\n".join(lines) + "\n", html
