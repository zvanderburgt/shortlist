"""Reviewable wording, never a source of new profile facts."""

import re
from typing import Literal

from pydantic import Field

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
        if len(text) >= len(sources[0]["claim_text"]):
            return False
    # Never pool vocabulary across projects to justify a single assertion.
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    return all(
        any(grounded_sentence(s.rstrip(".!?"), c["claim_text"]) for c in sources) for s in sentences
    )
