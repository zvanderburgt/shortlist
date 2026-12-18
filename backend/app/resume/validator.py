"""Conservative lexical and numeric checks. Human review still decides meaning."""

import re
import unicodedata
from collections import Counter
from decimal import Decimal

from app.resume.tailoring import Suggestion, TailoringPlan, lineage

NUMBER = re.compile(
    r"(?<!\w)(?P<currency>[+−-]?[$€£]?)(?P<value>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?P<scale>k|m(?!s))?(?:\s*(?P<unit>milliseconds?|ms|seconds?|s|months?|years?|"
    r"percent|x)(?!\w)|\s*(?P<pct>%))?(?!\w)",
    re.I,
)
WORD = re.compile(r"\.?[\w]+(?:[.+#][\w]+)*(?:\+\+|#)?")
CONNECTORS = set("a an the to in by with for and of using on at from via".split())


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def metrics(text: str) -> Counter:
    values = Counter()
    for match in NUMBER.finditer(text):
        n = Decimal(match["value"].replace(",", ""))
        scale = match["scale"]
        unit = match["unit"] or match["pct"] or ""
        if scale:
            n *= 1000 if scale == "k" else 1000000
        if unit.startswith("millisecond") or unit == "ms":
            n, unit = n / 1000, "s"
        elif unit.startswith("second"):
            unit = "s"
        elif unit.startswith("year"):
            n, unit = n * 12, "months"
        elif unit.startswith("month"):
            unit = "months"
        elif unit == "percent":
            unit = "%"
        values[(match["currency"], n, unit)] += 1
    return values


def terms(text: str) -> set[str]:
    return set(WORD.findall(NUMBER.sub(" ", text))) - CONNECTORS


def prohibited(text: str, banned: list[str]) -> bool:
    words = " " + " ".join(WORD.findall(normalize(text))) + " "
    return any(
        f" {phrase} " in words
        for fact in banned
        if (phrase := " ".join(WORD.findall(normalize(fact))))
    )


def check(item: Suggestion, evidence: dict, aliases: dict, banned=()) -> list[str]:
    if any(cid not in evidence for cid in item.source_claim_ids):
        return ["unavailable_claim"]
    originals = [evidence[cid] for cid in dict.fromkeys(item.source_claim_ids)]
    if any(c["employer_or_context"] != item.employer_or_context for c in originals):
        return ["context_mismatch"]
    try:
        parents = [p for c in originals for p in lineage(c, evidence)]
    except ValueError:
        return ["unavailable_parent"]
    if any(c.get("kind") or c.get("parent_id") for c in originals):
        if len(item.source_claim_ids) != 1 or originals[0].get("kind") == "heading":
            return ["invalid_citation"]
        if item.proposed_text != originals[0]["claim_text"]:
            return ["changed_evidence"]
    if banned and any(
        prohibited(value, banned)
        for value in [
            item.proposed_text,
            *(
                v
                for c in originals + parents
                for v in (c["claim_text"], c["employer_or_context"], c.get("date_range") or "")
            ),
        ]
    ):
        return ["prohibited_fact"]
    text = normalize(item.proposed_text)
    sources = [normalize(c["claim_text"]) for c in originals]
    issues = []
    # Skill aliases must not turn collaboration into individual ownership.
    ownership = (
        r"(?<!co-)(?<!co )\b(?:solo|sole|solely|independently|alone|led|owned|authored|designed)\b"
    )
    if set(re.findall(ownership, text)) - set(re.findall(ownership, "\n".join(sources))):
        issues.append("ownership_mismatch")
    # Keep metrics separate across sources so a trailing number cannot acquire
    # the unit from the next claim.
    available = Counter()
    vocabulary = set()
    for source in sources:
        available.update(metrics(source))
        vocabulary.update(terms(source))
    for name, alternatives in aliases.items():
        group = {normalize(t) for t in [name, *alternatives]}
        if group & vocabulary:
            vocabulary.update(group)
    for _, _, unit in metrics(text) - available:
        issues.append("verify_math" if unit in {"%", "x"} else "unverified_metric")
    if not vocabulary or not terms(text) or terms(text) - vocabulary:
        issues.append("unsupported_terms")
    if re.search(r"[<>@]|https?://|www\.", text):
        issues.append("markup_or_contact")
    return sorted(set(issues))


def review(plan: TailoringPlan, evidence: dict, aliases: dict, banned=()) -> tuple[dict, list[str]]:
    items = [(f"b{i}", item) for i, item in enumerate(plan.bullet_suggestions, 1)]
    if plan.summary_rewrite:
        items.insert(0, ("summary", plan.summary_rewrite))
    gaps = list(plan.gap_flags)
    if any(cid not in evidence for cid in plan.reorder_suggestions):
        gaps.append("reorder_suggestions: unavailable_claim")
    rows = []
    for key, item in items:
        issues = check(item, evidence, aliases, banned)
        originals = [evidence[c] for c in item.source_claim_ids if c in evidence]
        if not issues and originals[0].get("parent_id"):
            if key == "summary":
                issues.append("missing_context")
            originals.extend(lineage(originals[0], evidence))
        gaps.extend(f"{key}: {reason}" for reason in issues)
        rows.append(
            {
                "id": key,
                **item.model_dump(),
                "originals": originals,
                "eligible": not issues,
                "status": "unverified" if issues else "needs_review",
                "issues": issues,
            }
        )
    return {"bullets": rows, "approved_bullet_ids": []}, gaps
