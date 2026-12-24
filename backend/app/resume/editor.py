"""Source-bound wording and replay rules shared by provisional and final pages."""

from app.resume.assembly import scrub
from app.resume.experience import ancestry, limits
from app.resume.validator import prohibited


def visible(item, memory, names, banned):
    """Check even nonprinting ancestors, including all folded skill sources."""
    rules = banned + [
        rule
        for key in item.source_ids
        for claim in ancestry(memory[key], memory)
        for rule in limits(claim)
    ]
    return not prohibited(item.text, rules) and scrub(item.text, names) == item.text
