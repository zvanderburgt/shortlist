"""Fit the writer's approved lines without sourcing any new prose."""

from app.resume import responsibilities
from app.resume.assembly import PRINT_LIMIT, print_height, validate
from app.resume.composition import rewritten
from app.resume.export import chronology, section
from app.resume.schemas import ContactHeaderSchema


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


def _required_work(line, records):
    """Recheck duties against the edited wording if local matching rules are available."""
    if "_criteria" in line and line is not records[0]:
        updated = dict(line)
        responsibilities.refresh({line["id"]: updated})
        records = [updated]
    return {
        task
        for row in records
        for task in row.get("demonstrations", {})
        if task.startswith("required-work-")
    }


def fit(
    ids: list[str], rows: dict, edits: list[dict], header: ContactHeaderSchema
) -> tuple[list[str], list[dict], list[dict], dict]:
    """Return reversible source selection, display rows, active edits and omissions."""
    validate(ids, rows)
    if len(ids) > 50:
        raise ValueError("Select at most 50 sources.")
    display, sources, intro = _lines(ids, rows, edits)

    kinds = {k: section(row) for k, row in display.items()}
    roles = {}
    for k, kind in kinds.items():
        if kind == "experience":
            roles.setdefault(display[k]["supports"][-1], []).append(k)

    def page(keys):
        return [row for k, row in display.items() if k in keys]

    def fits(keys, summary=None):
        return (
            sum(len(sources[k]) for k in keys) <= 50
            and print_height(page(keys), header, summary) <= PRINT_LIMIT
        )

    # Reserve a short example under each selected role, including its project
    # heading. Replace the reservation with the writer's preferred line if it fits.
    reserved = {
        role: min(group, key=lambda k: print_height([display[k]], header))
        for role, group in roles.items()
    }
    kept = set(reserved.values())
    if not fits(kept):
        raise ValueError("The selected roles cannot fit on one page.")

    def add(key):
        nonlocal kept
        role = display[key]["supports"][-1] if kinds[key] == "experience" else None
        trial = (kept - {reserved.get(role)}) | {key}
        if not fits(trial):
            return False
        reserved.pop(role, None)
        kept = trial
        return True

    # Match the existing export's choice of one locally verified education line.
    education = sorted(
        (k for k, row in rows.items() if section(row) == "education"),
        key=lambda k: (-rows[k].get("rank", 4), chronology(rows[k]["originals"][0])),
        reverse=True,
    )
    for key in education:
        display[key] = rows[key]
        sources[key] = [key]
        kinds[key] = "education"
        if add(key):
            break

    # Prefer distinct required duties in the actual wording, including duties
    # demonstrated by a secondary citation of a combined line.
    pending = {
        key: _required_work(display[key], [rows[k] for k in sources[key]])
        for key, kind in kinds.items()
        if kind == "experience"
    }
    covered = set()
    while pending:
        key = max(pending, key=lambda k: len(pending[k] - covered))
        duties = pending.pop(key)
        if not duties - covered:
            break
        if add(key):
            covered.update(duties)

    # Save room for a skill line before filling the page with optional detail.
    for key, kind in kinds.items():
        if kind == "skill" and add(key):
            break
    for key, kind in kinds.items():
        if kind not in ("education", "summary") and (key not in kept or key in reserved.values()):
            add(key)

    # An approved intro supersedes original summary lines in export.layout.
    # Keep its original citations for revision, never move a dated bullet into it.
    originals = {k for k, kind in kinds.items() if kind == "summary"}
    cited = {k for key in kept for k in sources[key]}
    if (
        intro
        and set(intro["source_ids"]) <= cited | originals
        and fits(kept | originals, intro["text"])
    ):
        kept.update(originals)
    else:
        intro = None
        for key in display:
            if key in originals:
                add(key)

    included = {k for key in kept for k in sources[key]}
    selected = [k for k in ids if k in included]
    selected.extend(k for k in education if k in included and k not in ids)
    validate(selected, rows)
    active = [
        edit
        for edit in edits
        if edit is intro or (edit["kind"] == "bullet" and edit["source_ids"][0] in kept)
    ]
    omissions = {k: "Page limit" for k in ids if k not in included}
    return selected, page(kept), active, omissions
