"""Deterministic admission for a full draft. Meaning still needs independent review."""

import re
from collections import Counter
from functools import cache

from app.resume import pages
from app.resume.composition import shared_action
from app.resume.export import section
from app.resume.writing import (
    ACTIVITIES,
    OUTCOMES,
    Suggestion,
    polish,
    qualified_context,
    summary_safe,
)

# Never compress through an actor, a caveat or a change in status. In particular
# the second sentence can qualify an apparently independent first sentence.
_LIMIT = re.compile(
    r"\b(?:we|our|they|their|team|jointly|together|collaborated|partnered|sole|solo|"
    r"independently|alongside|assisting|helping|contributing|partner|paired|"
    r"on behalf|as an?|with (?:a |the )?(?:partner|help|assistance|support|guidance)|"
    r"shadowed|observed|mentored by|guided by|review(?:ed)? by|only|limited|excluding|except|"
    r"prospective|potential|potentially|proposing|planning|aspiring|exploratory|"
    r"conceptual|unsent|restricted|simulations?|"
    r"but|however|unless|if|instead|rather|although|or|could|may|might|would|"
    r"cannot|unable|failed|unsuccessful\w*|attempted|intended|targeted|aimed|"
    r"unverified|unpublished|cancelled|canceled|paused|abandoned|simulated|"
    r"mock|internal|local|personal|academic|training|trial|incomplete|drafted|"
    r"roughly|about|around|nearly|over|under|more than|less than|fewer than)\b|"
    r"\b(?:non|pre|un)-|\?",
    re.I,
)
_PASSIVE = re.compile(r"^\w+(?: and \w+)? (?:\w+ly )?by ", re.I)
# Measurements, ranges, dates and changes keep their complete relation. Simple
# positive counts can move with their exact unit (e.g. '10+ suppliers').
_FIXED = re.compile(
    r"[%$€£~≈±−–—]|\b(?:zero|none|nil|one|two|three|four|five|six|seven|eight|"
    r"nine|ten|eleven|twelve|\w+teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    r"ninety|dozens?|hundreds?|thousands?|millions?|billions?|half|double\w*|"
    r"triple\w*|per|since|before|after|between|until|during|daily|weekly|monthly|"
    r"annually|yearly|years?|yrs?|months?|weeks?|days?|hours?|minutes?|seconds?|"
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|"
    r"migrat(?:e[ds]?|ing)|mov\w*|switch\w*|replac\w*|convert\w*|transfer\w*|upgrade\w*|"
    r"increas\w*|reduc\w*|decreas\w*|cut|saved|improved|grew|lowered|"
    r"from(?! [1-9][\d,]*\+? )|to (?-i:[A-Z])\w*|(?:by|to|at|of|in) \d+|0|(?:19|20)\d\d)\b",
    re.I,
)
_COUNT = re.compile(
    r"(?<![\w.+-])[1-9]\d*(?:,\d{3})*\+? [a-zA-Z]+(?:[-/][a-zA-Z]+)*"
    r"(?: (?!and |using |with |via |for |from )[a-zA-Z-]+)*\b"
)
# Keep product names, versions, abbreviations and punctuation-bearing languages
# distinct. Do not case-fold or stem arbitrary words (Go, R, C#, C++, .NET).
_TOKEN = re.compile(r"\.?\w+(?:[./-]\w+)*(?:\+\+?|#)?|[^\s,():]")
_GLUE = set("a an the and of for across with using in on via through".split())
_ENVIRONMENTS = {"dev", "development", "test", "testing", "prod", "production", "live"}
_BENEFICIARY = re.compile(r"\bfor ([A-Z][\w.#/+-]*)")
_SYNONYM = {
    "developed": "built",
    "created": "built",
    "utilized": "used",
    "cut": "reduced",
    "lowered": "reduced",
    "authored": "wrote",
    "administered": "managed",
    "examined": "reviewed",
}
_GERUND = {v: k.lower() for k, v in ACTIVITIES.items()}
_GERUND.update(creating="created", writing="wrote", deploying="deployed", using="used")
_VERB = r"(?:[a-z]+ed|built|wrote|ran|led|cut|grew|drove|made|sent|set)"
_ACTION_BREAK = re.compile(rf"[.;] +|(?:, (?:and )?| and )(?={_VERB} )", re.I)
# A list can contain participles that look like a second action. Only let
# these start a separate assertion after a sentence or clause boundary.
_AMBIGUOUS = re.compile(
    r"(?:automated|scheduled|managed|hosted|distributed|encrypted|integrated|"
    r"configured|stored|embedded|generated|approved|deployed) ",
    re.I,
)
_PURPOSE = re.compile(r" (?:for|to) ")
_BOUNDARY = re.compile(r"[.;] +|,? and ")
_OBJECT_END = re.compile(
    r"(?:[,;:] | (?:and|to|from|for|in|of|on|via|by|using|with|through|across|"
    r"that|which|while|before|after|ingesting|serving|handling|supporting|including) )"
)
# Sentence selection needs a direct action on both sides of a period. A word
# ending in "ed" alone could be a name, an adjective or a reporting verb.
_DIRECT = (
    ACTIVITIES.keys()
    | OUTCOMES
    | set(
        "Added Configured Created Defined Deployed Documented Migrated Protected Used Wrote".split()
    )
)
_DEPENDENT = re.compile(
    r"\b(?:I|my|me|us|he|she|it|its|them|their|this|that|these|those|both|"
    r"former|latter|same|above|below|there|then|also|elsewhere|otherwise|"
    r"by|despite|while|when|where|which|subject to|pending|awaiting|"
    r"plans?|goals?|targets?|proposals?|future|intention|simulat\w*|"
    r"scaffold\w*|vendor|contractors?|another|others?|externally)\b|[;:!?()]",
    re.I,
)
_RETRY = re.compile(
    r"((?:Built|Developed|Implemented) (?:two|three|four|five|[2-9]|[1-9]\d+) "
    r"background workers for [\w -]+)\. When a (sync|job|request|transfer|upload) fails, "
    r"a background worker retries it with increasing delays so ([a-z]+) need not "
    r"submit the ([a-z]+) again\.?"
)


def _limited(text):
    return qualified_context(text) or bool(_LIMIT.search(text))


def _independent(sentence):
    verb, _, body = sentence.partition(" ")
    return verb in _DIRECT and bool(body) and not (_limited(sentence) or _DEPENDENT.search(body))


def _clear_context(record, keeps_development):
    for fact in record["originals"]:
        if any(_limited(fact.get(field) or "") for field in ("employer_or_context", "date_range")):
            return False
        if fact.get("kind") == "heading":
            heading = fact["claim_text"]
            if keeps_development and fact.get("category") == "project":
                heading = heading.removesuffix(" · in development")
            if _limited(heading) or _DEPENDENT.search(heading):
                return False
    return True


def _selected_sentences(text, sources):
    """Keep one intact sentence per citation, in order, without pooling their words."""
    clauses = re.split(r"[.;] +", text.removesuffix("."))
    if len(clauses) != len(sources):
        return False
    for clause, source in zip(clauses, sources, strict=True):
        found = False
        for sentence in source.removesuffix(".").split(". "):
            if sentence and clause in (sentence, sentence[0].lower() + sentence[1:]):
                # The environment is safe only because it survives verbatim.
                sentence = sentence.removesuffix(" in development")
                found = True
            if not _independent(sentence):
                return False
        if not found:
            return False
    return True


def _retry_edit(text, source):
    # Generate the complete result. Neither sentence can be selected alone or
    # reused as evidence for another rewrite.
    match = _RETRY.fullmatch(source)
    if not match:
        return False
    work, task, users, obj = match.groups()
    if not _independent(work) or _limited(users) or _DEPENDENT.search(users):
        return False
    return text.removesuffix(".") == (
        f"{work}. A background worker retries failed {task}s with increasing delays "
        f"so {users} need not resubmit the {obj}"
    )


def _clean(text):
    return " ".join(text.removesuffix(".").replace(", and ", " and ").split())


def _action(text, summary=False):
    verb, _, body = text.partition(" ")
    verb = verb.lower()
    if summary:
        verb = _GERUND.get(verb, verb)
    return _SYNONYM.get(verb, verb), body


def _expand(body):
    # Expand an environment list as a unit. A bare 'Dev' needn't be an environment.
    return re.sub(r"\bdev/test/prod\b", "development, test and production", body, flags=re.I)


def _terms(body):
    return [t for t in _TOKEN.findall(body) if t not in _GLUE]


def _counts(text):
    if re.search(r"\d", _COUNT.sub("", text)):
        return None
    return _COUNT.findall(text)


def _context(body):
    """Keep status and named beneficiaries separate from implementation tools."""
    environments = [t for t in _TOKEN.findall(body.lower()) if t in _ENVIRONMENTS]
    return environments, _BENEFICIARY.findall(body)


def _object(body):
    # Bind the verb to the direct object, not a noun from a purpose or tool phrase.
    head = _OBJECT_END.split(body, 1)[0].removesuffix(" administration")
    return _terms(head)


def _matches(proposal, evidence, summary):
    """Compare one action at a time, never a bag of words from a whole record."""
    verb, body = _action(evidence)
    action, edited = _action(proposal, summary)
    if not body or not edited or action != verb:
        return False
    if body == edited:
        return True
    if _FIXED.search(evidence) or _FIXED.search(proposal):
        return False
    body, edited = _expand(body), _expand(edited)
    counts = _counts(body)
    if counts is None or counts != _counts(edited) or _context(body) != _context(edited):
        return False
    # A technology mentioned inside a purpose is not evidence of how the
    # candidate implemented the primary object ("APIs for tools in Python").
    main, *purpose = _PURPOSE.split(body, 1)
    if purpose:
        new_main, *new_purpose = _PURPOSE.split(edited, 1)
        if not Counter(_terms(new_main)) <= Counter(_terms(main)):
            return False
        if new_purpose and not Counter(_terms(new_purpose[0])) <= Counter(_terms(purpose[0])):
            return False
    # A rephrasing can move a modifier or drop a detail, but cannot introduce
    # an unsupported entity, double a tool, or replace the object of the action.
    original, changed = _object(body), _object(edited)
    return bool(
        original and original[-1] in changed and Counter(_terms(edited)) <= Counter(_terms(body))
    )


def _actions(text):
    # Split coordinated actions only after an object. "Designed and built X"
    # supplies two verbs for X, "Designed X and built Y" does not.
    start = 0
    for boundary in _ACTION_BREAK.finditer(text):
        if boundary[0][0] not in ".;" and _AMBIGUOUS.match(text, boundary.end()):
            continue
        part = text[start : boundary.start()]
        if " " in part:
            yield part
            start = boundary.end()
    yield text[start:]


def _supports_action(clause, part, summary, nouns):
    if not re.match(rf"^{_VERB} ", part, re.I) or _PASSIVE.match(part):
        return False
    pair = re.match(rf"^({_VERB}) and ({_VERB}) (.+)$", part, re.I)
    if pair:
        first, second, obj = pair.groups()
        return any(
            _matches(clause, evidence, summary)
            for evidence in (f"{first} {obj}", f"{second} {obj}", part)
        )
    if _matches(clause, part, summary):
        return True
    # An activity can also support a noun phrase in a summary ("experience
    # with Python APIs"). Do not generalize goals or measured outcomes this way.
    verb = part.partition(" ")[0]
    return (
        nouns
        and verb.capitalize() in ACTIVITIES
        and not _FIXED.search(part)
        and _matches(f"{verb} {clause}", part, False)
    )


# v13 can move a whole purpose phrase before its object. Keep terms in order
# within each phrase. Never turn a beneficiary, implementation detail or a
# subordinate action into a tool or the object of a different action.
_PURPOSE_NOUN = re.compile(
    r"(?:(?:the|an?) )?([\w+#.-]+(?: [\w+#.-]+){0,3}) for "
    r"([a-z][a-z-]*(?: [a-z][a-z-]*){0,3})"
)
_RELATION = re.compile(
    r"\b(?:and|or|for|in|by|to|from|of|on|at|with|using|via|as|through|across|"
    r"that|which|who|while|without|including|excluding|used|written|developed|built|"
    r"based|managed|assigned|operated|serving|supporting|providing|handling)\b",
    re.I,
)
_CAVEAT = re.compile(
    r"\b(?:initially|temporarily|partly|preliminary|pending|assisted|oversaw|guided|"
    r"supervis\w*|colleagues?|contractors?|partners?|mentors?|another|others?|"
    r"unsuccessful|unsuccessfully|simulated|theoretical|tentative|provisional|"
    r"intended|aspired|target|goal|proposal|attempt|planned|yet|solely|primarily|"
    r"except|excluding|offline|unreleased|prototype|evaluation only|nonproduction)\b",
    re.I,
)


def _purpose_phrase(proposal, source, summary, nouns):
    verb, body = _action(source)
    match = _PURPOSE_NOUN.fullmatch(body)
    if (
        not match
        or _FIXED.search(source)
        or _RELATION.search(" ".join(match.groups()))
        # A final "planning" in "reports for budget planning" is the
        # subject of the reports, not an assertion that work is complete.
        or _limited(source.removesuffix(" planning"))
        or _CAVEAT.search(source)
        or _context(body)[0]
        or re.search(r"\d", source)
        or verb.capitalize() not in _DIRECT
    ):
        return False
    obj, purpose = match.groups()
    phrase = f"{purpose} {obj}"
    action, changed = _action(proposal, summary)
    if action == verb:
        return re.sub(r"^(?:an?|the) ", "", changed) == phrase
    return nouns and verb.capitalize() in ACTIVITIES and proposal == phrase


def _strict_relation(proposal, source, summary):
    """Changing a measured or qualified action may not change its arguments."""
    if not (
        re.search(r"\d", source + proposal)
        or _CAVEAT.search(source)
        or len(_context(source)[0]) > 1
        or re.search(r" (?:in|using|with) \S+.* and .* (?:in|using|with) ", source)
    ):
        return True
    return _action(source) == _action(proposal, summary)


def _claim(proposal, source, summary, nouns, natural):
    source, proposal = _clean(polish(source)), _clean(proposal)
    if not source or not proposal or (summary and _PASSIVE.match(source)):
        return False
    if source == proposal or (source[0].lower() + source[1:]) == proposal:
        return True
    if natural and _purpose_phrase(proposal, source, summary, nouns):
        return True
    if _limited(source) or _limited(proposal) or _PASSIVE.match(source):
        return False
    if ". " in source and not all(map(_independent, source.split(". "))):
        return False
    # Never promote an attributed action or a goal to the candidate's own verb.
    if not re.match(rf"^{_VERB} ", source, re.I):
        return False
    if natural and not _strict_relation(proposal, source, summary):
        return False
    # Consume a source action only once. The next assertion must match a later one.
    parts = _actions(source)
    return all(
        any(_supports_action(clause, part, summary, nouns) for part in parts)
        for clause in _actions(proposal)
    )


def _title(row):
    role = row["originals"][-1]
    if role.get("category") == "role" and role.get("kind") == "heading":
        return role["claim_text"].partition(" · ")[0]
    return None


def _summary_body(text, records):
    title = _title(records[0])
    if title and text.lower().startswith(title.lower() + " "):
        if any(_title(r) != title for r in records[1:]):
            return "", False
        text = text[len(title) + 1 :]
        prefix = re.match(r"(?:who|focused on|with experience(?: in)?|experienced in) ", text)
        if not prefix:
            return "", False
        return text[prefix.end() :], prefix[0].endswith((" in ", " on "))
    return re.sub(r"^Experience (?:in |with )?", "", text), text.startswith(
        ("Experience in ", "Experience with ")
    )


def _bound(text, sources, summary, nouns, natural):
    # Match whole clauses before splitting at 'and' so tool lists can contain
    # internal conjunctions. Each citation must account for its own assertion.
    @cache
    def match(index, start):
        if index == len(sources) - 1:
            return _claim(text[start:], sources[index], summary, nouns, natural)
        for split in _BOUNDARY.finditer(text, start):
            if "and" in split[0] and _limited(sources[index]):
                continue
            if _claim(
                text[start : split.start()], sources[index], summary, nouns, natural
            ) and match(index + 1, split.end()):
                return True
        return False

    return match(0, 0)


def safe(item: Suggestion, rows: dict, *, natural=False) -> bool:
    """Use only the cited public records. The caller also checks visibility and bans."""
    keys, text = item.source_ids, item.text
    if (
        len(set(keys)) != len(keys)
        or not set(keys) <= rows.keys()
        or not text.isprintable()
        or any(c in text for c in "<>@[]")
        or not re.search(r"\w", text)
    ):
        return False
    records = [rows[k] for k in keys]
    if any(section(r) == "skill" for r in records):
        return pages.valid_skill_edit(item, rows)
    # Older standalone profile claims predate structured headings and bullets.
    if any(r["originals"][0].get("kind") not in (None, "bullet") for r in records):
        return False
    sources = [r["originals"][0]["claim_text"] for r in records]
    summary = item.kind == "summary"
    nouns = False
    if summary:
        if any(
            section(r) not in ("experience", "highlights", "summary")
            or not summary_safe(r)
            or _limited(r["originals"][0].get("employer_or_context") or "")
            or any(_limited(p["claim_text"]) for p in r["originals"][1:])
            for r in records
        ):
            return False
        text, nouns = _summary_body(text, records)
        if not text:
            return False
    elif len(keys) > 1:
        # A legacy context such as an employer name can't prove two facts
        # belong to the same project. Require an actual shared heading.
        if not records[0].get("supports") or any(
            section(r) != "experience"
            or len(r["originals"]) < 2
            or r["group"] != records[0]["group"]
            or r.get("supports") != records[0]["supports"]
            for r in records
        ):
            return False
        if not any(map(_limited, sources)) and shared_action(text.removesuffix("."), records):
            return True
    elif section(records[0]) not in ("experience", "highlights"):
        return False
    if not summary and any(". " in source for source in sources) and sources != [text]:
        if len(records) > 1 and any(
            r["originals"][1].get("category") != "project"
            or r["originals"][1].get("kind") != "heading"
            for r in records
        ):
            return False
        selected = _selected_sentences(text, sources)
        keeps_development = selected and text.removesuffix(".").endswith(" in development")
        if not all(_clear_context(r, keeps_development) for r in records):
            return False
        if selected or (len(records) == 1 and _retry_edit(text, sources[0])):
            return True
    return _bound(text, sources, summary, nouns, natural)


def supporting_excerpt(text, quote, original):
    """Require an exact whole-word excerpt, preserving case, digits and units."""
    if quote == original:
        return True
    if not re.search(r"(?<![\w.+#-])" + re.escape(quote) + r"(?![\w+#-])", original):
        return False

    # Do not accept a vague prefix or a quote of an unrelated action from
    # the same record. Check the complete original independently as well.
    def terms(value):
        return {t for t in _terms(_clean(value)) if re.search(r"\w", t)}

    required = terms(text) & terms(original)
    return bool(required) and required <= terms(quote) and len(terms(quote)) >= 2


def _partition(item, *, group=True):
    """Resolve literal spans left to right, allowing only neutral separators."""
    cursor = 0
    groups = []
    for span in item.assertions:
        start = item.text.find(span.text, cursor)
        if (
            start < 0
            or not re.search(r"\w", span.text)
            or len(set(span.source_ids)) != len(span.source_ids)
            or not re.fullmatch(r"[ ,;.·]*(?:and )?", item.text[cursor:start])
            or (start and item.text[start - 1].isalnum() and span.text[0].isalnum())
        ):
            return []
        cursor = start + len(span.text)
        if group and groups and groups[-1][0] == span.source_ids:
            groups[-1][2] = cursor
        else:
            groups.append([span.source_ids, start, cursor])
    if item.text[cursor:].strip(" ."):
        return []
    return groups


def refines(proposal, reviewed):
    """A verifier can discover additional claims but cannot bundle separate ones."""
    proposed = _partition(proposal, group=False)
    for keys, start, end in _partition(reviewed, group=False):
        covered = [ids for ids, left, right in proposed if start < right and end > left]
        if len(covered) != 1 or not set(keys) <= set(covered[0]):
            return False
    return True


def current(item, rows):
    """v13 admission, repeated for the independent review, locked save and replay."""
    groups = _partition(item)
    ordered = [k for keys, _, _ in groups for k in keys]
    if (
        not groups
        or len(set(ordered)) != len(ordered)
        or len(ordered) != len(item.source_ids)
        or set(ordered) != set(item.source_ids)
        or not set(ordered) <= rows.keys()
    ):
        return False
    # The writer may list IDs in a different order than the prose. Resolve
    # by assertion, without moving any content out of its original heading.
    line = item.model_copy(update={"source_ids": ordered})
    if not safe(line, rows, natural=True):
        return False
    if len(groups) == 1:
        return True
    # A valid complete line does not prove a particular partition of it.
    # Check each group separately to prevent borrowing an adjacent citation.
    for keys, start, end in groups:
        text = item.text[start:end].removeprefix("and ").rstrip(",;")
        part = item.model_copy(update={"source_ids": keys, "text": text})
        if not safe(part, rows, natural=True):
            return False
    return True
