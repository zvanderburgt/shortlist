"""Fit the writer's approved lines without sourcing any new prose."""

import json
from collections import defaultdict

from pydantic import Field, StrictInt

from app.prompts.loader import load_prompt
from app.resume import dossier, generation, responsibilities
from app.resume.assembly import PRINT_LIMIT, print_height, validate
from app.resume.composition import rewritten
from app.resume.export import chronology, layout, render, section
from app.resume.schemas import ContactHeaderSchema
from app.resume.tailoring import Contract


def _lines(ids, rows, edits):
    """Replay combined lines at their first citation, exactly as in save_export."""
    display = {k: rows[k] for k in ids}
    sources = {k: [k] for k in ids}
    intro = None
    occupied = set()
    for edit in edits:
        keys = edit["source_ids"]
        if edit["kind"] == "summary":
            if intro:
                raise ValueError("Only one introduction is allowed.")
            intro = edit
            continue
        if (
            len(set(keys)) != len(keys)
            or not set(keys) <= display.keys()
            or occupied.intersection(keys)
        ):
            raise ValueError("Invalid or overlapping draft sources.")
        occupied.update(keys)
        first, *folded = keys
        sources[first] = keys
        display[first] = rewritten(rows[first], edit["text"])
        for key in folded:
            del display[key]
    return display, sources, intro


class Cuts(Contract):
    remove: list[StrictInt] = Field(max_length=51)


def _unique_duties(description, display):
    """Match the full scrubbed posting against the visible, post-review bullets."""
    # Don't reuse or change the private plan, which can include extraction hints,
    # aliases and annotations from before verification.
    visible = {key: row.copy() for key, row in display.items()}
    duties = responsibilities.plan(description, {}, visible, {})
    owners = defaultdict(list)
    for key, row in visible.items():
        for duty in row.get("demonstrations", {}):
            owners[duty].append(key)
    unique = defaultdict(list)
    for duty in duties:
        keys = owners[duty["id"]]
        if duty["kind"] == "work" and len(keys) == 1:
            unique[keys[0]].append({"label": duty["label"], "priority": duty["priority"]})
    return unique


def education(rows):
    return max(
        (k for k, row in rows.items() if section(row) == "education"),
        key=lambda k: chronology(rows[k]["originals"][0]),
        default=None,
    )


class Page:
    """Measure the page and replay Deep's ordered removals. Never rank a line here."""

    def __init__(self, ids, rows, edits, header):
        validate(ids, rows)
        if len(ids) > 50:
            raise ValueError("Select at most 50 sources.")
        if any(section(rows[k]) in ("education", "stack") for k in ids):
            raise ValueError("Only select printable body lines for fitting.")
        self.rows, self.ids, self.edits, self.header = rows, ids, edits, header
        self.display, self.sources, self.intro = _lines(ids, rows, edits)
        self.school = education(rows)
        self.source_limit = 50 - int(self.school is not None)
        self.keys = list(self.display)
        cited = set(self.intro["source_ids"]) if self.intro else set()
        if not cited <= set(ids):
            raise ValueError("Invalid introduction sources.")
        self.dependencies = [
            i for i, k in enumerate(self.keys, 1) if cited.intersection(self.sources[k])
        ]
        self.experience = {
            i for i, k in enumerate(self.keys, 1) if section(self.display[k]) == "experience"
        }
        if not self.experience:
            raise ValueError("Keep at least one visible experience line.")

    def contents(self, removed):
        return [self.display[k] for i, k in enumerate(self.keys, 1) if i not in removed] + (
            [self.rows[self.school]] if self.school is not None else []
        )

    def height(self, removed):
        intro = self.intro["text"] if self.intro and 0 not in removed else None
        return print_height(self.contents(removed), self.header, intro)

    def fits(self, points, omitted=0):
        return points <= PRINT_LIMIT and len(self.ids) - omitted <= self.source_limit

    def request(self, points, description=""):
        unique = _unique_duties(description, self.display)
        lines = []
        headings = defaultdict(list)

        def savings(indices):
            return round(points - self.height(set(indices)), 1)

        def add(index, kind, text, **details):
            lines.append(
                dict(
                    index=index,
                    kind=kind,
                    text=text,
                    saves=savings([index]),
                    **details,
                )
            )

        if self.intro:
            add(0, "summary", self.intro["text"], requires=self.dependencies)
        for i, k in enumerate(self.keys, 1):
            row = self.display[k]
            _, *parents = row["originals"]
            # Use the renderer's actual wording, including project prefix removal.
            _, _, sections = layout([row], ContactHeaderSchema())
            _, _, (text,) = sections[-1]
            if i in self.experience:
                for parent in parents:
                    headings["heading", parent["id"]].append(i)
                if not parents:
                    headings["context", row["group"]].append(i)
            else:
                headings["section", section(row)].append(i)
            add(
                i,
                section(row),
                text,
                sources=len(self.sources[k]),
                context=[label for level, label, _ in sections if level > 2],
                unique_duties=unique[k],
            )
        # An entire role can have just one project. Count that group only once.
        groups = dict.fromkeys(tuple(group) for group in headings.values() if len(group) > 1)
        preview, _ = render(
            list(self.display.values()),
            ContactHeaderSchema(),
            self.intro["text"] if self.intro else None,
        )
        return dict(
            page=dossier.safe_json(preview),
            lines=dossier.safe_json(lines),
            groups=dossier.safe_json(
                [dict(indices=group, saves=savings(group)) for group in groups]
            ),
            cuts=len(lines) - 1,
            overflow=max(0, round(points - PRINT_LIMIT, 2)),
            limit=self.source_limit,
        )

    def _validate_order(self, remove):
        kept = set(range(0 if self.intro else 1, len(self.keys) + 1))
        for index in remove:
            if type(index) is not int or index not in kept:
                raise ValueError("Deep returned invalid removal IDs. Build again.")
            if index in self.dependencies and 0 in kept:
                raise ValueError(
                    "Deep returned a dependency conflict. Remove the introduction "
                    "before its evidence. Build again."
                )
            kept.remove(index)
        if not kept.intersection(self.experience):
            raise ValueError("Deep must keep at least one experience line. Build again.")
        if len(kept) != 1:
            raise ValueError("Deep returned an incomplete removal order for one page. Build again.")

    def fit(self, remove=()):
        removed = set()
        omitted = {}
        points = self.height(removed)
        # Check even the unused tail before applying a single cut. An already
        # fitting offline page needs no order at all.
        if remove or not self.fits(points):
            self._validate_order(remove)
        for index in remove:
            if self.fits(points, len(omitted)):
                break
            removed.add(index)
            if index:
                for k in self.sources[self.keys[index - 1]]:
                    omitted[k] = "Removed by Deep for space"
            points = self.height(removed)
        if not self.fits(points, len(omitted)):
            raise ValueError(
                "Deep's removal order saved too little space for one page. Build again."
            )

        selected = [k for k in self.ids if k not in omitted]
        if self.school is not None:
            selected.append(self.school)
        validate(selected, self.rows)
        active = [
            s
            for s in self.edits
            if (0 not in removed if s["kind"] == "summary" else s["source_ids"][0] not in omitted)
        ]
        return selected, self.contents(removed), active, omitted


async def choose(
    ids, rows, reviewed, header, *, client, uid, model, still_allowed, job_json, audit
):
    page = Page(ids, rows, [s.model_dump() for s in reviewed], header)
    points = page.height(set())
    audit["before_cut_points"] = round(points, 1)
    remove = []
    if not page.fits(points) and (page.intro or len(page.keys) > 1):
        prompt = load_prompt("fit_resume", "v2")
        request = page.request(points, json.loads(job_json)["description_plain"])
        result = await client.complete_structured(
            user_id=uid,
            slot="deep",
            model=model,
            task_type=prompt.task_type,
            messages=prompt.render_messages(job=job_json, **request),
            response_schema=Cuts,
            still_allowed=still_allowed,
            prompt_version=prompt.version,
            prompt_hash=prompt.prompt_hash,
        )
        audit["passes"]["fit"] = generation.usage(result, prompt)
        remove = result.parsed.remove
    selected, _, active, omitted = page.fit(remove)
    audit["removed_intro"] = bool(page.intro and page.intro not in active)
    audit["removed_sources"] = list(omitted)
    for k, reason in omitted.items():
        rows[k]["omission"] = reason
    return selected, [item for item in reviewed if item.model_dump() in active]
