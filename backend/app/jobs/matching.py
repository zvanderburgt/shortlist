"""Conservative cross-source matching without a model call."""

import hashlib
import re
from collections import Counter
from math import sqrt


def words(value):
    return re.findall(r"[\w+#]+", value.casefold())


def bucket(job):
    company = words(job.company)
    while len(company) > 1 and company[-1] in {"inc", "ltd", "llc", "corp", "limited"}:
        company.pop()
    location = words(job.location or job.work_mode or "")
    if location in (["anywhere", "in", "the", "world"], ["worldwide"]):
        location = ["remote"]
    key = (company, sorted(words(job.title)), location)
    return hashlib.sha256(repr(key).encode()).hexdigest()


def similar(first, second):
    left, right = Counter(words(first)), Counter(words(second))
    if left == right and left:
        return True
    if min(len(left), len(right)) < 20:
        return False
    dot = sum(v * right[k] for k, v in left.items())
    return dot >= 0.92 * sqrt(
        sum(x * x for x in left.values()) * sum(x * x for x in right.values())
    )
