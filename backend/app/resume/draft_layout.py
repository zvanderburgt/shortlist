"""Fit the writer's approved lines without sourcing any new prose."""

from pydantic import Field, StrictInt

from app.prompts.loader import load_prompt
from app.resume import dossier, generation
from app.resume.assembly import PRINT_LIMIT, print_height, validate
from app.resume.composition import rewritten
from app.resume.export import chronology, render, section, title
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
    remove: list[StrictInt] = Field(min_length=1, max_length=51)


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
        self.rows, self.ids, self.edits, self.header = rows, ids, edits, header
        self.display, self.sources, self.intro = _lines(ids, rows, edits)
        self.school = education(rows)
        self.keys = list(self.display)
        self.dependencies = set(self.intro["source_ids"]) if self.intro else set()
        if not self.dependencies <= set(ids):
            raise ValueError("Invalid introduction sources.")

    def contents(self, removed):
        return [self.display[k] for i, k in enumerate(self.keys, 1) if i not in removed] + (
            [self.rows[self.school]] if self.school else []
        )

    def height(self, removed):
        intro = self.intro["text"] if self.intro and 0 not in removed else None
        return print_height(self.contents(removed), self.header, intro)

    def request(self, points):
        lines = []

        def add(index, kind, text, **details):
            lines.append(
                dict(
                    index=index,
                    kind=kind,
                    text=text,
                    saves=round(points - self.height({index}), 1),
                    **details,
                )
            )

        if self.intro:
            add(
                0,
                "summary",
                self.intro["text"],
                requires=[
                    i
                    for i, k in enumerate(self.keys, 1)
                    if self.dependencies.intersection(self.sources[k])
                ],
            )
        for i, k in enumerate(self.keys, 1):
            row = self.display[k]
            source, *parents = row["originals"]
            add(
                i,
                section(row),
                source["claim_text"],
                sources=len(self.sources[k]),
                context=[title(p) for p in reversed(parents)] or [source["employer_or_context"]],
            )
        preview, _ = render(
            list(self.display.values()),
            ContactHeaderSchema(),
            self.intro["text"] if self.intro else None,
        )
        return dict(
            page=dossier.safe_json(preview),
            lines=dossier.safe_json(lines),
            overflow=max(0, round(points - PRINT_LIMIT, 2)),
            limit=50 - int(bool(self.school)),
        )

    def fit(self, remove=()):
        valid = set(range(0 if self.intro else 1, len(self.keys) + 1))
        if len(set(remove)) != len(remove) or not set(remove) <= valid:
            raise ValueError("Deep returned invalid removal choices. Build again.")
        removed = set()
        omitted = {}
        for index in [None, *remove]:
            if index is not None:
                removed.add(index)
                if index:
                    for k in self.sources[self.keys[index - 1]]:
                        omitted[k] = "Removed by Deep for space"
            if 0 not in removed and self.dependencies.intersection(omitted):
                raise ValueError("Deep removed evidence needed by the introduction. Build again.")
            selected = [k for k in self.ids if k not in omitted]
            if self.school and self.school not in selected:
                selected.append(self.school)
            if len(selected) <= 50 and self.height(removed) <= PRINT_LIMIT:
                validate(selected, self.rows)
                active = [
                    s
                    for s in self.edits
                    if (
                        0 not in removed
                        if s["kind"] == "summary"
                        else s["source_ids"][0] not in omitted
                    )
                ]
                return selected, self.contents(removed), active, omitted
        raise ValueError("Deep's choices did not fit on one page. Retry or use the standard build.")


async def choose(
    ids, rows, reviewed, header, *, client, uid, model, still_allowed, job_json, audit
):
    page = Page(ids, rows, [s.model_dump() for s in reviewed], header)
    points = page.height(set())
    audit["before_cut_points"] = round(points, 1)
    remove = []
    if points > PRINT_LIMIT or len(ids) + int(bool(page.school)) > 50:
        prompt = load_prompt("fit_resume", "v1")
        result = await client.complete_structured(
            user_id=uid,
            slot="deep",
            model=model,
            task_type=prompt.task_type,
            messages=prompt.render_messages(job=job_json, **page.request(points)),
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
