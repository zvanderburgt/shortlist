"""Private, local responsibility planning. Inputs are sanitized postings and eligible rows only."""

import hashlib
import json
import re

from app.jobs.scoring import NEGATED, requirement
from app.resume.export import section, title

VERSION = 1

# Keep action recognition conservative. Uncertain clauses are for inspection only.
_VERBS = """
build built building develop developed developing implement implemented implementing
ship shipped shipping
add added adding
identify identified identifying
propose proposed proposing
recognize recognized recognizing
design designed designing
maintain maintained maintaining
manage managed managing
operate operated operating
deploy deployed deploying
monitor monitored monitoring
investigate investigated investigating
debug debugged debugging
resolve resolved resolving
troubleshoot troubleshot troubleshooting
test tested testing
write wrote writing
review reviewed reviewing
document documented documenting
improve improved improving
optimize optimized optimizing
reduce reduced reducing
automate automated automating
integrate integrated integrating
validate validated validating
analyze analyzed analyzing analyse analysed analysing
model modeled modelling modelled modeling
lead led leading
coordinate coordinated coordinating
collaborate collaborated collaborating
support supported supporting
prepare prepared preparing
reconcile reconciled reconciling
audit audited auditing
process processed processing
train trained training
deliver delivered delivering
create created creating
use used using
"""
_ACTION = {
    word: words[0] for line in _VERBS.splitlines() if (words := line.split()) for word in words
}
_START = re.compile(
    r"^(?:you(?: will| must|[’']ll| are expected to)|responsible for|must|i)\s+", re.I
)
_WORK = (
    r"required(?: work| skills| qualifications)?|requirements|must[- ]haves?|"
    r"(?:key |your |job )?responsibilities|what you(?:[’']ll| will) do|duties|"
    r"preferred(?: work| skills| qualifications)?|nice[- ]to[- ]haves?|optional(?: tools)?"
)
_OTHER = (
    r"about (?:us|the company|the team)|who we are|what we (?:offer|provide)|"
    r"benefits|compensation(?: and benefits)?|how to apply|equal opportunity"
)
_HEAD = re.compile(rf"^({_WORK}|{_OTHER})(?:\s*:\s*|$)", re.I)
_BOUNDARY = re.compile(rf"[.;!?]\s+|[\n•▪●]+|\s+(?=(?:{_WORK}|{_OTHER})(?:\s*:|\s*[•▪●]))", re.I)
_NEXT_ACTION = re.compile(
    r"(?:,\s*(?:and )?|\s+(?:and|then|but|while)\s+)(?=(?!using\b)(?:"
    + "|".join(_ACTION)
    + r")\b)",
    re.I,
)
_BARE_ITEM = re.compile(r"\w+,")
_UNCERTAIN = re.compile(
    r"\b(?:might|may|maybe|possibly|potentially|planned|proposed|helped|assisted|attempted|failed|"
    r"shadowed|observed|learning|could|would|if|or|their|that work)\b|\?",
    re.I,
)
_MARKETING = re.compile(
    r"^(?:we|our|join|apply|at|this|the company|as (?:a|an)|learn more)\b|"
    r"\byour (?:future|career|potential)\b",
    re.I,
)
_STOP = set(
    "a an the with using in for on at our your their of and to by from as into across".split()
)


_PURPOSE = re.compile(r"\s+(?:for|about|to|before|after|while|by)\s+", re.I)


def _tokens(text):
    return [
        word[:-3] + "y"
        if len(word) > 4 and word.endswith("ies")
        else word[:-1]
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss")
        else word
        for word in re.findall(r"[\w+#]+(?:[./-][\w+#]+)*", text.casefold())
        if word not in _STOP
    ]


def _predicate(text):
    text = _START.sub("", text.strip(" -*•."), count=1)
    verb, _, obj = text.casefold().partition(" ")
    return _ACTION.get(verb), _tokens(obj)


def _actions(text):
    """Expand shared objects only within one attributed list of actions."""
    text = _START.sub("", text, count=1)
    pending = []
    start = 0
    for split in [*_NEXT_ACTION.finditer(text), None]:
        part = text[start : split.start()] if split else text[start:]
        word, _, obj = part.strip(" ,.").partition(" ")
        if word.casefold() not in _ACTION:
            break
        if split:
            # A bare noun in "investigate build, test, and runtime failures"
            # shares an object list. Only share verbs before the first object.
            if obj and _BARE_ITEM.match(text, split.end()):
                continue
            start = split.end()
        pending.append(word)
        if obj:
            for action in pending:
                yield action, obj
            pending.clear()


def _objects(obj):
    # Keep lists of attributes and purpose clauses attached to their object.
    # "Review code for clarity, safety and performance" has only one object.
    obj = re.split(r",\s+(?:using|including|such as)\s+", obj, maxsplit=1, flags=re.I)[0]
    if "," not in obj or _PURPOSE.search(obj.partition(",")[0]):
        return [obj]
    parts = re.split(r",\s+(?:and )?|\s+and\s+", obj)
    if len(parts) > 1 and all(" " not in part for part in parts[:-1]) and " " in parts[-1]:
        return [obj]
    return parts


def _clauses(description):
    tier = None
    tools = False
    start = 0
    for boundary in [*_BOUNDARY.finditer(description), None]:
        end = boundary.start() if boundary else len(description)
        raw = description[start:end]
        start = boundary.end() if boundary else len(description)
        clause = raw.strip(" \t-*•.!;#")
        if head := _HEAD.match(clause):
            heading = head[1].casefold()
            tools = heading in ("optional tools", "preferred skills", "required skills")
            if re.fullmatch(_OTHER, heading):
                tier = "ignore"
            elif heading.startswith(("preferred", "nice", "optional")):
                tier = "preferred"
            else:
                tier = "required"
            clause = clause[head.end() :].strip(" -*•")
        if not clause or tier == "ignore" or NEGATED.search(clause) or _MARKETING.search(clause):
            continue
        offset = end - len(raw) + raw.index(clause)
        ref = [offset, offset + len(clause)]
        if optional := re.match(
            r"(?:optional|preferred) (?:experience with|knowledge of) (.+)", clause, re.I
        ):
            for term in re.split(r",\s*(?:(?:and|or) )?", optional[1]):
                if term and len(term.split()) <= 4:
                    yield term, "optional_tool", None, _tokens(term), ref, False
            continue
        actions = list(_actions(clause))
        if not actions:
            if tools and not _UNCERTAIN.search(clause):
                for term in re.split(r",\s*(?:and )?|\s+and\s+", clause):
                    if term and len(term.split()) <= 4:
                        priority = "optional_tool" if tier == "preferred" else tier
                        yield term, priority, None, _tokens(term), ref, False
            elif _START.match(clause) or (tier and _UNCERTAIN.search(clause)):
                yield clause, tier or "required", None, [], ref, True
            continue
        for action, obj in actions:
            # A list of direct objects can share a verb. Keep qualifiers attached
            # to their object and retain the entire source span for inspection.
            for part in _objects(obj):
                if not part or part.casefold() in _STOP:
                    continue
                label = f"{action} {part}"
                yield (
                    label,
                    tier or "required",
                    _ACTION[action.casefold()],
                    [],
                    ref,
                    bool(_UNCERTAIN.search(label)),
                )


def _evidence(row):
    """Use the bullet as rendered. Headings and tool lists can only give mentions."""
    fact, *parents = row["originals"]
    text = fact["claim_text"]
    if len(parents) == 2:
        text = text.removeprefix(parents[0]["claim_text"] + ": ") or text
    topic = [NEGATED.sub("", text), *(title(p) for p in parents)]
    predicates = []
    if section(row) == "experience":
        if not parents:
            topic.append(title(fact))
        for part in _BOUNDARY.split(text):
            if NEGATED.search(part):
                continue
            for action, body in _actions(part.strip()):
                direct = _PURPOSE.split(body, maxsplit=1)[0]
                predicates.append(
                    (
                        _ACTION[action.casefold()],
                        _tokens(direct),
                        _tokens(body),
                        bool(_UNCERTAIN.search(part)),
                    )
                )
    return set(_tokens(" ".join(topic))), predicates


def _match(rule, evidence):
    topic, predicates = evidence
    verb, objects = rule["action"], rule["objects"]
    if not any(obj and set(obj) <= topic for obj in objects):
        return "missing", 0
    if rule["ambiguous"]:
        return "unresolved", 0
    status, detail = "mentioned", 0
    for action, direct, body, uncertain in predicates:
        if verb and verb != action:
            continue
        if not set(rule["qualifiers"]) <= set(body):
            continue
        if not any(set(obj) <= set(direct) for obj in objects):
            continue
        # A technology by itself isn't the object of the work.
        if not verb and not any(set(body) - set(obj) for obj in objects if set(obj) <= set(body)):
            continue
        if uncertain:
            if not detail:
                status = "unresolved"
            continue
        status = "demonstrated"
        detail = max(detail, min(len(set(body)), 8))
    return status, detail


def refresh(rows: dict) -> None:
    """Recompute selection annotations on working copies after folding or editing bullets."""
    for row in rows.values():
        if "_criteria" not in row:
            continue
        evidence = _evidence(row)
        row["demonstrations"] = {
            rule["id"]: detail for rule in row["_criteria"] if (detail := _match(rule, evidence)[1])
        }


def plan(description: str, requirements: dict, rows: dict, aliases: dict) -> list[dict]:
    """Annotate eligible working rows before candidates(). Never send the annotations."""
    fields = {tier: requirements.get(tier + "_skills") or [] for tier in ("required", "preferred")}
    revision = hashlib.sha256(
        json.dumps([description, fields], sort_keys=True).encode()
    ).hexdigest()
    items = []
    seen = set()

    def add(label, priority, verb, objects, ref, ambiguous, kind):
        key = (label.casefold().replace("’", "'"), kind)
        if key in seen:
            return
        seen.add(key)
        qualifiers = []
        if verb:
            direct, *purpose = _PURPOSE.split(_START.sub("", label).partition(" ")[2], maxsplit=1)
            qualifiers = _tokens(" ".join(purpose))
            objects = [_tokens(direct)]
            # Only accept an abbreviation the posting defines explicitly.
            if short := re.fullmatch(r"([a-zA-Z ]+) \(([A-Z]{2,}s?)\)", direct):
                initials = "".join(w[0] for w in short[1].split()).upper()
                if initials == short[2].removesuffix("s"):
                    objects = [_tokens(short[1]), _tokens(short[2])]
        objects = [obj for obj in objects if obj]
        items.append(
            dict(
                id=f"{priority}-{kind}-{len(items)}",
                posting_revision=revision,
                label=label,
                priority=priority,
                kind=kind,
                reference=ref,
                criterion="Attributed action on the named object"
                if verb
                else "Use in attributed work",
                action=verb,
                objects=objects,
                qualifiers=qualifiers,
                ambiguous=ambiguous or not objects,
            )
        )

    for clause, tier, verb, obj, ref, uncertain in _clauses(description):
        if len(clause) > 180:
            uncertain = True
        if len(items) >= 40:
            items[-1]["truncated"] = True
            break
        kind = "work" if verb or uncertain else "skill"
        add(clause[:180], tier, verb, [obj] if obj else [], ref, uncertain, kind)

    names = {}
    for name, alternatives in aliases.items():
        terms = [name, *alternatives]
        for term in terms:
            names[term.casefold()] = terms
    for item in items:
        if item["kind"] == "skill" and item["label"].casefold() in names:
            item["objects"] = [_tokens(t) for t in names[item["label"].casefold()] if _tokens(t)]
    for tier, skills in fields.items():
        for index, skill in enumerate(skills):
            if not isinstance(skill, str) or not skill.strip():
                continue
            options, years = requirement(skill)
            objects = [_tokens(t) for key in sorted(options) for t in names.get(key, [key]) if t]
            verb, obj = _predicate(skill)
            priority = "optional_tool" if not verb and tier == "preferred" else tier
            add(
                skill,
                priority,
                verb,
                [obj] if verb else objects,
                {tier + "_skills": index},
                bool(years or not objects or NEGATED.search(skill)),
                "work" if verb else "skill",
            )

    # Compact matching rules are shared between working rows, including the
    # survivor of any same-project merge. No source prose is copied into them.
    rules = [
        {k: item[k] for k in ("id", "action", "objects", "qualifiers", "ambiguous")}
        for item in items
        if not item["ambiguous"] and item["priority"] != "optional_tool"
    ]
    for row in rows.values():
        row.pop("_criteria", None)
        row.pop("demonstrations", None)
        if rules and section(row) == "experience":
            row["_criteria"] = rules
    refresh(rows)
    return items


def _status(rule, evidence):
    by_status = {"demonstrated": [], "unresolved": [], "mentioned": []}
    for key, facts in evidence.items():
        status, detail = _match(rule, facts)
        if status != "missing":
            by_status[status].append((-detail, key))
    for status, matches in by_status.items():
        if matches:
            return status, [
                key for _, key in sorted(matches, key=lambda pair: (pair[0], pair[1] or ""))
            ]
    return ("unresolved" if rule["ambiguous"] else "missing"), []


def report(plan: list[dict], rows: dict, display: list[dict], summary: str | None) -> dict:
    """Compare all eligible evidence with the final visible wording, including revisions."""
    available = {key: _evidence(row) for key, row in rows.items()}
    shown = {r["id"]: _evidence(r) for r in display if not summary or section(r) != "summary"}
    if summary:
        shown[None] = (set(_tokens(NEGATED.sub("", summary))), [])
    items = []
    for rule in plan:
        source, ids = _status(rule, available)
        visible, displayed_ids = _status(rule, shown)
        reason = None
        if source == "missing":
            reason = "no_eligible_evidence"
        elif source == "unresolved":
            reason = "needs_review"
        elif source != visible:
            reason = {
                "Page limit": "page_fit",
                "Outside candidate limit": "truncation",
                "Not ranked by model": "ranking",
                "Similar accomplishment already included": "duplicate",
            }.get(
                rows[ids[0]].get("omission"), "wording" if set(ids) & shown.keys() else "selection"
            )
        items.append(
            {
                **{
                    key: value
                    for key, value in rule.items()
                    if key not in ("action", "objects", "qualifiers", "posting_revision")
                },
                "available": source,
                "displayed": visible,
                "primary_id": ids[0] if ids else None,
                "alternate_ids": ids[1:],
                "evidence_ids": ids,
                "displayed_ids": [key for key in displayed_ids if key is not None],
                "omission_reason": reason,
            }
        )
    return {
        "version": VERSION,
        "posting_revision": plan[0]["posting_revision"] if plan else None,
        "complete": any(r["kind"] == "work" for r in plan)
        and not any(r["ambiguous"] or r.get("truncated") for r in plan),
        "items": items,
    }
