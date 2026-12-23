"""Reviewable wording, never a source of new profile facts."""

import re
from typing import Literal

from pydantic import Field

from app.resume.export import section
from app.resume.tailoring import ClaimId, Contract
from app.resume.validator import WORD, normalize, prohibited


class Suggestion(Contract):
    kind: Literal["summary", "bullet"]
    source_ids: list[ClaimId] = Field(min_length=1, max_length=5)
    text: str = Field(min_length=1, max_length=450)


class FollowUp(Contract):
    source_id: ClaimId
    topic: Literal["scale", "decision", "validation", "ownership", "operations", "collaboration"]


CONNECTORS = set(
    "a an the and or of in on for by with at to from using through across as into".split()
)
QUALIFIED = re.compile(
    r"\b(?:not|never|no|without|helped|assisted|supported|contributed|partially|shared|"
    r"approximately|estimated|up to|at most|at least|except|proposed|planned|with team)\b|"
    r"\bco[- ]|n['’]t\b",
    re.I,
)


def grounded_sentence(sentence, evidence):
    words = WORD.findall(normalize(sentence))
    if not words or not set(words) - CONNECTORS:
        return False
    # Quantities need their original units and context. Don't paraphrase hedges.
    if QUALIFIED.search(evidence):
        return normalize(sentence) == normalize(evidence.rstrip(".!?"))
    if re.search(r"[\d%$€£]", sentence):
        # A substring can lose a decimal prefix, a unit or a trailing scope limit.
        return any(
            sentence == source.rstrip(".!?")
            for source in re.split(r"(?<=[.!?])\s+(?=[A-Z])", evidence)
        )
    # Preserve the order of substantive words (e.g. migration source and target).
    original = iter(WORD.findall(normalize(evidence)))
    return all(word in original for word in words if word not in CONNECTORS)


def supported(suggestion, rows, banned):
    """Reject new vocabulary and metrics. Meaning still requires explicit human review."""
    text = suggestion.text
    if prohibited(text, banned) or not text.isprintable() or any(c in text for c in "<>@[]"):
        return False
    if len(set(suggestion.source_ids)) != len(suggestion.source_ids):
        return False
    sources = [rows[k]["originals"][0] for k in suggestion.source_ids]
    if any(c.get("kind") == "stack" for c in sources):
        return False
    if suggestion.kind == "bullet":
        if len(sources) != 1 or sources[0]["category"] in ("skill", "education"):
            return False
        if text == sources[0]["claim_text"]:
            return False
        if len(text) >= len(sources[0]["claim_text"]) and not automatic(suggestion, rows):
            return False
    if automatic(suggestion, rows):
        return True
    # Never pool vocabulary across projects to justify a single assertion.
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    return all(
        any(grounded_sentence(s.rstrip(".!?"), c["claim_text"]) for c in sources) for s in sentences
    )


# Automatic edits are deliberately narrower than reviewable suggestions. An
# ordered subsequence alone can change who did what or reverse a migration.
EDITS = (
    (
        r"^(Architected|Designed|Planned|Built) and lead (development|delivery|implementation) of ",
        r"\1 and led \2 of ",
    ),
    (r"^Worked on the development of ", "Contributed to "),
    (r"^Utilized ", "Used "),
    (r"\bin order to\b", "to"),
    (r"\bthrough the use of\b", "using"),
    (r"\bby means of\b", "using"),
    (r"^Performed an analysis of ", "Analyzed "),
    (r"^Provided support for ", "Supported "),
    (r"^Participated in the development of ", "Contributed to "),
    (r"^Successfully implemented ", "Implemented "),
    (r"^Successfully developed ", "Developed "),
    (r"^Successfully delivered ", "Delivered "),
    (r"\bon a daily basis\b", "daily"),
    (r"\bon a weekly basis\b", "weekly"),
    (r"\bon a monthly basis\b", "monthly"),
    (r"\bfor the purpose of\b", "for"),
)


def polish(text):
    for pattern, replacement in EDITS:
        text = re.sub(pattern, replacement, text)
    return text


def profile_line(role_row, skill_row):
    """Use an actual job title and a short list of independently verified skills."""
    role = role_row["originals"][-1]
    skill = skill_row["originals"][0]
    if (
        role.get("kind") != "heading"
        or role.get("category") != "role"
        or skill.get("category") != "skill"
    ):
        return None
    title = role["claim_text"].split(" · ")[0]
    _, sep, tools = skill["claim_text"].partition(":")
    parts = [t.strip() for t in tools.split(",")][:3]
    if not sep or len(parts) < 2 or not all(re.fullmatch(r"[\w .+#/-]{1,36}", t) for t in parts):
        return None
    if (
        QUALIFIED.search(skill["claim_text"])
        or len(title) > 70
        or re.search(
            r"\b(?:learning|beginner|limited|exposure|basic|familiar|some|only|interested|studying)\b",
            skill["claim_text"],
            re.I,
        )
    ):
        return None
    return f"{title} with skills in {', '.join(parts[:-1])} and {parts[-1]}."


def automatic(suggestion, rows):
    """Require a reproducible edit or a title and skill list from verified records."""
    if suggestion.kind == "summary" and len(suggestion.source_ids) == 2:
        return suggestion.text == profile_line(*(rows[k] for k in suggestion.source_ids))
    if len(suggestion.source_ids) != 1:
        return False
    row = rows[suggestion.source_ids[0]]
    source = row["originals"][0]["claim_text"]
    edited = polish(source)
    if suggestion.kind == "summary":
        return (
            row["originals"][0].get("employer_or_context")
            and section(row) == "summary"
            and suggestion.text == edited
        ) or False
    if suggestion.text == edited:
        return True

    # Keep a standalone lead sentence only when later prose has no metrics,
    # ownership limits, or contrast that could qualify it.
    lead, sep, rest = edited.partition(". ")
    return bool(
        sep
        and len(lead.split()) >= 5
        and suggestion.text == lead + "."
        and re.match(
            r"(?:Also |Additionally, |Built |Developed |Implemented |Added |Created )", rest
        )
        and not re.search(
            r"\d|\b(?:but|however|only|unless|pending|prototype|pilot)\b", edited, re.I
        )
        and not QUALIFIED.search(edited)
    )
