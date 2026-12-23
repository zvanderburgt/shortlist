"""Match prohibited facts across punctuation and case differences."""

import re
import unicodedata
from typing import NamedTuple

from app.resume.pii import sha256_text

WORD = re.compile(r"\.?[\w]+(?:[.+#][\w]+)*(?:\+\+|#)?")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


class PhraseDigest(NamedTuple):
    """A local citation rule. Persist neither the note nor its individual words."""

    size: int
    digest: str

    @classmethod
    def from_phrase(cls, phrase: str):
        tokens = WORD.findall(normalize(phrase))
        return cls(len(tokens), sha256_text(" ".join(tokens)))


def prohibited(text: str, banned: list[str | PhraseDigest]) -> bool:
    tokens = WORD.findall(normalize(text))
    words = " " + " ".join(tokens) + " "
    by_size = {}
    for fact in banned:
        if isinstance(fact, PhraseDigest):
            if 0 < fact.size <= len(tokens):
                by_size.setdefault(fact.size, set()).add(fact.digest)
        elif (phrase := " ".join(WORD.findall(normalize(fact)))) and f" {phrase} " in words:
            return True
    # Hash each candidate window once, even when multiple sources restrict it.
    return any(
        sha256_text(" ".join(tokens[i : i + size])) in digests
        for size, digests in by_size.items()
        for i in range(len(tokens) - size + 1)
    )
