"""Match prohibited facts across punctuation and case differences."""

import re
import unicodedata

WORD = re.compile(r"\.?[\w]+(?:[.+#][\w]+)*(?:\+\+|#)?")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def prohibited(text: str, banned: list[str]) -> bool:
    words = " " + " ".join(WORD.findall(normalize(text))) + " "
    return any(
        f" {phrase} " in words
        for fact in banned
        if (phrase := " ".join(WORD.findall(normalize(fact))))
    )
