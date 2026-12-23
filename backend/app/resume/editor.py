"""Source-bound wording and replay rules shared by provisional and final pages."""

from app.resume import pages
from app.resume.assembly import scrub
from app.resume.experience import ancestry, limits
from app.resume.export import section
from app.resume.validator import prohibited
from app.resume.writing import Suggestion, achievement_summary, polish


def visible(item, memory, names, banned):
    """Check even nonprinting ancestors, including all folded skill sources."""
    rules = banned + [
        rule
        for key in item.source_ids
        for claim in ancestry(memory[key], memory)
        for rule in limits(claim)
    ]
    return not prohibited(item.text, rules) and scrub(item.text, names) == item.text


def local_edits(rows, ids):
    for key in ids:
        row = rows[key]
        source = row["originals"][0]["claim_text"]
        edited = polish(source)
        if section(row) == "experience" and edited != source and len(edited) <= 450:
            yield Suggestion(kind="bullet", source_ids=[key], text=edited)
    if not any(section(rows[k]) == "summary" for k in ids):
        if intro := achievement_summary(rows, ids):
            yield intro


def active_indices(wording, active, rows, allowed):
    """Newly generated skill variants must round-trip just like saved edits."""
    indices = []
    for item in active:
        if item not in wording:
            edit = Suggestion.model_validate(item)
            if not pages.valid_skill_edit(edit, rows) or not allowed(edit):
                raise ValueError("Review skill sources before building again.")
            wording.append(item)
        indices.append(wording.index(item))
    return sorted(indices)
