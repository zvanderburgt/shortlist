"""Build a bounded resume from verified source records. Keep source records intact."""

import json
import re
import uuid
from types import SimpleNamespace

from pdfminer.fontmetrics import FONT_METRICS
from pydantic import (
    Field,
    StrictInt,
    ValidationError,
)

from app.jobs.scoring import qualification_coverage
from app.resume.constraints import separate_notes
from app.resume.experience import draft_issue, has_support
from app.resume.export import chronology, layout, section, title
from app.resume.grouping import clean, master_experience, narrative_reference
from app.resume.pii import scrub_resume_pii
from app.resume.support import identity, relationship
from app.resume.tailoring import ClaimId, Contract, lineage
from app.resume.validator import prohibited


class Revision(Contract):
    selected_claim_ids: list[ClaimId] = Field(min_length=1, max_length=50)
    contact_source_doc_id: uuid.UUID | None = None
    approved_suggestions: list[StrictInt] = Field(default_factory=list, max_length=51)


def scrub(text, names):
    text = scrub_resume_pii(text).redacted_text
    for name in sorted(names):
        text = scrub_resume_pii(text, full_name=name).redacted_text
    return text


def signature(c):
    return (c.category, c.kind, c.employer_or_context, c.date_range, c.claim_text)


BULLET = re.compile(r"^[-*•]\s+")


def indent(line):
    return len(line) - len(line.lstrip())


class Source:
    """Reconstruct locally parsed headings and compare extracted prose to whole lines."""

    def __init__(self, document):
        public, _ = separate_notes(document.redacted_text)
        try:
            prose, master = master_experience(public)
            if not master:
                # The extractor trims outer whitespace, including leading indentation.
                prose = public
        except ValidationError:
            prose, master = "", []
        self.prose = prose.strip()
        self.master = set()
        for item in master:
            path = [signature(item)]
            while item.parent_index is not None:
                item = master[item.parent_index]
                path.append(signature(item))
            self.master.add(tuple(path))
        self.lines = [line.expandtabs().rstrip() for line in prose.splitlines() if line.strip()]

    def supports(self, c, claims):
        path = [signature(c)]
        node = c
        while node.parent_id:
            node = claims.get(node.parent_id)
            if not node or len(path) >= 3:
                return False
            path.append(signature(node))
        if tuple(path) in self.master:
            return True
        reference = (getattr(c, "experience", None) or {}).get("passage")
        if reference:
            return not c.parent_id and reference == narrative_reference(self.prose, c)
        # A model quote found elsewhere in the file cannot substantiate this
        # match. The cited words must also occur in the matched source block.
        quote = clean(getattr(c, "original_text", None) or "")
        if c.category == "skill":
            return any(clean(line) == c.claim_text and quote in clean(line) for line in self.lines)
        # Only accept contiguous, unambiguous blocks. Never combine a heading,
        # dates and a bullet found independently elsewhere in the same upload.
        heading = claims.get(c.parent_id) if c.parent_id else c
        if not heading or heading.parent_id:
            return False
        context = heading.employer_or_context
        labels = {context}
        if heading.kind == "heading":
            labels = {
                f"{heading.claim_text} — {context}",
                f"{context} — {heading.claim_text}",
                f"{heading.claim_text} at {context}",
            }
        for i, line in enumerate(self.lines):
            if clean(line).lstrip("# ") not in labels:
                continue
            # A list heading owns only its indented children. Stop at the
            # first indentation change, even when the next employer is a bullet.
            minimum = indent(line) + int(bool(BULLET.match(line.lstrip())))
            start = i + 1
            if heading.date_range:
                if (
                    start >= len(self.lines)
                    or indent(self.lines[start]) < minimum
                    or clean(self.lines[start]) != heading.date_range
                ):
                    continue
                start += 1
            if c.kind == "heading":
                if quote in " ".join(clean(s) for s in self.lines[i:start]):
                    return True
                continue
            if start >= len(self.lines) or indent(self.lines[start]) < minimum:
                continue
            depth = indent(self.lines[start])
            for j in range(start, len(self.lines)):
                if indent(self.lines[j]) != depth:
                    break
                raw = self.lines[j].lstrip()
                if not BULLET.match(raw):
                    if j == start and raw == c.claim_text and quote in raw:
                        return True
                    break
                if clean(raw) == c.claim_text and quote in clean(raw):
                    return True
        return False


def scope(c):
    return c["parent_id"] or json.dumps(
        [c["source_doc_id"], c["employer_or_context"], c["date_range"]]
    )


def project_date_issue(project_period, role_period):
    """Distinguish an early start from incompatible or reversed periods."""
    project_open, *project_dates = chronology({"date_range": project_period})
    role_open, *role_dates = chronology({"date_range": role_period})
    if not project_dates or not role_dates:
        return None

    def earlier(left, right):
        return left[0] < right[0] or (
            left[0] == right[0] and left[1] and right[1] and left[1] < right[1]
        )

    if (
        earlier(project_dates[0], project_dates[-1])
        or earlier(role_dates[0], role_dates[-1])
        or (len(project_dates) > 1 and earlier(project_dates[0], role_dates[-1]))
        or (not role_open and (project_open or earlier(role_dates[0], project_dates[0])))
    ):
        return "invalid"
    if earlier(project_dates[-1], role_dates[-1]):
        return "early_start"
    return None


def early_start_confirmed(project, role):
    confirmation = (project.experience or {}).get("early_start")
    return bool(confirmation and confirmation == relationship(project, role))


def project_dates_fit(project, role):
    issue = project_date_issue(project.date_range, role.date_range)
    return not issue or (issue == "early_start" and early_start_confirmed(project, role))


def source_issue(c, doc_id, documents, sources, by_id):
    memory = getattr(c, "experience", None) or {}
    doc = documents.get(doc_id)
    if issue := draft_issue(c, doc):
        return issue
    if memory.get("approved_role"):
        role = by_id.get(c.parent_id)
        document = documents.get(str(role.source_doc_id)) if role else None
        if (
            not role
            or role.kind != "heading"
            or role.category != "role"
            or role.parent_id
            or role.user_id != c.user_id
            or (
                role.source_doc_id
                and (
                    not document
                    or document.user_id != role.user_id
                    or not (
                        document.confirmed_at or (role.experience or {}).get("approved_excerpt")
                    )
                )
            )
            or c.kind != "heading"
            or c.category != "project"
            or (doc_id and not memory.get("draft_document"))
            or memory.get("anchor")
            or memory["approved_role"] != relationship(c, role)
        ):
            return "Project link changed. Confirm the role, dates and assignment again."
        if not project_dates_fit(c, role):
            if project_date_issue(c.date_range, role.date_range) == "early_start":
                return "Edit the project to confirm the earlier start or correct its dates."
            return "Date conflict. Check the project period against the role dates."
    legacy_manual = not c.provenance and not doc_id and not c.kind and not c.parent_id
    if not legacy_manual and c.provenance not in ("owner", "owner_correction"):
        if not doc or not doc.confirmed_at or doc.user_id != c.user_id:
            return "Source unavailable. Review and confirm the linked document."
        if memory.get("attestation"):
            if memory["attestation"] == [identity(c), doc.redacted_sha256]:
                return None
            return "Source or statement changed. Review the evidence and attest again."
        if doc_id not in sources:
            sources[doc_id] = Source(doc)
        if not sources[doc_id].supports(c, by_id):
            return "No exact evidence in this scope. Relink the source or attest this wording."
    return None


def eligible(claims, documents, preferences, banned, names, *, reasons=None):
    allowed = preferences.get("resume_sources")
    sources = {}
    facts = {}
    anchors = set()
    by_id = {c.id: c for c in claims}
    if reasons is None:
        reasons = {}
    for c in claims:
        doc_id = str(c.source_doc_id) if c.source_doc_id else None
        memory = getattr(c, "experience", None) or {}
        if not getattr(c, "verified_by_user", True) or memory.get("use", "resume") != "resume":
            reasons[c.id] = "Confirm the fact and allow résumé use."
            continue
        if memory.get("support_only") and not has_support(c):
            reasons[c.id] = "Citation missing or conflicting. Review and relink the evidence."
            continue
        if allowed is not None and (doc_id or "manual") not in allowed:
            reasons[c.id] = "Source excluded. Select this source in résumé settings."
            continue
        if issue := source_issue(c, doc_id, documents, sources, by_id):
            reasons[c.id] = issue
            continue
        # An interview answer may cite a nonprinting entry containing contact
        # details. Keep the permission and source checks, never its private text.
        anchors.add(c.id)
        values = [c.claim_text, c.employer_or_context, c.date_range or ""]
        if any(prohibited(v, banned) for v in values):
            reasons[c.id] = "Prohibited wording. Review the source exclusions or correct the fact."
            continue
        if any(
            scrub(v, names) != v or re.search(r"\[REDACTED_|[\x00-\x1f]", v, re.I) for v in values
        ):
            reasons[c.id] = "Remove personal details, redaction markers or control characters."
            continue
        facts[c.id] = {
            "id": c.id,
            "kind": c.kind,
            "parent_id": c.parent_id,
            "category": c.category,
            "claim_text": c.claim_text,
            "employer_or_context": c.employer_or_context,
            "date_range": c.date_range,
            "updated_at": c.updated_at.isoformat(),
            "source_doc_id": doc_id,
            "provenance": c.provenance,
        }
    rows = {}

    # Resolve heading failures before children so the owner sees the parent's remedy.
    def order(pair):
        item = pair[1]
        return int(bool(item["parent_id"])) if item["kind"] == "heading" else 2

    for cid, c in sorted(facts.items(), key=order):
        parent_id = c["parent_id"]
        if parent_id in reasons and reasons[parent_id] != "heading":
            reasons[cid] = "Parent unavailable. " + reasons[parent_id]
            continue
        try:
            parents = lineage(c, facts)
        except ValueError:
            reasons[cid] = "Invalid parent. Check the heading, context and dates."
            continue
        memory = getattr(by_id[cid], "experience", None) or {}
        anchor = memory.get("anchor")
        if anchor and (anchor not in anchors or (parent_id and anchor != parent_id)):
            reasons[cid] = "Linked entry unavailable. Confirm its source and permissions."
            continue
        if parents and any(
            getattr(by_id[p["id"]], "user_id", None) != getattr(by_id[cid], "user_id", None)
            for p in parents
        ):
            reasons[cid] = "Invalid assignment. Choose a heading in your library."
            continue
        if parents and c["source_doc_id"] != parents[0]["source_doc_id"]:
            if not (
                memory.get("approved_role")
                or (
                    anchor == parent_id
                    and (c["source_doc_id"] is None or memory.get("draft_document"))
                )
            ):
                reasons[cid] = "Sources differ. Explicitly link this detail to the heading."
                continue
        # A nested project can bridge documents only through an approved role.
        if len(parents) == 2 and parents[0]["source_doc_id"] != parents[1]["source_doc_id"]:
            if anchor != parent_id or not (getattr(by_id[parent_id], "experience", None) or {}).get(
                "approved_role"
            ):
                reasons[cid] = "Confirm the project’s link to its role and both sources."
                continue
        if c["kind"] == "heading":
            reasons[cid] = "heading"
            continue
        if c["kind"] == "stack" and not parents and not c["source_doc_id"]:
            reasons[cid] = "Orphaned stack. Attach it to a project with a confirmed bullet."
            continue
        row = {"id": cid, "originals": [c, *parents]}
        kind = section(row)
        row["group"] = kind if kind in ("skill", "education") else scope(c)
        row["supports"] = ([p["id"] for p in parents] or [scope(c)]) if kind == "experience" else []
        rows[cid] = row
    groups = {key for row in rows.values() for key in row["supports"]}
    for cid, row in list(rows.items()):
        if section(row) == "stack" and row["group"] not in groups:
            reasons[cid] = "Orphaned stack. Confirm a bullet in the same project."
            del rows[cid]
    return rows


def assessment(requirements, aliases, rows):
    facts = {c["id"]: c for row in rows for c in row["originals"]}
    required, preferred = qualification_coverage(
        requirements.get("required_skills") or [],
        requirements.get("preferred_skills") or [],
        aliases,
        [SimpleNamespace(**c, verified_by_user=True) for c in facts.values()],
        components=True,
    )
    return {"required": required, "preferred": preferred}


def gap_flags(requirements, aliases, rows, display, summary):
    available = assessment(requirements, aliases, rows.values())
    visible_rows = [row for row in display if not summary or section(row) != "summary"]
    if summary:
        # Summary mentions carry no independent employment duration.
        visible_rows.append(
            {"originals": [{"id": None, "category": "skill", "claim_text": summary}]}
        )
    shown = assessment(requirements, aliases, visible_rows)
    flags = []
    for tier, source in available.items():
        visible = shown[tier]
        for item in source["gaps"]:
            flags.append(f"{tier.title()} · no direct match · {item}")
        for item in source["partial"]:
            status = "partial" if item in visible["partial"] else "partial, not shown"
            flags.append(f"{tier.title()} · {status} · {item}")
        for item in source["matches"]:
            if item not in visible["matches"]:
                status = "partially shown" if item in visible["partial"] else "not shown"
                flags.append(f"{tier.title()} · {status} · {item}")
    return flags


def validate(ids, rows):
    if len(ids) != len(set(ids)) or any(cid not in rows for cid in ids):
        raise ValueError("Invalid or duplicate selection. Build the resume again.")
    if not any(section(rows[cid]) == "experience" for cid in ids):
        raise ValueError("Select at least one verified experience bullet.")
    parents = {group for cid in ids for group in rows[cid]["supports"]}
    if any(section(rows[cid]) == "stack" and rows[cid]["group"] not in parents for cid in ids):
        raise ValueError("Include an experience bullet for each selected stack.")


# Arial and Liberation Sans closely match Helvetica's regular and bold advances.
# pdfminer (already used for intake) gives us thousandths of an em without fonts or a browser.
ADVANCES = (FONT_METRICS["Helvetica"][1], FONT_METRICS["Helvetica-Bold"][1])


def _width(text, size, bold=False):
    advances = ADVANCES[bold]
    return size / 1000 * sum(advances.get(ch, 1000 if ord(ch) > 0x2FFF else 600) for ch in text)


def wrapped(text, width, size, bold=False, *, contacts=False):
    """Pack words, or whole contact fields separated by the header's flex gap."""
    gap = 12 if contacts else _width(" ", size, bold)
    lines, used = 1, 0
    for word in text if contacts else text.split():
        length = _width(word, size, bold)
        if used and used + gap + length > width:
            lines += 1
            used = 0
        if length > width:
            # overflow-wrap: anywhere, including long links and identifiers.
            for char in word:
                advance = _width(char, size, bold)
                if used + advance > width:
                    lines += 1
                    used = 0
                used += advance
        else:
            used += length + (gap if used else 0)
    return lines


def _line_count(item, width, size, bold=False):
    if not item.dates:
        return wrapped(item.text, width, size, bold)
    # A date stays beside the first line of its heading, even if the label wraps.
    dates = min(width * 0.4, _width(item.dates, 10.5))
    return max(
        wrapped(item.text, width - dates - 9, size, bold),
        wrapped(item.dates, width * 0.4, 10.5),
    )


# Content dimensions in points after the template's 16 mm margins on all sides.
_MARGIN = 16 * 72 / 25.4
# Chromium rounds sheets and margins to CSS pixels before wrapping. Keep
# the nominal vertical budget so a fractional pixel never buys another row.
_MARGIN_PX = round(16 * 96 / 25.4)
_PRINT_AREA = {
    "Letter": ((8.5 * 96 - 2 * _MARGIN_PX) * 0.75, 792 - 2 * _MARGIN),
    "A4": ((round(210 * 96 / 25.4) - 2 * _MARGIN_PX) * 0.75, 297 * 72 / 25.4 - 2 * _MARGIN),
}


def print_height(rows, header, summary=None, *, paper=None):
    """Estimate text bounds in points, or the fuller page in Letter-equivalent points."""
    name, contacts, sections = layout(rows, header, summary, split_dates=True)

    def measure(width):
        height = wrapped(name, width, 21, True) * 27
        if contacts:
            height += 1.5 + wrapped(contacts, width, 10.5, contacts=True) * 14.25
        for level, label, bullets in sections:
            if level == 2:
                height += 6.75 + 17.25 + 0.75  # Section label and rule.
            else:
                height += (4.5 if level == 3 else 3) + 15 * _line_count(label, width, 11, True)
            for i, bullet in enumerate(bullets):
                height += (2.25 if i else 1.5) + 14.25 * _line_count(bullet, width - 15, 10.5)
        # The outer line boxes extend slightly above and below the PDF text bounds.
        return height - 3

    if paper is not None:
        return measure(_PRINT_AREA[paper][0])
    return max(
        measure(width) * _PRINT_AREA["Letter"][1] / height for width, height in _PRINT_AREA.values()
    )


# Reserve one unexpected line plus the outer line-box leading.
PRINT_LIMIT = _PRINT_AREA["Letter"][1] - 18


def single_skill_line(text):
    """Use the narrower sheet and the same bullet indent as print_height."""
    width = min(w for w, _ in _PRINT_AREA.values()) - 15
    return wrapped(text, width, 10.5) == 1


def editorial_review(rows, output, memory):
    warnings = []
    shown = {r["supports"][-1] for r in output if r["supports"]}
    missing = {}
    for row in rows.values():
        if row["supports"] and row["supports"][-1] not in shown:
            missing[row["supports"][-1]] = title(row["originals"][-1])
    warnings.extend(f"Role omitted · {label}" for label in missing.values())
    for row in output:
        fact, *parents = row["originals"]
        if len(parents) == 2:
            project, role = parents
            dates = [chronology(item)[1:] for item in parents]
            if (
                all(dates)
                and dates[0][-1] < dates[1][-1]
                and not early_start_confirmed(memory[project["id"]], memory[role["id"]])
            ):
                warnings.append(f"Check project start against role dates · {title(project)}")
        text = fact["claim_text"]
        if re.search(r"\band lead development of\b", text):
            warnings.append(f"Check verb tense · {title(parents[0] if parents else fact)}")
        for count, noun, items in re.findall(
            r"\b(\d+) (departments|teams|locations|vendors) \(([^()]+)\)", text, re.I
        ):
            if "," in items and len(re.split(r",\s*(?:and )?| and ", items)) != int(count):
                warnings.append(f"Check the count of {noun} against the listed names")
    return list(dict.fromkeys(warnings))
