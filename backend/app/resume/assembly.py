"""Build a bounded resume from verified source records. Keep source records intact."""

import json
import re
import uuid
from types import SimpleNamespace

from pdfminer.fontmetrics import FONT_METRICS
from pydantic import (
    Field,
    PrivateAttr,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

from app.jobs.scoring import contains, qualification_coverage
from app.resume.constraints import separate_notes
from app.resume.export import chronology, layout, section, title
from app.resume.grouping import clean, master_experience
from app.resume.pii import scrub_resume_pii
from app.resume.schemas import ContactHeaderSchema
from app.resume.support import independent, relationship
from app.resume.tailoring import ClaimId, Contract, lineage
from app.resume.validator import prohibited
from app.resume.writing import FollowUp, Suggestion


class Selection(Contract):
    selected_claim_ids: list[ClaimId] = Field(min_length=1, max_length=20)
    composition: list[Suggestion] = Field(default_factory=list, max_length=21)
    suggestions: list[Suggestion] = Field(default_factory=list, max_length=21)
    follow_ups: list[FollowUp] = Field(default_factory=list, max_length=3)

    _proposal_count: int = PrivateAttr(default=0)

    @property
    def proposal_count(self):
        return self._proposal_count

    @model_validator(mode="wrap")
    @classmethod
    def count_proposals(cls, data, handler):
        result = handler(data)
        if isinstance(data, dict):
            items = data.get("composition", [])
            result._proposal_count = len(items) if isinstance(items, list) else 1
        return result

    @field_validator("suggestions", "composition", "follow_ups", mode="before")
    @classmethod
    def optional_items(cls, items, info):
        model, limit = (Suggestion, 21) if info.field_name != "follow_ups" else (FollowUp, 3)
        valid = []
        for item in items[:limit] if isinstance(items, list) else []:
            try:
                valid.append(model.model_validate(item))
            except ValidationError:
                continue  # Optional writing must not invalidate a usable selection.
        return valid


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
        self.master = {signature(item): item.parent_index is not None for item in master}
        self.lines = [line.expandtabs().rstrip() for line in prose.splitlines() if line.strip()]

    def supports(self, c, claims):
        if signature(c) in self.master:
            return bool(c.parent_id) == self.master[signature(c)]
        if c.category == "skill":
            return any(clean(line) == c.claim_text for line in self.lines)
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
                return True
            if start >= len(self.lines) or indent(self.lines[start]) < minimum:
                continue
            depth = indent(self.lines[start])
            for j in range(start, len(self.lines)):
                if indent(self.lines[j]) != depth:
                    break
                raw = self.lines[j].lstrip()
                if not BULLET.match(raw):
                    if j == start and raw == c.claim_text:
                        return True
                    break
                if clean(raw) == c.claim_text:
                    return True
        return False


def scope(c):
    return c["parent_id"] or json.dumps(
        [c["source_doc_id"], c["employer_or_context"], c["date_range"]]
    )


def eligible(claims, documents, preferences, banned, names):
    allowed = preferences.get("resume_sources")
    sources = {}
    facts = {}
    anchors = set()
    by_id = {c.id: c for c in claims}
    for c in claims:
        doc_id = str(c.source_doc_id) if c.source_doc_id else None
        memory = getattr(c, "experience", None) or {}
        if not getattr(c, "verified_by_user", True) or memory.get("use", "resume") != "resume":
            continue
        if memory.get("support_only") and not memory.get("sources") and not independent(c):
            continue
        if allowed is not None and (doc_id or "manual") not in allowed:
            continue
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
                        or not document.confirmed_at
                        or document.user_id != role.user_id
                    )
                )
                or c.kind != "heading"
                or c.category != "project"
                or doc_id
                or memory.get("anchor")
                or memory["approved_role"] != relationship(c, role)
            ):
                continue
        legacy_manual = not c.provenance and not doc_id and not c.kind and not c.parent_id
        if not legacy_manual and c.provenance not in ("owner", "owner_correction"):
            doc = documents.get(doc_id)
            if not doc or not doc.confirmed_at:
                continue
            if doc_id not in sources:
                sources[doc_id] = Source(doc)
            if not sources[doc_id].supports(c, by_id):
                continue
        # An interview answer may cite a nonprinting entry containing contact
        # details. Keep the permission and source checks, never its private text.
        anchors.add(c.id)
        values = [c.claim_text, c.employer_or_context, c.date_range or ""]
        if any(
            scrub(v, names) != v
            or prohibited(v, banned)
            or re.search(r"\[REDACTED_|[\x00-\x1f]", v, re.I)
            for v in values
        ):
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
    for cid, c in facts.items():
        if c["kind"] == "heading":
            continue
        try:
            parents = lineage(c, facts)
        except ValueError:
            continue
        # Owner answers can cite a verified heading without pretending to come from its file.
        anchor = (getattr(by_id[cid], "experience", None) or {}).get("anchor")
        if anchor and (anchor not in anchors or (c["parent_id"] and anchor != c["parent_id"])):
            continue
        if parents and any(
            getattr(by_id[p["id"]], "user_id", None) != getattr(by_id[cid], "user_id", None)
            for p in parents
        ):
            continue
        if anchor and anchor == c["parent_id"] and c["source_doc_id"] is None:
            if len({p["source_doc_id"] for p in parents}) > 1 and not (
                getattr(by_id[anchor], "experience", None) or {}
            ).get("approved_role"):
                continue
        elif any(p["source_doc_id"] != c["source_doc_id"] for p in parents):
            continue
        if c["kind"] == "stack" and not parents and not c["source_doc_id"]:
            continue
        rows[cid] = {
            "id": cid,
            "originals": [c, *parents],
        }
        row = rows[cid]
        kind = section(row)
        row["group"] = kind if kind in ("skill", "education") else scope(c)
        row["supports"] = ([p["id"] for p in parents] or [scope(c)]) if kind == "experience" else []
    groups = {key for row in rows.values() for key in row["supports"]}
    return {k: r for k, r in rows.items() if section(r) != "stack" or r["group"] in groups}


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


def strongest(rows):
    """Best eligible bullet per distinct task, independent of the input limits."""
    best = {}
    for key, row in rows.items():
        for task, detail in row.get("demonstrations", {}).items():
            choice = (-detail, len(row["originals"][0]["claim_text"]), key)
            if task not in best or choice < best[task]:
                best[task] = choice
    return list(dict.fromkeys(best[t][-1] for t in sorted(best, key=task_priority)))


def task_priority(task):
    if task.startswith("required-work-"):
        return 0
    return 1 if task.startswith("preferred-work-") else 2


def candidates(rows, score, job, *, title_text=None):
    priorities = {}
    for index, group in enumerate(("required", "preferred")):
        for level in ("matches", "partial"):
            label = "partial match" if level == "partial" else "match"
            for ids in score.get(group, {}).get(level, {}).values():
                for cid in ids:
                    priorities.setdefault(
                        cid,
                        (2 * index + int(level == "partial"), f"{group.title()} skill · {label}"),
                    )
    words = set(re.findall(r"[\w+#.]+", job.casefold()))
    title_words = set(re.findall(r"[\w+#.]+", (title_text or job).casefold()))
    relevant_words = words - set(
        "with from that this into your will using have work working more across team their "
        "including other".split()
    )
    stacks = {}
    for row in rows.values():
        row["rank"], row["reason"] = priorities.get(row["id"], (4, None))
        if section(row) == "stack":
            fact = row["originals"][0]
            stacks.setdefault(row["group"], []).append(fact["claim_text"])
        if section(row) == "stack" and row["id"] in priorities:
            priorities[row["group"]] = min(
                priorities.get(row["group"], (4, "")), priorities[row["id"]]
            )
    pool = []
    for row in rows.values():
        if section(row) in ("stack", "education"):
            continue
        c, *parents = row["originals"]
        rank, reason = min(
            priorities.get(k, (4, "Role relevance")) for k in [c["id"], *row["supports"]]
        )
        row["reason"] = reason
        overlap = len(words.intersection(re.findall(r"[\w+#.]+", c["claim_text"].casefold())))
        if section(row) == "skill":
            label, sep, _ = c["claim_text"].partition(":")
            row["specialty"] = bool(
                sep
                and set(re.findall(r"[\w+#.]+", label.casefold()))
                & title_words - {"and", "the", "of", "for", "in", "skills", "tools"}
            )
        terms = set(re.findall(r"[a-z+#]{4,}", c["claim_text"].casefold()))
        row["overlap"] = len(terms & relevant_words)
        row["matches"] = [
            name
            for name, matches in score.get("required", {}).get("matches", {}).items()
            if set(matches).intersection([c["id"], *row["supports"]])
        ]
        pool.append((rank, -overlap, row))
    reserved = {key: i for i, key in enumerate(strongest(rows))}
    pool.sort(key=lambda x: (reserved.get(x[2]["id"], len(reserved)), *x[:2]))
    # Reserve capacity for each section even when the other has many matches.
    result = []
    counts = {"skill": 0, "experience": 0}
    remaining = {"skill": 12000, "experience": 36000}
    for _, _, row in pool:
        kind = section(row)
        c, *parents = row["originals"]
        candidate = {
            "id": c["id"],
            "section": kind,
            "text": c["claim_text"],
            "context": [title(p) for p in reversed(parents)] or [title(c)],
        }
        if row["group"] in stacks:
            candidate["stack"] = stacks[row["group"]][0]
        size = len(str(candidate))
        kind = "skill" if kind == "skill" else "experience"
        if counts[kind] >= (30 if kind == "skill" else 90) or size > remaining[kind]:
            continue
        remaining[kind] -= size
        counts[kind] += 1
        result.append(candidate)
    return result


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


def repeated(left, right):
    """Avoid collapsing work at different employers or with distinct metrics."""
    if section(right) == "highlights" and section(left) == "experience":
        left, right = right, left
    if section(left) == "summary" or section(right) not in ("experience", "highlights"):
        return False
    if section(left) == "experience" and left["group"] != right["group"]:
        return False
    a, b = (r["originals"][0]["claim_text"].casefold() for r in (left, right))
    if a == b:
        return True
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    words = [
        set(re.findall(r"\b\w{4,}\b", t)) - {"with", "that", "from", "using", "into"}
        for t in (a, b)
    ]
    shared = len(words[0] & words[1])
    same_opening = a.split()[:3] == b.split()[:3]
    return (shared >= 4 and shared >= 0.75 * min(map(len, words))) or (
        section(left) == "highlights" and same_opening and shared >= 6
    )


def _work_value(keys, rows):
    """Count each responsibility once, keeping the most specific example."""
    proof = {}
    for key in keys:
        for task, detail in rows[key].get("demonstrations", {}).items():
            proof[task] = max(proof.get(task, 0), detail)
    counts = [0, 0, 0]
    for task in proof:
        counts[task_priority(task)] += 1
    return (*counts, sum(proof.values()))


def _improve_projects(selected, experience, rows, header, intro, protected, omissions):
    """Exchange a bullet or project for one or two stronger examples, pricing headings too."""
    ranks = {k: i for i, k in enumerate(experience)}
    options = list(dict.fromkeys([*experience, *strongest(rows)]))
    groups = {}
    for key in options:
        if rows[key].get("demonstrations") and key not in selected:
            groups.setdefault(rows[key]["group"], []).append(key)

    def role(key):
        return rows[key]["supports"][-1]

    def rank(key):
        return (not rows[key].get("promoted"), ranks.get(key, len(ranks)))

    # Each pass must improve the distinct coverage or the strength of its evidence.
    # Try the strongest remaining projects first and reprice after each exchange.
    for group in sorted(groups.values(), key=lambda g: _work_value(g, rows), reverse=True):
        current = _work_value(selected, rows)
        incoming = []
        for _ in range(min(2, len(group))):
            key = min(
                group,
                key=lambda k: (
                    tuple(-v for v in _work_value(selected + incoming + [k], rows)),
                    rank(k),
                    len(rows[k]["originals"][0]["claim_text"]),
                    k,
                ),
            )
            group.remove(key)
            incoming.append(key)
        if _work_value(selected + incoming, rows) <= current:
            continue
        outgoing = {}
        for key in selected:
            if section(rows[key]) == "experience":
                outgoing.setdefault(rows[key]["group"], []).append(key)
        roles = {role(k) for group_keys in outgoing.values() for k in group_keys}
        choices = [[], *([k] for keys in outgoing.values() for k in keys)]
        choices.extend(keys for keys in outgoing.values() if len(keys) > 1)
        additions = [incoming]
        if len(incoming) > 1:
            additions.extend([k] for k in incoming)
        best, replacement = None, None
        for remove in choices:
            if protected.intersection(remove):
                continue
            kept = [k for k in selected if k not in remove]
            for add in additions:
                trial = kept + add
                value = _work_value(trial, rows)
                if value <= current or len(trial) > 50:
                    continue
                if not roles <= {role(k) for k in trial if rows[k]["supports"]}:
                    continue
                if any(
                    repeated(rows[k], rows[other])
                    for i, k in enumerate(add)
                    for other in kept + add[:i]
                ):
                    continue
                height = print_height([rows[k] for k in trial], header, intro)
                if height > PRINT_LIMIT:
                    continue
                priority = tuple(sorted(rank(k) for k in trial if section(rows[k]) == "experience"))
                score = (tuple(-v for v in value), len(remove), priority, height)
                if best is None or score < best:
                    best, replacement = score, trial
        if replacement:
            for key in set(selected) - set(replacement):
                omissions[key] = "Page limit"
            for key in set(replacement) - set(selected):
                omissions.pop(key, None)
                rows[key]["reason"] = "Demonstrated responsibility"
            selected[:] = replacement
        else:
            for key in incoming:
                omissions.setdefault(key, "Page limit")


def ranked_skills(ids, rows):
    # Skills keep their own section and their existing qualification ranking.
    skills = [k for k in ids if section(rows[k]) == "skill"]
    skills.extend(
        k
        for k, r in rows.items()
        if section(r) == "skill" and (r.get("rank") == 0 or r.get("specialty")) and k not in ids
    )
    skills.sort(
        key=lambda k: (
            not rows[k].get("specialty"),
            not rows[k].get("promoted"),
            rows[k].get("rank", 4),
        )
    )
    return skills


def single_skill_line(text):
    """Use the narrower sheet and the same bullet indent as print_height."""
    width = min(w for w, _ in _PRINT_AREA.values()) - 15
    return wrapped(text, width, 10.5) == 1


def fit(ids, rows, header=None, *, omissions=None, summary_option=None):
    """Balance coverage, model priority and incremental height. Stacks use remaining space."""
    validate(ids, rows)
    omissions = {} if omissions is None else omissions
    header = header or ContactHeaderSchema()
    first = next(k for k in ids if section(rows[k]) == "experience")
    education = sorted(
        (k for k, r in rows.items() if section(r) == "education"),
        key=lambda k: (-rows[k].get("rank", 4), chronology(rows[k]["originals"][0])),
        reverse=True,
    )
    skills = ranked_skills(ids, rows)
    selected = []
    summary_text = None

    def add(key, reason=None):
        if key in selected or len(selected) >= 50:
            return False
        trial = [rows[k] for k in [*selected, key]]
        if selected and print_height(trial, header, summary_text) > PRINT_LIMIT:
            omissions[key] = "Page limit"
            return False
        selected.append(key)
        if reason and rows[key].get("reason") in (None, "Role relevance"):
            rows[key]["reason"] = reason
        return True

    add(first)
    for k in education:
        if add(k, "Verified education"):
            break
    # Protect the best evidence from distinct roles before adding more
    # detail to one project. Recover directly matched earlier roles too.
    experience = [k for k in ids if section(rows[k]) == "experience"]
    alternatives = sorted(
        (
            k
            for k, r in rows.items()
            if section(r) == "experience"
            and (
                r.get("demonstrations")
                or r.get("matches")
                or (len(r["originals"]) > 1 and r.get("overlap", 0) >= 2)
            )
        ),
        key=lambda k: (
            _work_value([k], rows),
            len(rows[k].get("matches", [])),
            rows[k].get("overlap", 0),
        ),
        reverse=True,
    )

    def temporary(k):
        role = rows[k]["originals"][-1]
        return bool(re.search(r"\b(?:summer|intern|internship|student)\b", title(role), re.I))

    roles = {
        rows[k]["supports"][-1]
        for k in experience
        if k == first or not temporary(k) or rows[k].get("matches") or rows[k].get("promoted")
    }
    for key in alternatives:
        if temporary(key) and not rows[key].get("matches"):
            continue
        role = rows[key]["supports"][-1]
        if key not in experience and role not in roles and len(roles) < 3:
            experience.append(key)
            roles.add(role)
    represented = {rows[first]["supports"][-1]}

    if skills:
        add(skills[0], "Relevant skill")
    for k in experience:
        role = rows[k]["supports"][-1]
        if temporary(k) and not rows[k].get("promoted") and not rows[k].get("matches"):
            continue
        if role not in represented and len(represented) < 3 and add(k, "Career history"):
            represented.add(role)
    for k in skills:
        if sum(section(rows[i]) == "skill" for i in selected) >= 3:
            break
        add(k, "Relevant skill")

    # Reserve the cited introduction and its evidence before optional detail.
    if summary_option:
        sources = summary_option["source_ids"]
        extra = [k for k in dict.fromkeys(sources) if k not in selected]
        intro = summary_option["text"]
        if (
            all(k in ids or k in skills for k in extra)
            and print_height([rows[k] for k in selected + extra], header, intro) <= PRINT_LIMIT
        ):
            selected.extend(extra)
            summary_text = intro

    # Recalculate marginal value after each addition. A second bullet in an
    # existing project costs less space than a whole new project heading.
    optional = [
        k
        for k in experience
        if temporary(k) and not rows[k].get("matches") and not rows[k].get("promoted")
    ]
    pending = [k for k in experience if k not in optional and k not in selected]
    pending.extend(
        k
        for k in ids
        if k not in selected
        and (
            section(rows[k]) == "summary"
            or (section(rows[k]) == "highlights" and rows[k].get("promoted"))
        )
    )
    while pending:
        shown = [rows[k] for k in selected]
        covered = {
            m for row in shown if section(row) == "experience" for m in row.get("matches", [])
        }
        height = print_height(shown, header, summary_text)

        def value(k, shown=shown, covered=covered, height=height):
            row = rows[k]
            extra = print_height([*shown, row], header, summary_text) - height
            gain = len(set(row.get("matches", [])) - covered)
            priority = 1 / (1 + (ids.index(k) if k in ids else len(ids)) / 10)
            if row.get("promoted"):
                priority += 3
            proof = _work_value([*selected, k], rows)
            if row.get("demonstrations"):
                return proof, priority, -extra
            return proof, (2 * gain + priority) / (60 + extra), -extra

        k = max(pending, key=value)
        pending.remove(k)
        if any(repeated(rows[k], row) for row in shown):
            omissions[k] = "Similar accomplishment already included"
        else:
            add(k)
    _improve_projects(
        selected,
        experience,
        rows,
        header,
        summary_text,
        set(summary_option["source_ids"]) if summary_text else set(),
        omissions,
    )
    for k in ids:
        if section(rows[k]) == "highlights" and k not in selected:
            if any(repeated(rows[k], rows[i]) for i in selected):
                omissions[k] = "Similar accomplishment already included"
            else:
                add(k)
    for k in skills:
        add(k, "Relevant skill")
    for k in optional:
        if k not in selected:
            if any(repeated(rows[k], rows[i]) for i in selected):
                omissions[k] = "Similar accomplishment already included"
            else:
                add(k)
    groups = {g for k in selected for g in rows[k]["supports"]}
    stacks = [k for k, r in rows.items() if section(r) == "stack" and r["group"] in groups]
    for k in sorted(stacks, key=lambda key: rows[key].get("rank", 4)):
        group = rows[k]["group"]
        shown = " ".join(
            rows[i]["originals"][0]["claim_text"]
            for i in selected
            if group in rows[i]["supports"] or rows[i]["group"] == group
        )
        stack = rows[k]["originals"][0]["claim_text"]
        tools = re.split(r"[,·;]", stack.removeprefix("Stack:"))
        if any(t.strip() and not contains(shown, t) for t in tools):
            add(k, "Supporting project stack")
    # Preserve model order within roles while leading skills with the specialization.
    ordered = [k for k in ids if k in selected] + [k for k in selected if k not in ids]
    skill_order = iter(k for k in skills if k in selected)
    return [next(skill_order) if k in skills else k for k in ordered]


def editorial_review(rows, output):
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
            if all(dates) and dates[0][-1] < dates[1][-1]:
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
