"""Compare complete, locally rendered alternatives against the same model ranking."""

import re
from itertools import combinations

from app.jobs.scoring import contains
from app.resume.assembly import (
    PRINT_LIMIT,
    _work_value,
    assessment,
    print_height,
    ranked_skills,
    single_skill_line,
    validate,
)
from app.resume.composition import assemble
from app.resume.export import section
from app.resume.writing import QUALIFIED, Suggestion, achievement_line, summary_safe

# Keep each original label attached to its own comma-separated list. Don't shorten
# prose, proficiency lists, parenthetical qualifications or nested categories.
_LABEL = (
    r"languages?|programming languages?|frameworks?|libraries|tools|technologies|"
    r"back[- ]?end|front[- ]?end|web|cloud|infrastructure|platforms?|devops|ci/cd|"
    r"databases?|data|delivery|testing|quality|automation|security|monitoring|observability"
)
_LABELS = re.compile(rf"(?:{_LABEL})(?: (?:and|&|/) (?:{_LABEL}))*", re.I)
_LIMIT = re.compile(
    r"\b(?:only|novice|beginner|limited|exposure|basic|familiar|some|interested|"
    r"studying|learning|currently|conceptual|experimental|introductory|academic|"
    r"personal|school|classroom|practice|training|theory|little|minimal|trial|"
    r"pilot|prototype|project|hobby|mostly|excluding|under|non|except|former|"
    r"beginning|exploring|exploratory|intermediate|proficient|advanced|working|knowledge|"
    r"assistance|supervision|guided|partial|unverified|pending|restricted|outside|cannot|"
    r"familiarity|fundamentals|basics|hobbyist|exploration|developing|theoretical|"
    r"or|but|with|in|for|on|at|by|to|of|since|years?|months?|weeks?)\b",
    re.I,
)
_ITEM = re.compile(
    r"[a-zA-Z.][\w.+#/-]*"
    r"|(?:[A-Z][\w.+#/-]* ){1,3}(?:[A-Z][\w.+#/-]*|pipelines|tests?)"
    r"|(?:unit|contract|integration|contract and integration|end-to-end) (?:tests?|testing)"
    r"|query optimization|performance tuning"
    r"|continuous integration and (?:delivery|deployment) \(CI/CD\)"
)


def _skill_list(row):
    if section(row) != "skill":
        return None
    source = row["originals"][0]["claim_text"]
    label, _, tools = source.partition(": ")
    entries = tools.split(", ")
    if (
        len(source) <= 450
        and _LABELS.fullmatch(label)
        and not QUALIFIED.search(source)
        and not _LIMIT.search(source)
        and all(_ITEM.fullmatch(t) for t in entries)
    ):
        return label, entries
    return None


def valid_skill_edit(item, rows):
    """Replay only ordered subsets of whole entries, with every cited label intact."""
    keys = item.source_ids
    parts = item.text.split(" · ")
    if (
        item.kind != "bullet"
        or not 1 <= len(keys) <= 5
        or len(set(keys)) != len(keys)
        or len(parts) != len(keys)
        or not set(keys) <= rows.keys()
        or not single_skill_line(item.text)
    ):
        return False
    for key, part in zip(keys, parts, strict=True):
        source = _skill_list(rows[key])
        if not source:
            return False
        label, entries = source
        name, _, tools = part.partition(": ")
        remaining = iter(entries)
        if name != label or not all(t in remaining for t in tools.split(", ")):
            return False
    return len(keys) > 1 or item.text != rows[keys[0]]["originals"][0]["claim_text"]


def _protected(terms, requirements, aliases):
    # Assess each entry independently, including aliases, broad categories and
    # partial requirements. Posting-only matches matter even without extraction.
    evidence = [{"originals": [{"id": t, "category": "skill", "claim_text": t}]} for t in terms]
    coverage = assessment(requirements, aliases, evidence)
    keep = {
        term
        for tier in coverage.values()
        for level in ("matches", "partial")
        for hits in tier[level].values()
        for term in hits
    }
    posting = requirements.get("description_plain") or ""
    for name, alternatives in aliases.items():
        names = [name, *alternatives]
        if any(contains(posting, t) for t in names):
            keep.update(term for term in terms if any(contains(term, t) for t in names))
    for term in terms:
        # A posting may name just the abbreviation or one of two joined tools.
        if any(contains(posting, t) for t in re.split(r"[()/]", term)):
            keep.add(term)
    return keep


def _skill_options(ids, rows, page, requirements, aliases, allowed):
    """Try one line per group, then a pair on one line. Bound the pair search."""
    groups = {k: group for k in ranked_skills(ids, rows)[:5] if (group := _skill_list(rows[k]))}
    if not groups:
        return
    terms = [t for _, entries in groups.values() for t in entries]
    keep = _protected(set(terms), requirements, aliases)
    work = " ".join(r["originals"][0]["claim_text"] for r in page if section(r) == "experience")
    # Preserve a duplicate in an already visible, short group first. Otherwise
    # a wrapping lead group can drop a unique skill to keep a second copy.
    shown = {r["id"] for r in page}
    retained = {}
    for key in sorted(
        groups, key=lambda k: (k not in shown, len(rows[k]["originals"][0]["claim_text"]))
    ):
        _, entries = groups[key]
        for term in entries:
            retained.setdefault(term, key)

    def compact(keys):
        entries = {k: list(groups[k][1]) for k in keys}

        def line():
            return " · ".join(f"{groups[k][0]}: {', '.join(ts)}" for k, ts in entries.items())

        # Drop repeated tools first, then unrequested items from the ends of lists.
        options = [
            (contains(work, t) or retained[t] != k, index, k, t)
            for k, tools in entries.items()
            for index, t in enumerate(tools)
            if t not in keep
        ]
        lost = 0
        for repeated, _, key, term in sorted(options, reverse=True):
            if single_skill_line(line()):
                break
            if len(entries[key]) > 1:
                entries[key].remove(term)
                lost += 1 if repeated else len(terms) + 1
        text = line()
        if len(text) <= 450 and single_skill_line(text):
            item = Suggestion(kind="bullet", source_ids=list(keys), text=text)
            if valid_skill_edit(item, rows) and allowed(item):
                return lost, item.model_dump()
        return None

    singles = {k: result for k in groups if (result := compact([k]))}
    if singles:
        yield [edit for _, edit in singles.values()]
    pairs = []
    for keys in combinations(groups, 2):
        if result := compact(keys):
            lost, edit = result
            pairs.append((lost - sum(singles[k][0] for k in keys if k in singles), edit))
    if pairs:
        _, pair = min(pairs, key=lambda option: option[0])
        yield [pair, *(edit for k, (_, edit) in singles.items() if k not in pair["source_ids"])]


def intro_source(rows, intro):
    """Identify an achievement even if its introduction was initially optional."""
    if intro and len(intro["source_ids"]) == 1:
        key = intro["source_ids"][0]
        if key in rows and intro["text"] == achievement_line(rows[key]):
            return key
    return None


def move_into_summary(display, summary, key):
    """Keep a dated role and project in view when moving an achievement to the intro."""
    if not key or key not in display or not summary:
        return None
    row = display[key]
    if summary != achievement_line(row):
        return None
    if not any(
        other != key and section(r) == "experience" and r["supports"] == row["supports"]
        for other, r in display.items()
    ):
        return None
    del display[key]
    return key


def choose(ids, rows, edits, header, requirements, aliases, *, allowed):
    """Compare the evidence actually shown after fitting each reversible option."""
    validate(ids, rows)
    body = [k for k in ids if section(rows[k]) != "summary"]
    bullets = [e for e in edits if e["kind"] == "bullet"]
    intro = next((e for e in edits if e["kind"] == "summary"), None)
    if intro and not all(summary_safe(rows[k]) for k in intro["source_ids"]):
        intro = None
    move = intro_source(rows, intro)
    best = None
    protected = None
    compared = 0

    def consider(ranking, changes, summary=None):
        nonlocal best, protected, compared
        omissions = {k: "Page limit" for k in ids if k not in ranking}
        moving = summary if move else None
        if moving and not any(
            k != move
            and section(rows[k]) == "experience"
            and rows[k]["supports"] == rows[move]["supports"]
            for k in ranking
        ):
            return []
        selected, page, fitted = assemble(
            ranking, rows, changes, header, omissions, requirements, aliases, moving=moving
        )
        visible = set(selected)
        if len(selected) > 50:
            return page
        active = [e for e in changes if set(e["source_ids"]) <= visible and e["kind"] == "bullet"]
        moved = None
        if summary:
            if not set(summary["source_ids"]) <= visible:
                return page
            if move:
                display = {r["id"]: r for r in page}
                moved = move_into_summary(display, summary["text"], move)
                if not moved:
                    return page
                page = list(display.values())
            elif any(
                r["originals"][0]["claim_text"].rstrip(".!?").casefold()
                == summary["text"].rstrip(".!?").casefold()
                for r in page
            ):
                return page
            active.append(summary)
        if len(active) > 21:
            return page
        text = summary["text"] if summary else None
        height = print_height(page, header, text)
        compared += 1
        proof = [r["id"] for r in page if section(r) == "experience"]
        shown = list(page)
        if text:
            shown.append({"originals": [{"id": None, "category": "skill", "claim_text": text}]})
        coverage = assessment(requirements, aliases, shown)
        # Equal counts can hide an exchange of one required duty or skill for another.
        # Do not sacrifice evidence visible on the original fitted page for an intro.
        guard = (
            {("role", fitted[k]["supports"][-1]) for k in proof}
            | {
                ("duty", task)
                for k in proof
                for task in fitted[k].get("demonstrations", {})
                if task.startswith("required-work-")
            }
            | {(tier, term) for tier, details in coverage.items() for term in details["matches"]}
        )
        if protected is None and height <= PRINT_LIMIT:
            protected = guard
        elif protected and not protected <= guard:
            return page
        value = (
            height <= PRINT_LIMIT,
            sum(section(r) == "education" for r in page),
            len({fitted[k]["supports"][-1] for k in proof}),
            len(coverage["required"]["matches"]),
            len(coverage["required"]["partial"]),
            _work_value(proof, fitted),
            len(coverage["preferred"]["matches"]),
            len(coverage["preferred"]["partial"]),
            sum(bool(rows[k].get("promoted")) for k in selected),
            sum(section(rows[k]) in ("experience", "highlights") for k in selected),
            sum(section(rows[k]) == "skill" for k in selected),
            bool(summary or any(section(r) == "summary" for r in page)),
            -sum(section(rows[e["source_ids"][0]]) == "skill" for e in active),
            sum(section(rows[e["source_ids"][0]]) == "experience" for e in active),
        )
        if best is None or value > best[0]:
            best = value, (selected, page, fitted, omissions, active), moved
        return page

    # A shorter bullet can discard the only example of a required duty.
    # Compare against the full sources even when the edit passed review.
    baseline = consider(body, [])
    if bullets:
        consider(body, bullets)
    for skills in [[], *_skill_options(body, rows, baseline, requirements, aliases, allowed)]:
        changes = [*bullets, *skills]
        if skills:
            consider(body, changes)
            if bullets:
                consider(body, skills)
        if body != ids:
            consider(ids, changes)
        if intro:
            if move:
                consider(body, [e for e in changes if move not in e["source_ids"]], intro)
            else:
                consider(body, [*changes, intro], intro)
    # The unedited page above is always within the source and edit counts.
    _, result, moved = best
    return *result, {"page_options": compared, "summary_source": moved}
