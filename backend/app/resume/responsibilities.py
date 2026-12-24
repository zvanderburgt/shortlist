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
run ran running execute executed executing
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
_BOUNDARY = re.compile(
    rf"[.;!]\s+|(?<=\?)\s+|[\n•▪●]+|\s+(?=(?:{_WORK}|{_OTHER})(?:\s*:|\s*[•▪●]))", re.I
)
_NEXT_ACTION = re.compile(
    r"(?:,\s*(?:and )?|\s+(?:and|then|but|while)\s+)(?=(?!using\b)(?:"
    + "|".join(_ACTION)
    + r")\b)",
    re.I,
)
_BARE_ITEM = re.compile(r"\w+,")
_UNCERTAIN = re.compile(
    r"\b(?:might|may|maybe|possibly|potentially|planned|proposed|helped|assisted|attempted|failed|"
    r"shadowed|observed|learning|could|would|if|or|their|that work|considered|"
    r"tentative|hypothetical|intended|in progress|under development)\b|\?",
    re.I,
)
_TENTATIVE_START = re.compile(
    r"^(?:i )?(?:might|may|could|would|possibly|helped|assisted|planned to|attempted to)\s+", re.I
)
_MARKETING = re.compile(
    r"^(?:we|our|join|apply|at|this|the company|as (?:a|an)|learn more)\b|"
    r"\byour (?:future|career|potential)\b",
    re.I,
)
_STOP = set(
    "a an the with using in for on at our your their of and to by from as into across".split()
)


_PURPOSE = re.compile(
    r"\s+(for|about|to|before|after|while|by|with|using|via|in|on|against|from|of)\s+", re.I
)


def _singular(word):
    if word in ("indexes", "indices"):
        return "index"
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "sis", "us")):
        return word[:-1]
    return word


def _tokens(text):
    return [
        _singular(word)
        for word in re.findall(r"[\w+#]+(?:[./-][\w+#]+)*", text.casefold())
        if word not in _STOP
    ]


def _object_parts(obj):
    # Keep each relation bound to its own noun phrase, including later ones
    # in "with pytest in CI" and "in staging before CI".
    head, *parts = _PURPOSE.split(obj)
    return head, [
        [relation.casefold(), *_tokens(target)]
        for relation, target in zip(parts[::2], parts[1::2], strict=True)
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


_OBJECT_HEADS = set(
    "api job worker index query integration migration service report invoice test model "
    "schema pipeline dashboard contract order account budget payment record".split()
)


def _objects(obj):
    # Keep lists of attributes and purpose clauses attached to their object.
    # "Review code for clarity, safety and performance" has only one object.
    obj = re.split(r",\s+(?:using|including|such as)\s+", obj, maxsplit=1, flags=re.I)[0]
    if _PURPOSE.search(obj.partition(",")[0].partition(" and ")[0]):
        return [obj]
    # Shared test types have a single noun. Avoid making "unit" a duty.
    if tests := re.fullmatch(
        r"((?:(?:contract|unit|integration|end-to-end)(?:, |,? and ))+"
        r"(?:contract|unit|integration|end-to-end)) tests?(.*)",
        obj,
        re.I,
    ):
        return [f"{kind} tests{tests[2]}" for kind in re.split(r", (?:and )?| and ", tests[1])]
    parts = re.split(r",\s+(?:and )?|\s+and\s+", obj)
    # "indexes and queries for performance" shares the condition, while
    # "secure and reliable code" describes one object.
    if len(parts) == 2 or (len(parts) > 2 and " for " in parts[-1]):
        head = _PURPOSE.split(parts[-1], maxsplit=1)[0]
        nouns = [*parts[:-1], head]
        if all(tokens and tokens[-1] in _OBJECT_HEADS for tokens in map(_tokens, nouns)):
            return [noun + parts[-1][len(head) :] for noun in nouns]
    if "," not in obj or (all(" " not in part for part in parts[:-1]) and " " in parts[-1]):
        return [obj]
    return parts


def _duty_hints(description, duties):
    hints = {}
    if isinstance(duties, list):
        for duty in duties[:16]:
            if not isinstance(duty, dict) or duty.get("priority") not in ("required", "preferred"):
                continue
            quote = duty.get("quote")
            if isinstance(quote, str) and 0 < len(quote) <= 240 and quote in description:
                hints[quote.rstrip(".;!")] = duty["priority"]
    return {q: hints[q] for q in sorted(hints, key=len, reverse=True)}


def _segments(clause, offset, tier, hints):
    """Recover flattened list boundaries only if quotes tile the entire clause.

    A substring could omit the actor, a negation or a condition. Never use one
    by itself or mix provider text into the local action/object parser.
    """
    segments = []
    start = 0
    while start < len(clause):
        quote = next(
            (
                q
                for q in hints
                if clause.startswith(q, start)
                and (start + len(q) == len(clause) or clause[start + len(q)] == " ")
            ),
            None,
        )
        if not quote or not quote[0].isupper() or not next(_actions(quote), None):
            break
        end = start + len(quote)
        segments.append((clause[start:end], tier or hints[quote], [offset + start, offset + end]))
        start = end + 1
    if len(segments) > 1 and start > len(clause):
        return segments
    return [(clause, tier, [offset, offset + len(clause)])]


def _clauses(description, hints):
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
        for segment, priority, ref in _segments(clause, offset, tier, hints):
            yield from _parse(segment, priority, ref, tools)


def _parse(clause, tier, ref, tools):
    if optional := re.match(
        r"(?:optional|preferred) (?:experience with|knowledge of) (.+)", clause, re.I
    ):
        for term in re.split(r",\s*(?:(?:and|or) )?", optional[1]):
            if term and len(term.split()) <= 4:
                yield term, "optional_tool", None, _tokens(term), ref, False
        return
    actions = list(_actions(clause))
    if not actions:
        if tools and not _UNCERTAIN.search(clause):
            for term in re.split(r",\s*(?:and )?|\s+and\s+", clause):
                if term and len(term.split()) <= 4:
                    priority = "optional_tool" if tier == "preferred" else tier
                    yield term, priority, None, _tokens(term), ref, False
        elif _START.match(clause) or (tier and _UNCERTAIN.search(clause)):
            yield clause, tier or "required", None, [], ref, True
        return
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


_TEST_FRAMEWORKS = {"xunit", "nunit", "junit", "pytest", "jest", "playwright", "cypress"}
_CREATION = {"add", "write", "build", "create"}
_PAST = {
    word
    for word in _ACTION
    if word.endswith("ed") or word in ("built", "wrote", "ran", "troubleshot")
}
_COVERAGE = re.compile(
    r"(?:protected|covered) .+? (?:with|using) (.*?\btests?\b)(?= and |,| so |[.]?$)", re.I
)
_PRIOR_TESTS = re.compile(
    r"\b(?:existing|pre[- ]?existing|inherited|previous(?:ly)?|prior|already|in place|"
    r"reused|their|wrote|written|provided|by)\b|['’]s\b|s['’](?=\s)",
    re.I,
)
_PREVENTION = re.compile(
    r"(\s+so (?:that )?[^,;!?]+?) (?:would|could) not (change|break|alter|disrupt|affect)\b",
    re.I,
)


def _uses_test_framework(qualifiers):
    return bool(
        qualifiers
        and len(qualifiers[0]) == 2
        and qualifiers[0][0] in ("with", "using")
        and qualifiers[0][1] in _TEST_FRAMEWORKS
    )


def _predicates(verb, obj, qualifiers):
    """Small directional implications, confined to this action and direct object."""
    direct = _tokens(obj)
    # Another finite verb inside a purported object can change the actor
    # ("... and QA wrote tests"). Never borrow its object for the first verb.
    if not direct or any(
        word in _PAST and not (word == "automated" and direct[i - 1].isdigit())
        for i, word in enumerate(direct[1:], 1)
    ):
        return
    if direct[-1] == "test" and verb in _CREATION and _PRIOR_TESTS.search(obj):
        return
    yield verb, direct
    if direct[-1] == "test":
        # Authorship can establish addition, but running tests or improving
        # existing tests does not. A test type alone doesn't prove automation.
        framework = _TEST_FRAMEWORKS.intersection(direct) or _uses_test_framework(qualifiers)
        for action in [verb, "add"] if verb in _CREATION and verb != "add" else [verb]:
            if action != verb:
                yield action, direct
            if "manual" not in direct and (framework or "automated" in direct):
                yield action, ["automated", "test"]
    if direct[-2:] in (["background", "worker"], ["background", "job"]):
        # Building a worker supports implementation, never architecture,
        # deployment, ongoing maintenance or a particular queue technology.
        if verb in _CREATION:
            if direct[-1] == "worker" or verb != "build":
                yield "build", ["background", "job"]
            yield "build", ["background", "work"]


def _evidence(row):
    """Use the bullet as rendered. Headings and tool lists can only give mentions."""
    fact, *parents = row["originals"]
    text = fact["claim_text"]
    if len(parents) == 2:
        text = text.removeprefix(parents[0]["claim_text"] + ": ") or text
    topic = [NEGATED.sub("", text), *(title(p) for p in parents)]
    predicates = []
    if (
        section(row) == "experience"
        and fact.get("kind") != "heading"
        and (parents or fact.get("employer_or_context"))
    ):
        if not parents:
            topic.append(title(fact))
        for part in _BOUNDARY.split(text):
            part = re.sub(r"^(?:first|then|later)\s+", "", part.strip(), flags=re.I)
            # In "protected X with tests so Y would not break", the negation
            # qualifies a goal. Credit the test action only, never the outcome.
            coverage = _COVERAGE.match(part)
            if coverage:
                # "Existing" in the protected outcome can refer to clients,
                # not the tests. Still check attribution in any trailing clause.
                purpose = _PREVENTION.search(part, coverage.end(1))
                attribution = part[coverage.start(1) :]
                if purpose:
                    result = part[purpose.end() :]
                    if not re.search(
                        r"\b(?:tests?|fixtures?|wrote|written|provided)\b", result, re.I
                    ):
                        attribution = part[coverage.start(1) : purpose.start()]
                    part = part[: purpose.start()] + purpose.expand(r"\1 \2") + result
                if _PRIOR_TESTS.search(attribution):
                    continue
            if NEGATED.search(part):
                continue
            if re.match(r"^(?:you|must|responsible for)\b", part, re.I):
                continue
            uncertain = bool(_UNCERTAIN.search(part))
            actions = _actions(_TENTATIVE_START.sub("", part, count=1))
            if coverage:
                actions = [("added", coverage[1])]
            for action, body in actions:
                for obj in _objects(body):
                    head, qualifiers = _object_parts(obj)
                    tokens = set(_tokens(obj))
                    for verb, direct in _predicates(_ACTION[action.casefold()], head, qualifiers):
                        predicates.append((verb, direct, tokens, qualifiers, uncertain))
    return set(_tokens(" ".join(topic))), predicates


def _qualifies(required, actual, direct, objects, verb):
    if not required or actual[: len(required)] == required:
        return True
    # A leading tool can precede the execution environment. Don't skip
    # arbitrary intervening phrases or look in a different action's object.
    if direct[-1] == "test" and _uses_test_framework(actual):
        if actual[1 : 1 + len(required)] == required:
            return True
    if len(required) != 1 or len(required[0]) != 2:
        return False
    relation, target = required[0]
    first = actual[0] if actual else []
    if required[0] == ["for", "performance"]:
        return first in (["for", "better", target], ["to", "improve", target])
    if relation == "for":
        # "for external partners" has the requested head. "For partner
        # onboarding" names a different object.
        if first[:1] == ["for"]:
            return len(first) == 3 and first[1] not in _ACTION and first[-1] == target
    elif relation == "in" and verb in {"monitor", "debug", "investigate", "troubleshoot"}:
        if any(q[0] in ("in", "before", "after") for q in actual):
            return False
    elif verb in _CREATION and relation in ("in", "with", "using"):
        if first and first[0] in ("in", "with", "using"):
            return first[1:] == [target]
    else:
        return False
    # A modifier must sit directly on the requested noun ("Ruby APIs").
    return any(direct[-len(obj) - 1 :] == [target, *obj] for obj in objects)


def _match(rule, evidence):
    topic, predicates = evidence
    verb, objects = rule["action"], rule["objects"]
    mentioned = any(obj and set(obj) <= topic for obj in objects)
    if rule["ambiguous"]:
        return ("unresolved" if mentioned else "missing"), 0
    status, detail = ("mentioned" if mentioned else "missing"), 0
    for action, direct, body, qualifiers, uncertain in predicates:
        if verb:
            # Head noun and modifiers must belong to the same direct object.
            # Building background worker dashboards isn't building workers.
            if not any(direct[-len(obj) :] == obj for obj in objects):
                if uncertain and mentioned and verb == action and not detail:
                    status = "unresolved"
                continue
            if status == "missing":
                status = "mentioned"
            if verb != action:
                continue
        elif not mentioned or not any(set(obj) <= set(direct) for obj in objects):
            continue
        if not _qualifies(rule["qualifiers"], qualifiers, direct, objects, verb):
            continue
        # A technology by itself isn't the object of the work.
        if not verb and not any(body - set(obj) for obj in objects if set(obj) <= body):
            continue
        if uncertain:
            if not detail:
                status = "unresolved"
            continue
        status = "demonstrated"
        detail = max(detail, min(len(body), 8))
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
    hints = _duty_hints(description, requirements.get("duties"))
    inputs = [description, fields, hints] if hints else [description, fields]
    revision = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    items = []
    seen = set()

    def add(label, priority, verb, objects, ref, ambiguous, kind):
        key = (label.casefold().replace("’", "'"), kind)
        if key in seen:
            return
        seen.add(key)
        qualifiers = []
        if verb:
            direct, qualifiers = _object_parts(_START.sub("", label).partition(" ")[2])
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

    for clause, tier, verb, obj, ref, uncertain in _clauses(description, hints):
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
                bool(
                    years
                    or not objects
                    or NEGATED.search(skill)
                    or (verb and _UNCERTAIN.search(skill))
                ),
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
                "Removed by Deep for space": "page_fit",
                "Not selected by the writer": "ranking",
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
