"""Deep proposals for the experience editor. A verified block still needs owner review."""

import re
from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.prompts.loader import load_prompt
from app.resume import CLAIM_CONTEXT_LIMIT, grounding, grouping, support
from app.resume.dossier import safe_json
from app.resume.pii import scrub_resume_pii
from app.resume.revisions import fingerprint
from app.resume.tailoring import ClaimId
from app.resume.writing import Suggestion, qualified_context

Line = Annotated[str, Field(min_length=1, max_length=450, pattern=r"^[^\r\n]+$")]
Category = Literal["role", "project", "education", "skill", "metric"]
Kind = Literal["heading", "bullet", "stack", "summary"]
Action = Literal["add", "replace", "remove", "move"]


class Contract(BaseModel):
    # In particular, do not normalize whitespace in quotations or coerce verdicts.
    model_config = ConfigDict(extra="forbid", strict=True)


class Evidence(Contract):
    id: ClaimId
    parent_id: ClaimId | None = None
    category: Category
    kind: Kind
    text: Line
    context: str = Field(default="", max_length=CLAIM_CONTEXT_LIMIT)
    dates: str | None = Field(default=None, max_length=100)
    source: str
    quote: str = Field(min_length=1)


class Assertion(Contract):
    text: Line
    source_ids: list[ClaimId] = Field(min_length=1, max_length=5)


class Block(Evidence):
    """Serializable checkpoint shared by local import, Deep and document staging."""

    wording: Line | None = None
    verified: bool = False
    reason: str | None = None
    action: Action = "add"
    source_ids: list[ClaimId] = Field(default_factory=list)
    start: int | None = None
    rationale: str | None = None
    assertions: list[Assertion] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)


class Fact(Evidence):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    actor: Literal["applicant", "team", "system", "other", "unknown"] = "unknown"
    status: str | None = None
    units: str | None = None
    topic: str | None = None
    question: Line | None = None


class Extraction(Contract):
    blocks: list[Fact] = Field(max_length=250)


class DraftLine(Contract):
    id: ClaimId
    assertions: list[Assertion] = Field(min_length=1, max_length=12)


class Gap(Contract):
    id: ClaimId
    question: Line


class Draft(Contract):
    blocks: list[DraftLine] = Field(max_length=250)
    overview: list[Assertion] = Field(default_factory=list, max_length=5)
    gaps: list[Gap] = Field(default_factory=list, max_length=250)
    unplaced: list[ClaimId] = Field(default_factory=list, max_length=250)


class Change(Contract):
    id: ClaimId
    base: str
    action: Action
    source_ids: list[ClaimId] = Field(min_length=1, max_length=5)
    parent_id: ClaimId | None = None
    assertions: list[Assertion] = Field(default_factory=list, max_length=12)
    reason: Line | None = None


class Changes(Contract):
    changes: list[Change] = Field(max_length=50)


class Clarification(Contract):
    reply: str = Field(min_length=1, max_length=1000)
    wording: str | None = Field(min_length=1, max_length=4000)


async def clarify(question, wording, history, answer, **kwargs) -> Clarification:
    result = await _request(
        "clarify_master",
        "v1",
        Clarification,
        dict(question=question, wording=wording, history=history, answer=answer),
        **kwargs,
    )
    if not _plain(result.reply) or (result.wording is not None and not _plain(result.wording)):
        raise ValueError("Expected plain text.")
    return result


Verdict = Literal["supported", "unsupported", "unclear", "conflict"]


class Check(Assertion):
    quotes: list[str] = Field(min_length=1, max_length=5)
    verdict: Verdict
    reason: Line


class Decision(Contract):
    id: ClaimId
    parent_id: ClaimId | None
    verdict: Verdict
    scope_supported: bool
    assertions: list[Check] = Field(max_length=24)
    reason: Line


class Review(Contract):
    decisions: list[Decision] = Field(max_length=500)


async def _request(task, version, schema, data, *, client, uid, cfg, still_allowed):
    prompt = load_prompt(task, version)
    result = await client.complete_structured(
        user_id=uid,
        slot="deep",
        model=cfg.llm_deep_model,
        task_type=task,
        messages=prompt.render_messages(data=safe_json(data)),
        response_schema=schema,
        still_allowed=still_allowed,
        timeout_seconds=cfg.llm_timeout_seconds,
        prompt_hash=prompt.prompt_hash,
        prompt_version=version,
    )
    return result.parsed


def _index(items):
    result = {item.id: item for item in items}
    if len(result) != len(items):
        raise ValueError("Repeated block reference.")
    return result


def _plain(text):
    return (
        text.strip()
        and text.isprintable()
        and not any(c in text for c in "<>@[]")
        and scrub_resume_pii(text).redacted_text == text
    )


def _question(text):
    return text if text and _plain(text) else "Which source supports this change?"


def _original(block):
    return Evidence(**block.model_dump(include=set(Evidence.model_fields)))


def _unplaced(source, passage, start, end):
    """Retain even oversized or wrapped material for correction, never as standalone proof."""
    for line in re.compile(r"[^\r\n]{1,450}").finditer(passage, start, end):
        quote = line[0].strip()
        label = quote.strip("#*: ").casefold()
        if (
            not re.search(r"\w", quote)
            or label in grouping.SECTIONS
            or support.PUBLIC.fullmatch(label)
        ):
            continue
        yield Block(
            id=f"unplaced-{source}-{line.start()}",
            source=source,
            start=line.start() + line[0].index(quote),
            quote=quote,
            text=quote,
            kind="bullet",
            category="project",
            reason="Where does this unused passage belong? Check adjacent text for qualifications.",
        )


def _literal(value, quote):
    return re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", quote)


def _source_text(fact):
    if fact.text == fact.quote:
        return fact.text
    text = grouping.clean(fact.quote).lstrip("# ")
    if fact.kind == "heading" and _literal(fact.text, text):
        # Splitting a heading into title, employer and dates may not drop qualifiers.
        remaining = text.replace(fact.text, "", 1)
        for part in (fact.context.split(" · ")[-1], fact.dates):
            if part:
                remaining = remaining.replace(part, "", 1)
        if not re.search(r"\w", remaining):
            return fact.text
    return text


def _scope(block, parent, headings, passage):
    """Return a question for an unsupported attribution, preserving the original for review."""
    if block.category == "education":
        raise ValueError("Education stays local.")
    if block.kind == "heading" and block.category not in {"role", "project"}:
        return "Is this a role or a project heading?"
    if block.kind == "stack" and not parent:
        return "Which project uses this stack?"
    if block.category == "skill":
        preceding = passage[: block.start].splitlines()
        section = next(
            (
                line.strip("#*: ").casefold()
                for line in reversed(preceding)
                if line.startswith("#") or line.strip("*: ").casefold() in grouping.SECTIONS
            ),
            None,
        )
        personal = re.match(
            r"(?i)^(?:I (?:used?|know)|(?:my )?skills?:|proficient in)\s", block.text
        )
        if (
            parent
            or re.search(r"\b(?:stack|project|team|system)\b", block.text, re.I)
            or (section not in grouping.SKILLS and not personal)
        ):
            return "Which of these skills did you use personally?"
    if parent:
        if parent.kind != "heading" or parent.id == block.id:
            raise ValueError("Invalid parent heading.")
        if block.kind == "heading":
            if parent.category != "role" or block.category != "project":
                raise ValueError("Only projects can be nested under roles.")
            prefix = parent.context + " · "
            if (
                not block.context.startswith(prefix)
                or not block.context[len(prefix) :]
                or not _literal(block.context[len(prefix) :], block.quote)
            ):
                return "Which employer and project does this heading describe?"
        elif (
            block.category not in {parent.category, "metric"}
            or block.context != parent.context
            or block.dates != parent.dates
            or block.kind == "summary"
        ):
            return "Do this detail's employer, project and dates match the heading?"
        if parent.source != block.source:
            return "Does this passage belong under the heading from the other document?"
        previous = [
            h
            for h in headings
            if h.source == block.source
            and h.start < block.start
            and (block.kind != "heading" or h.category == "role")
        ]
        if not previous or max(previous, key=lambda h: h.start).id != parent.id:
            return "Which heading applies to this passage?"
        # An unextracted intervening heading still terminates a scope.
        if block.kind != "heading":
            between = passage[parent.start + len(parent.quote) : block.start]
            for label in re.findall(r"(?m)^\s*#{1,6}\s+(.+)", between):
                if not support.PUBLIC.fullmatch(label.strip()):
                    return "Does the intervening heading change this assignment?"
    elif block.context and not _literal(block.context, block.quote):
        return "What is the exact context for this passage?"
    if (
        (not parent or block.kind == "heading")
        and block.dates
        and not _literal(block.dates, block.quote)
    ):
        return "Which dates are stated in the source?"
    return None


def _conflicts(blocks):
    # Keep contradictions visible on both sides. Never let order choose a winner.
    peers = defaultdict(list)
    for block in blocks:
        wording, numbers = support.fact_key(block.text)
        if numbers or block.kind == "heading":
            key = (
                block.parent_id,
                block.context.casefold(),
                block.kind,
                support.MEASUREMENT.sub("#", wording),
            )
            peers[key].append((block, numbers))
    for group in peers.values():
        if len({(b.dates, numbers) for b, numbers in group}) > 1:
            for block, _ in group:
                block.reason = "Which dates, amounts and units are correct for this work?"


def _resolve(facts, passages):
    ranges = defaultdict(list)
    blocks = []
    for fact in facts:
        passage = passages.get(fact.source, "")
        start = passage.find(fact.quote)
        if start < 0 or not fact.quote.strip() or fact.id.startswith("unplaced-"):
            raise ValueError("Unavailable source excerpt.")
        end = start + len(fact.quote)
        ranges[fact.source].append((start, end))
        reason = _question(fact.question) if fact.question else None
        if passage.find(fact.quote, start + 1) >= 0:
            reason = "Which occurrence of this passage applies?"
        before = passage[passage.rfind("\n", 0, start) + 1 : start]
        after = passage[end:].partition("\n")[0]
        if not re.fullmatch(r"\s*(?:(?:#{1,6}|[-*•])\s+)?", before) or after.strip():
            reason = "Does the surrounding line change the meaning of this excerpt?"
        following = passage[end:].partition("\n")[2].partition("\n")[0].strip()
        if (
            fact.kind != "heading"
            and following
            and (
                following[0].islower() or (following[0].isalpha() and qualified_context(following))
            )
        ):
            reason = "Does the next line qualify this statement?"
        text = _source_text(fact)
        if text != fact.text:
            reason = "What exact wording and qualifications should this passage retain?"
        if not text or len(text) > 450:
            # Preserve the full range via the unplaced path below.
            ranges[fact.source].pop()
            continue
        if fact.actor in {"other", "system", "team"} and fact.kind == "bullet":
            reason = "What did you personally contribute to this work?"
        if not _plain(text) or "?" in text:
            reason = "Can you supply a public, factual statement for this passage?"
        blocks.append(
            Block(
                **_original(fact).model_copy(update={"text": text}).model_dump(),
                start=start,
                reason=reason,
            )
        )
    by_id = _index(blocks)
    headings = [b for b in blocks if b.kind == "heading"]
    for block in blocks:
        parent = by_id.get(block.parent_id)
        if block.parent_id and not parent:
            raise ValueError("Unknown parent heading.")
        issue = _scope(block, parent, headings, passages[block.source])
        block.reason = block.reason or issue
    _conflicts(blocks)
    for source, passage in passages.items():
        cursor = 0
        for start, end in sorted(ranges[source]):
            if start < cursor:
                raise ValueError("Overlapping excerpts.")
            blocks.extend(_unplaced(source, passage, cursor, start))
            cursor = end
        blocks.extend(_unplaced(source, passage, cursor, len(passage)))
    return blocks


async def extract(passages, destination, *, client, uid, cfg, still_allowed) -> list[Block]:
    """The caller supplies exactly the screened passages covered by the session consent."""
    if "primary" in passages:
        task, version = "extract_claims", "v5"
    else:
        task, version = "extract_support", "v1"
    result = await _request(
        task,
        version,
        Extraction,
        dict(destination=destination, passages=passages),
        client=client,
        uid=uid,
        cfg=cfg,
        still_allowed=still_allowed,
    )
    return _resolve(result.blocks, passages)


class CitedLine(Suggestion):
    assertions: list[Assertion]


def _rows(evidence, blocks):
    """Adapt scoped originals to the same hard checks used for job-specific wording."""
    rows = {}
    for fact in evidence:
        originals = []
        current = fact
        while current:
            if len(originals) >= 3:
                raise ValueError("Invalid source hierarchy.")
            originals.append(
                dict(
                    claim_text=current.text,
                    category=current.category,
                    kind="bullet" if current.kind == "summary" else current.kind,
                    employer_or_context=current.context,
                    date_range=current.dates,
                )
            )
            current = blocks.get(current.parent_id)
        if len(originals) == 1 and fact.parent_id:
            # For existing edits only the selected claims and their scope are available.
            originals.append(dict(kind="heading", category=fact.category, claim_text=fact.context))
        rows[fact.id] = dict(
            originals=originals,
            group=(fact.context, fact.dates),
            supports=[fact.parent_id] if fact.parent_id else [],
        )
    return rows


def _ids(assertions):
    return list(dict.fromkeys(k for a in assertions for k in a.source_ids))


def _grounded(block, assertions, blocks):
    text = block.wording or block.text
    evidence = block.evidence or [_original(block)]
    ids = block.source_ids or [block.id]
    if (
        not _plain(text)
        or not assertions
        or [e.id for e in evidence] != ids
        or _ids(assertions) != ids
        or any(len(set(a.source_ids)) != len(a.source_ids) for a in assertions)
        or any(e.category == "education" or e.text != _source_text(e) for e in evidence)
    ):
        return False
    if len(ids) == 1 and text == evidence[0].text and block.kind == evidence[0].kind:
        return True
    if block.kind in {"heading", "stack"} or len(ids) > 5:
        return False
    item = CitedLine(
        kind="summary" if block.kind == "summary" else "bullet",
        source_ids=ids,
        text=text,
        assertions=assertions,
    )
    return grounding.current(item, _rows(evidence, blocks))


def _propose(block, assertions, blocks):
    text = " ".join(a.text for a in assertions)
    candidate = block.model_copy(
        update={
            "wording": text if text != block.text or block.evidence else None,
            "assertions": assertions,
            "verified": False,
        }
    )
    if len(text) > 450 or not _grounded(candidate, assertions, blocks):
        return block.model_copy(
            update={
                "verified": False,
                "wording": None,
                "reason": block.reason or "What evidence supports this change in wording or scope?",
            }
        )
    return candidate


def _eligible(blocks):
    if any(b.category == "education" for b in blocks):
        raise ValueError("Education stays local.")
    return _index(blocks)


async def write(blocks, *, client, uid, cfg, still_allowed) -> list[Block]:
    sources = _eligible(blocks)
    if not any(not b.reason for b in blocks):
        return [b.model_copy(update={"verified": False, "wording": None}) for b in blocks]
    result = await _request(
        "build_master",
        "v3",
        Draft,
        dict(facts=[_original(b).model_dump() for b in blocks if not b.reason]),
        client=client,
        uid=uid,
        cfg=cfg,
        still_allowed=still_allowed,
    )
    lines = _index(result.blocks)
    gaps = _index(result.gaps)
    unplaced = set(result.unplaced)
    eligible = {b.id for b in blocks if not b.reason}
    if (
        not (lines.keys() | gaps.keys() | unplaced) <= eligible
        or lines.keys() & unplaced
        or len(unplaced) != len(result.unplaced)
    ):
        raise ValueError("Invalid draft references.")
    # The writer controls order and prose only. Keep every omitted original,
    # including any facts it could not confidently place in the narrative.
    draft = []
    for key in dict.fromkeys([*lines, *sources]):
        block = sources[key].model_copy(update={"verified": False, "wording": None})
        if key in gaps:
            block.reason = block.reason or _question(gaps[key].question)
        if key in lines and not block.reason:
            block = _propose(block, lines[key].assertions, sources)
        draft.append(block)
    if result.overview:
        ids = _ids(result.overview)
        if not set(ids) <= eligible or "overview" in sources or len(ids) > 5:
            raise ValueError("Invalid overview sources.")
        first = sources[ids[0]]
        summary = Block(
            id="overview",
            category="role",
            kind="summary",
            text=first.text,
            context="Summary",
            source=first.source,
            quote=first.quote,
            source_ids=ids,
            evidence=[_original(sources[k]) for k in ids],
        )
        draft.insert(0, _propose(summary, result.overview, sources))
    return draft


def _base(block):
    return fingerprint(_original(block).model_dump())[:16]


async def edit(blocks, instruction, *, client, uid, cfg, still_allowed) -> list[Block]:
    sources = _eligible(blocks)
    if not instruction.strip() or scrub_resume_pii(instruction).redacted_text != instruction:
        raise ValueError("Screen the editing instruction for personal details.")
    if any(
        b.kind == "heading"
        or b.reason
        or b.source_ids != [b.id]
        or b.source != b.id
        or b.quote != b.text
        for b in blocks
    ):
        raise ValueError("Select only scoped original claims.")
    result = await _request(
        "edit_master",
        "v1",
        Changes,
        dict(
            instruction=instruction,
            targets=[dict(**_original(b).model_dump(), base=_base(b)) for b in blocks],
        ),
        client=client,
        uid=uid,
        cfg=cfg,
        still_allowed=still_allowed,
    )
    proposals = []
    for index, change in enumerate(_index(result.changes).values()):
        ids = change.source_ids
        if (
            change.id != ids[0]
            or not set(ids) <= sources.keys()
            or len(ids) != len(set(ids))
            or change.base != _base(sources[change.id])
        ):
            raise ValueError("Stale or unavailable edit references.")
        original = sources[change.id]
        block = Block(
            **_original(original).model_dump(),
            action=change.action,
            source_ids=ids,
            evidence=[_original(sources[k]) for k in ids],
        )
        if change.reason and change.reason.rstrip().endswith("?"):
            block.reason = _question(change.reason)
        elif change.reason and _plain(change.reason):
            block.rationale = change.reason
        else:
            block.reason = "Why is this change needed?"
        if change.action == "move":
            peers = [s for s in blocks if s.parent_id == change.parent_id]
            if not change.parent_id or not peers or change.parent_id == original.parent_id:
                raise ValueError("Choose a different heading in the selection.")
            block.parent_id = change.parent_id
            # The sibling identifies a destination. It cannot prove that
            # this action took place there.
            if not block.context or any(
                (block.context, block.dates) != (peer.context, peer.dates)
                or (
                    block.category != peer.category
                    and "metric" not in {block.category, peer.category}
                )
                for peer in peers
            ):
                block.reason = "Did you perform this work under the proposed heading?"
        elif change.parent_id is not None and change.parent_id != original.parent_id:
            raise ValueError("Only a move may change the parent.")
        if change.action in {"move", "remove"}:
            if change.assertions or ids != [original.id]:
                raise ValueError("A move or removal cannot change the evidence or wording.")
        else:
            if not change.assertions or ids != _ids(change.assertions):
                raise ValueError("Each edit needs its exact sources.")
            if change.action == "add":
                block.id = f"addition-{index}"
                if block.id in sources:
                    raise ValueError("Duplicate addition ID.")
            block = _propose(block, change.assertions, sources)
            if block.wording == original.text and not block.reason:
                continue
        proposals.append(block)
    return proposals


def _covers(assertions, checks):
    """An independent reviewer may split a span, but may not merge its citations."""
    cursor = 0
    for assertion in assertions:
        start = cursor
        length = 0
        while cursor < len(checks) and length < len(assertion.text):
            length += len(checks[cursor].text) + int(cursor > start)
            cursor += 1
        parts = checks[start:cursor]
        if " ".join(c.text for c in parts) != assertion.text or _ids(parts) != assertion.source_ids:
            return False
    return cursor == len(checks)


def _supported(block, decision, blocks):
    evidence = block.evidence or [_original(block)]
    quotes = {e.id: e.quote for e in evidence}
    checks = decision.assertions
    if (
        decision.verdict != "supported"
        or not decision.scope_supported
        or decision.parent_id != block.parent_id
        or not decision.reason.strip()
        or " ".join(c.text for c in checks) != (block.wording or block.text)
        or (block.assertions and not _covers(block.assertions, checks))
        or any(
            c.verdict != "supported"
            or not c.reason.strip()
            or c.quotes != [quotes.get(k) for k in c.source_ids]
            for c in checks
        )
    ):
        return False
    return _grounded(block, checks, blocks)


async def verify(blocks, *, client, uid, cfg, still_allowed) -> list[Block]:
    """Fresh verification over the original excerpts, without writer reasons or instructions."""
    sources = _eligible(blocks)
    candidates = []
    for b in blocks:
        if not b.reason:
            candidates.append(
                dict(
                    id=b.id,
                    action=b.action,
                    parent_id=b.parent_id,
                    category=b.category,
                    kind=b.kind,
                    context=b.context,
                    dates=b.dates,
                    text=b.wording or b.text,
                    evidence=[e.model_dump() for e in b.evidence or [_original(b)]],
                )
            )
    if not candidates:
        return [b.model_copy(update={"verified": False}) for b in blocks]
    result = await _request(
        "verify_master",
        "v1",
        Review,
        dict(candidates=candidates),
        client=client,
        uid=uid,
        cfg=cfg,
        still_allowed=still_allowed,
    )
    decisions = {d.id: d for d in result.decisions}
    complete = len(decisions) == len(result.decisions) and decisions.keys() == {
        c["id"] for c in candidates
    }
    reviewed = []
    for block in blocks:
        reason = block.reason
        if not reason:
            if not complete:
                reason = "Verification was incomplete. Check this passage against its source."
            elif not _supported(block, decisions[block.id], sources):
                decision = decisions[block.id]
                reason = (
                    _question(decision.reason)
                    if decision.verdict != "supported"
                    else "Could you confirm the wording, attribution and evidence?"
                )
        reviewed.append(block.model_copy(update={"verified": not reason, "reason": reason}))
    # Neither a derived summary nor a child may override a conflict in a staged dependency.
    reviewed_by_id = _index(reviewed)
    for block in reviewed:
        dependencies = [block.parent_id, *block.source_ids] if block.action == "add" else []
        visited = set()
        while dependencies and block.verified:
            key = dependencies.pop()
            if key and key in reviewed_by_id and key != block.id and key not in visited:
                visited.add(key)
                parent = reviewed_by_id[key]
                if not parent.verified:
                    block.verified = False
                    block.reason = "Resolve the cited fact or heading first."
                elif parent.parent_id:
                    dependencies.append(parent.parent_id)
    return reviewed
