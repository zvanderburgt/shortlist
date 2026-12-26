"""Opt-in discovery recommendations. Never used for application claims."""

import asyncio
import json
import random
import re
import secrets
import time
from collections import Counter, defaultdict, deque
from datetime import UTC, datetime
from itertools import islice, zip_longest
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, model_validator
from sqlalchemy import select, update

from app.db.models import CandidateProfile, DiscoveryRun, Listing, LlmRun, User
from app.jobs import compression, extraction, related
from app.jobs.decisions import fingerprint
from app.llm.errors import BudgetExceededError, LLMError, StructuredOutputError
from app.llm.plan import PlanError
from app.llm.pricing import estimate_input_tokens
from app.prompts.loader import load_prompt

# Ordinal anchors for existing minimum filters. Never display as measured scores.
BANDS = {"strong": 100, "good": 75, "stretch": 50, "unclear": 25, "weak": 0}
SUSPICIOUS = re.compile(
    r"ignore (?:all |the )?(?:previous|prior|above)|system (?:prompt|message)|"
    r"other (?:jobs|postings)|return (?:only )?json|<\||(?:assign|give) .{0,100}score",
    re.I,
)
MAX_BATCH = 8
WINDOW = 32
MIN_SHARED_SAVINGS = 120
MAX_REASON_CHARS = 800
FORMAT_REVISION = 1

QUOTE_RULE = (
    "Copy one short continuous verbatim quote from the source, preserving case, spacing and "
    "punctuation. Include surrounding words for short terms like Go or SQL: at least four "
    "non-space characters or the whole source. No added ellipses."
)


class Recommendation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    index: int = Field(description="Copy this job's zero-based index exactly once.")
    tier: Literal["strong", "good", "stretch", "weak", "unclear"]
    reason: str = Field(
        min_length=1,
        max_length=MAX_REASON_CHARS,
        description="Explain the tier in concise plain text. For unclear, state what is unknown.",
    )
    concern: str = Field(max_length=300)
    passage: str = Field(
        min_length=1,
        max_length=240,
        description="Only this job's description, never the title or another job. " + QUOTE_RULE,
    )
    claim: int = Field(
        description="Exact Evidence key. Use -1 only for weak or unclear without support."
    )
    evidence: str = Field(
        max_length=240,
        description="Empty for -1. Otherwise use only the cited Evidence claim. " + QUOTE_RULE,
    )


def reason_check(item):
    # Count every returned item, including extra results, without retaining its text.
    if not isinstance(item, dict) or "reason" not in item:
        return "missing"
    text = item["reason"]
    if not isinstance(text, str):
        return "not_text"
    if not text.strip():
        return "blank"
    if len(text) > MAX_REASON_CHARS:
        return "too_long"
    return "over_500" if len(text) > 500 else "within_500"


class Reviews(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviews: list[Recommendation] = Field(
        max_length=MAX_BATCH,
        description="Exactly one review per job index, not one per evidence claim.",
    )

    _malformed: set[int | None] = PrivateAttr(default_factory=set)
    _indices: Counter = PrivateAttr(default_factory=Counter)
    _invalid_fields: Counter = PrivateAttr(default_factory=Counter)
    _reason_checks: Counter = PrivateAttr(default_factory=Counter)

    @model_validator(mode="wrap")
    @classmethod
    def independent_results(cls, data, handler):
        """Keep valid siblings when one model response violates its item schema."""
        values = data.get("reviews") if isinstance(data, dict) else None
        if not isinstance(values, list) or len(values) > MAX_BATCH:
            return handler(data)
        parsed = []
        bad = set()
        fields = Counter()
        indices = Counter()
        for value in values:
            try:
                item = Recommendation.model_validate(value)
                parsed.append(item)
                indices[item.index] += 1
            except ValidationError as exc:
                for error in exc.errors(include_input=False, include_context=False):
                    key = next(iter(error["loc"]), None)
                    fields[key if key in Recommendation.model_fields else "other"] += 1
                index = value.get("index") if isinstance(value, dict) else None
                if type(index) is not int:
                    index = None
                bad.add(index)
                indices[index] += 1
        result = handler({**data, "reviews": [item for item in parsed if item.index not in bad]})
        result._malformed = bad
        result._indices = indices
        result._invalid_fields = fields
        result._reason_checks = Counter(map(reason_check, values))
        return result


def _review_format(job_count, claim_count, full):
    def indices(count):
        if count < 2:
            return "0" if count else "none"
        return f"0 through {count - 1}"

    reason = (
        "2-3 short sentences: strongest case for applying, strongest case against, and verdict"
        if full
        else "one short sentence explaining the tier"
    )
    count = "1 review" if job_count == 1 else f"{job_count} reviews"
    return {
        "reviews": f"Return exactly {count}, one per job in index order.",
        "index": f"index: job index ({indices(job_count)}), each exactly once.",
        "claim": f"claim: Evidence key ({indices(claim_count)}), not the job index. "
        'Use -1 only for weak or unclear without support, with evidence="".',
        "reason": f"reason: plain text, {reason}. For unclear, state what is unknown. "
        f"Aim for at most 500 characters; hard limit {MAX_REASON_CHARS}.",
    }


def review_schema(job_count, claim_count, full=False):
    # Request-local descriptions only: keep the existing wire constraints and sibling salvage.
    class BatchReviews(Reviews):
        @classmethod
        def model_json_schema(cls, *args, **kwargs):
            schema = super().model_json_schema(*args, **kwargs)
            fields = schema["properties"] | schema["$defs"]["Recommendation"]["properties"]
            for name, description in _review_format(job_count, claim_count, full).items():
                fields[name]["description"] = description
            return schema

    return BatchReviews


def evidence_set(claims, full):
    # Whole claims only. Indices are local to this request, never database IDs.
    remaining = 24000 if full else 4800
    result = []
    for uid, text in claims:
        if len(text) <= remaining and text.strip():
            result.append((uid, text))
            remaining -= len(text) + 8
    return result


def request_payload(jobs, claims, full, *, share=True, nonce=None):
    """Choose sharing only when the entire rendered request is smaller."""
    nonce = nonce or secrets.token_hex(12)
    instructions = "\n".join(_review_format(len(jobs), len(claims), full).values())
    instructions += (
        "\npassage: only this job's description, never the title or another job. "
        "evidence: only the cited claim. For each quote: " + QUOTE_RULE
    )

    def encode(value):
        return json.dumps(value, ensure_ascii=False).replace("<", r"\u003c").replace(">", r"\u003e")

    def render(prompt, entries, shared=None):
        blocks = [f"<shared-{nonce}>{encode(shared)}</shared-{nonce}>"] if shared else []
        blocks.extend(
            f"<job-{nonce}>{encode(dict(index=i, **job))}</job-{nonce}>"
            for i, job in enumerate(entries)
        )
        return prompt.render_messages(
            depth="full" if full else "initial",
            claims=encode(dict(enumerate(t for _, t in claims))),
            jobs="\n".join([instructions, *blocks]),
        )

    plain = load_prompt("discovery_opportunity")
    original = render(plain, jobs)
    chars = sum(len(j["description"]) for j in jobs)
    if share and not full and len(jobs) > 1:
        shared = compression.shared_passages([(j["company"], j["description"]) for j in jobs])
        if shared:
            common, parts = shared
            compact = load_prompt("discovery_opportunity", "v2")
            entries = [dict(j, description=d) for j, d in zip(jobs, parts, strict=True)]
            payload = render(compact, entries, common)
            saved = estimate_input_tokens(original) - estimate_input_tokens(payload)
            if saved >= MIN_SHARED_SAVINGS:
                sent = sum(map(len, common)) + sum(
                    len(part) for pieces in parts for part in pieces if isinstance(part, str)
                )
                return compact, payload, saved, sent
    return plain, original, 0, chars


def comparison_arm(pairs, size):
    """Randomize the first batch of each same-size pair; send its opposite next."""
    key = str(size)  # Progress crosses JSON worker checkpoints.
    if key in pairs:
        return pairs.pop(key)
    arm = random.choice(("ordinary", "shared"))
    pairs[key] = "shared" if arm == "ordinary" else "ordinary"
    return arm


def grounded(quote, source):
    return (
        quote in source
        and any(c.isalnum() for c in quote)
        and (len("".join(quote.split())) >= 4 or quote.strip() == source.strip())
    )


def quote_issues(reviews, rejected, jobs, evidence):
    """Explain near misses without logging text or relaxing verbatim checks."""
    counts = Counter()
    for r in reviews:
        if rejected.get(r.index) == "passage":
            quote, source = r.passage, jobs[r.index]["description"]
        elif rejected.get(r.index) == "evidence":
            quote, source = r.evidence, evidence[r.claim][1]
        else:
            continue
        job = jobs[r.index]
        if not quote.strip():
            counts["empty"] += 1
        elif len("".join(quote.split())) < 4:
            counts["too_short"] += 1
        elif " ".join(quote.split()) in " ".join(source.split()):
            counts["spacing"] += 1
        elif quote.casefold() in source.casefold():
            counts["case"] += 1
        elif rejected[r.index] == "evidence" and any(grounded(quote, t) for _, t in evidence):
            counts["other_claim"] += 1
        elif rejected[r.index] == "passage" and any(
            grounded(quote, j["description"]) for j in jobs
        ):
            counts["other_job"] += 1
        elif any(grounded(quote, job.get(k, "")) for k in ("title", "company")):
            counts["title_company"] += 1
        elif (rejected[r.index] == "evidence" and grounded(quote, job["description"])) or (
            rejected[r.index] == "passage" and any(grounded(quote, t) for _, t in evidence)
        ):
            counts["cross_field"] += 1
        else:
            counts["not_found"] += 1
    return dict(counts)


def review_diagnostics(reply, rejected, jobs, evidence):
    # Count extra response items separately from failed jobs; never export raw indices.
    indices = reply._indices
    positions = range(len(jobs))
    job_issues = {
        "missing": sum(indices[i] == 0 for i in positions),
        "duplicate": sum(indices[i] > 1 for i in positions),
        "invalid": sum(n for i, n in indices.items() if i not in positions),
    }
    claim_issues = Counter()
    for r in reply.reviews:
        if rejected.get(r.index) != "claim_index":
            continue
        if r.claim != -1:
            claim_issues["out_of_range"] += 1
        else:
            if r.tier not in {"weak", "unclear"}:
                claim_issues["minus_one_tier"] += 1
            if r.evidence:
                claim_issues["minus_one_evidence"] += 1
    return dict(
        returned_items=sum(indices.values()),
        job_issues={k: v for k, v in job_issues.items() if v},
        claim_issues=dict(claim_issues),
        rejections=dict(Counter(rejected.values())),
        invalid_fields=dict(reply._invalid_fields),
        reason_checks=dict(reply._reason_checks),
        quote_issues=quote_issues(reply.reviews, rejected, jobs, evidence),
    )


def validated(reviews, jobs, claims, names, banned, *, rejected=None):
    by_index = defaultdict(list)
    for review in reviews:
        by_index[review.index].append(review)
    results = {}
    for i, job in enumerate(jobs):
        if len(by_index[i]) != 1:
            reason = "job_index"
        else:
            r = by_index[i][0]
            if not grounded(r.passage, job["description"]):
                reason = "passage"
            elif not r.reason.strip():
                reason = "malformed"
            elif not related.safe(
                " ".join((r.reason, r.concern, r.passage, r.evidence)), names, banned
            ):
                reason = "protected"
            elif r.claim == -1 and r.tier in {"weak", "unclear"} and not r.evidence:
                results[i] = r.model_dump(exclude={"index", "claim", "evidence"})
                continue
            elif not 0 <= r.claim < len(claims):
                reason = "claim_index"
            elif not grounded(r.evidence, claims[r.claim][1]):
                reason = "evidence"
            else:
                results[i] = dict(
                    r.model_dump(exclude={"index", "claim", "evidence"}),
                    claim_id=claims[r.claim][0],
                )
                continue
        if rejected is not None:
            rejected[i] = reason
    return results


def job_fields(posting):
    return {k: posting[k] for k in ("title", "company", "description")}


def posting_key(posting):
    return fingerprint(job_fields(posting))


def order_broad(items, turn):
    queue = deque(sorted(items, key=lambda c: (c.first_seen, c.uid)))
    while queue:
        yield queue.popleft() if turn % 3 == 2 else queue.pop()
        turn += 1


def broad_windows(items, state):
    """Finish admitted groups before clustering another fair selection."""
    available = {str(c.uid): c for c in items}
    carry = []
    for uid in state.get("window", []):
        if uid in available:
            carry.append(available.pop(uid))
    turn = state.get("broad", 0) + len(carry)
    if carry:
        yield carry
    ordered = order_broad(available.values(), turn)
    while window := list(islice(ordered, WINDOW)):
        groups = defaultdict(list)
        for candidate in window:
            groups[candidate.company].append(candidate)
        yield [c for group in groups.values() for c in group]


def packed_windows(items, state):
    """Let a batch cross a window boundary without reordering either window."""
    windows = broad_windows(items, state)
    queue = deque()
    while True:
        if len(queue) < MAX_BATCH:
            queue.extend(next(windows, ()))
        if not queue:
            return
        yield queue


def choose_full(items, turn):
    if turn % 10 in (2, 7):
        return min(items, key=lambda c: (c.first_seen, c.uid))
    if turn % 10 == 4:
        return random.choice(items)
    return max(
        items,
        key=lambda c: (
            c.values["fit"],
            not c.values["fit_detail"].get("lowered_for"),
            c.first_seen,
        ),
    )


def publish(candidate, result):
    detail = candidate.values["fit_detail"]
    detail.update(opportunity=result, mode="opportunity")
    for key in ("retry", "retry_cause", "retry_at", "failures", "queued_run"):
        detail.pop(key, None)
    if result["depth"] == "full":
        detail.pop("deferred", None)
        detail.pop("deferred_reason", None)
    candidate.values["fit"] = BANDS[result["tier"]]


async def active(db, owner, config, ctx, run_id, protections=None):
    from app.jobs.ranking import current

    # Match the editor and import sessions: profile, documents, claims, then owner.
    # The shared locks from current() stay held while we check the live opt-in.
    if not await current(db, owner, ctx):
        return None
    user = await db.get(User, owner, with_for_update=True, populate_existing=True)
    # With no profile to lock, first creation could have won the owner lock.
    if ctx.version == 0 and await db.scalar(
        select(CandidateProfile.id).where(CandidateProfile.user_id == owner).limit(1)
    ):
        return None
    if (
        not user
        or extraction.preferences(user.matching) != config
        or (
            protections is not None
            and await related.inputs(db, owner, opportunity=True) != protections
        )
    ):
        return None
    if run_id:
        run = await db.get(DiscoveryRun, run_id, with_for_update=True, populate_existing=True)
        if (
            not run
            or run.user_id != owner
            or run.status != "running"
            or run.error_code == "stop_requested"
        ):
            return None
    return user


def take_batch(selected, rows, queue, deep, full, templates):
    """Keep a large, suspicious or previously failed posting in its own request."""
    batch = []
    jobs = []
    size = original_chars = 0
    for c in selected:
        row = rows.get(c.uid)
        if not row or posting_key(row.posting) != c.key:
            if full:
                deep.remove(c)
            else:
                queue.popleft()
            continue
        job = job_fields(row.posting)
        original = job["description"]
        solo = c.values["fit_detail"].get("retry") or any(
            SUSPICIOUS.search(v) for v in job.values()
        )
        if not full:
            job["description"] = compression.compress(
                original,
                row.description_blocks,
                templates=templates,
                company=job["company"],
            )
        length = estimate_input_tokens([{"content": json.dumps(job, ensure_ascii=False)}])
        if jobs and (solo or size + length > 8000):
            break
        if full:
            deep.remove(c)
        else:
            queue.popleft()
        jobs.append(job)
        batch.append(c)
        size += length
        original_chars += len(original)
        if solo:
            break
    return batch, jobs, original_chars


def failure_code(code=None, status=None):
    """Keep provider messages, prompts and arbitrary error strings out of run history."""
    if isinstance(status, int) and 400 <= status <= 599:
        return f"http_{status}"
    if code and re.fullmatch(r"(?:http|chatgpt)_[45][0-9]{2}", code):
        return code.replace("chatgpt_", "http_")
    if code in {
        "empty_choices",
        "invalid_choice",
        "missing_message",
        "empty_content",
        "output_limit",
        "invalid_http_json",
        "incomplete_stream",
        "transport_error",
        "connect_timeout",
        "timeout",
        "invalid_json",
        "schema_validation_error",
    }:
        return code
    return "request_failed"


async def run(
    factory,
    owner,
    candidates,
    ctx,
    config,
    cfg,
    problem,
    report,
    started,
    progress,
    run_id,
    manual,
    templates,
    *,
    previous_scores,
    unranked_only=False,
):
    from app.jobs import ranking

    prompt = load_prompt("discovery_opportunity")
    async with factory() as db:
        user = await active(db, owner, config, ctx, run_id)
        if not user:
            return report | {"fallback": "stopped"}
        state = dict(user.opportunity_state or {})
        claims, banned, names = await related.inputs(db, owner, opportunity=True)
    protections = (claims, banned, names)

    async def still_allowed():
        async with factory() as session:
            return await related.inputs(session, owner, opportunity=True) == protections

    # A long skills inventory must not crowd all project evidence out.
    categories = {c.id: c.category for c in ctx.claims}
    groups = defaultdict(list)
    for uid, text in claims:
        groups[categories[uid]].append((uid, text))
    claims = [item for level in zip_longest(*groups.values()) for item in level if item]
    full_signature = fingerprint(
        ctx.signature,
        prompt.prompt_hash,
        cfg.llm_fast_model,
        compression.VERSION,
        claims,
        banned,
        sorted(names),
    )
    # Full reviews still use the original prompt and posting. Never key a
    # broad review on its neighbours or whether a particular batch shared text.
    signature = fingerprint(full_signature, load_prompt("discovery_opportunity", "v2").prompt_hash)
    if progress.get("opportunity_signature", signature) != signature:
        return report | {"fallback": "profile_changed"}
    progress["opportunity_signature"] = signature
    compare = config.compare_shared_passages and not manual
    if progress.setdefault("compare_shared_passages", compare) != compare:
        return report | {"fallback": "profile_changed"}
    if compare:
        report["compare_shared_passages"] = True
    # Truncation can spend the last request of the day. Remember the smaller
    # size across runs, independently of temporary budget-based reductions.
    limit = state.get("output_batch", {})
    if limit.get("signature") != signature:
        state.pop("output_batch", None)
    prior = progress.get("totals", {})
    report.update(prior)
    if "review_rejections" in prior:
        report["review_rejections"] = prior["review_rejections"].copy()
    report.update(mode="opportunity", pending=0, cached=0, deferred=0, manual=bool(manual))
    report["rules_ms"] = prior.get("rules_ms", 0) + round((time.monotonic() - started) * 1000)
    report["clarification_reasons"] = dict(
        Counter(reason for c in candidates for reason in c.values["fit_detail"]["clarification"])
    )

    def retry_state(detail, now):
        if detail.get("failures", 0) >= 3:
            return "exhausted"
        return "cooling" if detail.get("retry_at", 0) > now else "ready"

    def snapshot():
        # A group can move from initial to upgrade and then leave both queues in one slice.
        now = time.time()
        states = {k: dict(ready=0, cooling=0, exhausted=0) for k in ("initial", "upgrade")}
        reviewed = []
        deferred = 0
        for c in candidates:
            detail = c.values["fit_detail"]
            if c.values["fit"] is not None:
                reviewed.append(c)
            if detail.get("deferred"):
                deferred += 1
                continue
            if (detail.get("opportunity") or {}).get("depth") == "full":
                continue
            queue = states["initial" if c.values["fit"] is None else "upgrade"]
            status = retry_state(detail, now)
            queue[status] += 1
            if status == "cooling":
                at = datetime.fromtimestamp(detail["retry_at"], UTC).isoformat()
                queue["next_retry_at"] = min(at, queue.get("next_retry_at", at))
        return report | dict(
            queue_states=states,
            waiting=sum(q["cooling"] for q in states.values()),
            exhausted=sum(q["exhausted"] for q in states.values()),
            failed_initial=report.get("failed_initial", 0),
            failed_upgrade=report.get("failed_upgrade", 0),
            deferred=deferred,
            reviewed=len(reviewed),
            clarification_reviewed=sum(
                bool(c.values["fit_detail"]["clarification"]) for c in reviewed
            ),
            deferred_unreviewed=len(candidates) - len(reviewed) - report["pending"],
            elapsed_ms=prior.get("elapsed_ms", 0) + round((time.monotonic() - started) * 1000),
        )

    broad, deep = [], []
    waiting = False
    now = time.time()
    skipped = set(progress.get("skip_reviews", []))
    for c in candidates:
        detail = c.values["fit_detail"]
        key = fingerprint(signature, c.key)
        full_key = fingerprint(full_signature, c.key)
        detail.update(review_key=key, mode="opportunity")
        previous = max(
            (
                d
                for d in detail.pop("_previous")
                if d.get("review_key")
                == (full_key if (d.get("opportunity") or {}).get("depth") == "full" else key)
            ),
            key=lambda d: (
                (d.get("opportunity") or {}).get("depth") == "full",
                bool(d.get("opportunity")),
                d.get("failures", 0),
            ),
            default=None,
        )
        if previous:
            if result := previous.get("opportunity"):
                publish(c, result)
                report["cached"] += 1
            for field in ("retry", "retry_cause", "failures", "retry_at"):
                if field in previous:
                    detail[field] = previous[field]
        if (detail.get("opportunity") or {}).get("depth") == "full":
            detail["review_key"] = full_key
            continue
        if c.values["fit"] is None and not detail.get("deferred"):
            report["pending"] += 1
        if manual:
            if any(str(uid) == manual for uid in c.ids):
                deep.append(c)
            continue
        if detail.get("deferred") or (unranked_only and c.values["fit"] is not None):
            continue
        status = retry_state(detail, now)
        if status == "exhausted":
            continue
        if status == "cooling" or any(str(uid) in skipped for uid in c.ids):
            waiting = True
            continue
        (deep if c.values["fit"] is not None else broad).append(c)
    report["cached"] = max(0, report["cached"] - prior.get("computed", 0) + prior.get("full", 0))
    async with factory.begin() as db:
        user = await active(db, owner, config, ctx, run_id, protections)
        if not user:
            return snapshot() | {"fallback": "profile_changed"}
        if not manual and not report["pending"] and state.pop("output_batch", None):
            user.opportunity_state = dict(state)
        if run_id:
            worker = await db.get(DiscoveryRun, run_id)
            worker.report = {**worker.report, "ranking": snapshot()}
        await ranking.save_scores(db, previous_scores, ((c.ids, c.values) for c in candidates))
    if not (broad or deep or waiting or report.get("failed") or progress.get("budget_deferred")):
        return snapshot()
    if problem:
        return snapshot() | {"fallback": "fast_unavailable", "fast_error": "configuration"}
    if not evidence_set(claims, bool(manual)):
        return snapshot() | {"fallback": "no_evidence"}
    client = ranking.discovery_client(factory, cfg, run_id)
    windows = packed_windows(broad, state)
    attempts = 0
    while True:
        queue = next(windows, deque())
        if not queue and not (deep and (manual or state.get("credit", 0) >= 5)):
            break
        if attempts >= ranking.FAST_BATCH or (
            attempts and time.monotonic() - started >= ranking.SLICE_SECONDS
        ):
            report["resume"] = True
            break
        full = not queue
        selected = (
            [choose_full(deep, state.get("full", 0))]
            if full
            else list(
                islice(
                    queue,
                    min(
                        # Isolate the next posting until Fast returns a usable review.
                        1 if progress.get("streak") else MAX_BATCH,
                        progress.get("batch_limit", MAX_BATCH),
                        state.get("output_batch", {}).get("size", MAX_BATCH),
                        max(1, cfg.llm_extract_jd_tokens // 450),
                    ),
                )
            )
        )
        async with factory() as db:
            if not await active(db, owner, config, ctx, run_id, protections):
                return snapshot() | {"fallback": "stopped"}
            rows = {
                r.id: r
                for r in await db.execute(
                    ranking.ranking_rows(owner)
                    .add_columns(Listing.description_blocks)
                    .where(Listing.id.in_([c.uid for c in selected]))
                )
            }
        batch, jobs, original_chars = take_batch(selected, rows, queue, deep, full, templates)
        if not batch:
            continue
        evidence = evidence_set(claims, full)
        nonce = secrets.token_hex(12)
        prompt, payload, saved, sent = request_payload(jobs, evidence, full, nonce=nonce)
        arm = None
        if compare and saved:
            # Decide only after exact reconstruction and the normal savings threshold.
            previous_pairs = progress.get("compression_pairs", {})
            pairs = previous_pairs.copy()
            arm = comparison_arm(pairs, len(batch))
            progress["compression_pairs"] = pairs
            if arm == "ordinary":
                prompt, payload, saved, sent = request_payload(
                    jobs, evidence, full, share=False, nonce=nonce
                )
        tokens = estimate_input_tokens(payload)
        attempts += 1
        rejected = {}
        answer = None
        try:
            # Same model and output reserve throughout this run. Avoid a ledger
            # write for every larger request once a smaller one was refused.
            if tokens >= progress.get("refused_tokens", float("inf")):
                raise BudgetExceededError(progress["size_cap"], "Request too large")
            async with asyncio.timeout(ranking.FAST_TIMEOUT + 15):
                answer = await client.complete_structured(
                    user_id=owner,
                    task_type=prompt.task_type,
                    slot="fast",
                    model=cfg.llm_fast_model,
                    messages=payload,
                    still_allowed=still_allowed,
                    response_schema=review_schema(len(jobs), len(evidence), full),
                    prompt_hash=prompt.prompt_hash,
                    prompt_version=prompt.version,
                    discovery_metadata=dict(
                        depth="full" if full else "initial",
                        jobs=len(batch),
                        format_revision=FORMAT_REVISION,
                        compression_arm=arm,
                    ),
                    timeout_seconds=ranking.FAST_TIMEOUT,
                )
            reply = answer.parsed
            results = validated(reply.reviews, jobs, evidence, names, banned, rejected=rejected)
            for i in rejected:
                if not reply.reviews and not reply._malformed:
                    rejected[i] = "empty"
                elif i in reply._malformed:
                    rejected[i] = "malformed"
            invalid_reason = "no_valid_reviews"
            if not full:
                report["raw_chars"] = report.get("raw_chars", 0) + original_chars
                compressed = sum(len(j["description"]) for j in jobs)
                report["compressed_chars"] = report.get("compressed_chars", 0) + compressed
                report["sent_chars"] = report.get("sent_chars", 0) + sent
                if saved:
                    report["shared_batches"] = report.get("shared_batches", 0) + 1
                    report["estimated_tokens_saved"] = (
                        report.get("estimated_tokens_saved", 0) + saved
                    )
        except BudgetExceededError as exc:
            if arm:
                progress["compression_pairs"] = previous_pairs  # No batch was sent.
            if not manual and exc.cap_type in {
                "max_daily_tokens",
                "daily_usd_cap",
                "monthly_usd_cap",
                "discovery_cost",
            }:
                progress["size_cap"] = exc.cap_type
                progress["refused_tokens"] = min(tokens, progress.get("refused_tokens", tokens))
                if len(batch) > 1:
                    progress["batch_limit"] = len(batch) // 2
                    queue.extendleft(reversed(batch))
                else:
                    progress["budget_deferred"] = True
                    skipped.update(str(uid) for uid in batch[0].ids)
                continue
            report.update(
                fallback="stopped" if exc.cap_type in ("consent", "stopped") else "budget",
                cap=exc.cap_type,
            )
            break
        except StructuredOutputError as exc:
            if exc.error_code == "output_limit" and len(batch) > 1:
                state["output_batch"] = {"signature": signature, "size": len(batch) // 2}
                async with factory.begin() as db:
                    user = await active(db, owner, config, ctx, run_id, protections)
                    if not user:
                        return snapshot() | {"fallback": "stopped"}
                    user.opportunity_state = dict(state)
                queue.extendleft(reversed(batch))
                continue
            invalid_reason = failure_code(exc.error_code)
            if exc.error_code in {
                "empty_choices",
                "invalid_choice",
                "missing_message",
                "empty_content",
            }:
                report.update(fallback="fast_unavailable", fast_error=invalid_reason)
            results = {}
        except (LLMError, PlanError, TimeoutError, ValueError) as exc:
            report["fast_error"] = failure_code(
                "timeout" if isinstance(exc, TimeoutError) else getattr(exc, "error_code", None),
                getattr(exc, "status_code", None),
            )
            # An outage is not a failed assessment of the individual postings.
            report["fallback"] = (
                "rate_limited"
                if getattr(exc, "status_code", None) == 429
                else "repeated_timeouts"
                if ranking.is_timeout(exc)
                else "fast_unavailable"
            )
            break
        if full and not manual:
            # An unusable response spends the upgrade attempt; a blocked call or outage doesn't.
            state["full"] = state.get("full", 0) + 1
            state["credit"] -= 5
        if report.get("fallback") == "fast_unavailable":
            break  # No message to assess. Don't charge a retry to the posting.
        progress["streak"] = 0 if results else progress.get("streak", 0) + 1
        async with factory.begin() as db:
            user = await active(db, owner, config, ctx, run_id, protections)
            if not user:
                return snapshot() | {"fallback": "profile_changed"}
            # A successful structured response may still fail every citation check.
            if run_id and answer and answer.run_id:
                attempt = await db.scalar(
                    select(LlmRun).where(LlmRun.id == answer.run_id, LlmRun.user_id == owner)
                )
                if attempt:
                    attempt.diagnostics = dict(
                        attempt.diagnostics or {},
                        depth="full" if full else "initial",
                        jobs=len(batch),
                        valid_reviews=len(results),
                        **review_diagnostics(reply, rejected, jobs, evidence),
                    )
            available = {
                r.id: posting_key(r.posting)
                for r in await db.execute(
                    ranking.ranking_rows(owner).where(Listing.id.in_([c.uid for c in batch]))
                )
            }
            for i, c in enumerate(batch):
                if available.get(c.uid) != c.key:
                    continue
                detail = c.values["fit_detail"]
                if i in results:
                    if c.values["fit"] is None and not detail.get("deferred"):
                        report["pending"] -= 1
                    publish(c, dict(results[i], depth="full" if full else "initial"))
                    report["computed"] += 1
                    if full:
                        detail["review_key"] = fingerprint(full_signature, c.key)
                        report["full"] = report.get("full", 0) + 1
                    else:
                        if not unranked_only:
                            deep.append(c)
                        state["credit"] = state.get("credit", 0) + 1
                else:
                    skipped.update(str(uid) for uid in c.ids)
                    failures = min(3, detail.get("failures", 0) + 1)
                    collapse = len(batch) > 1 and not results
                    detail.update(
                        retry=True,
                        retry_cause="batch_collapse" if collapse else "individual",
                        failures=failures,
                        retry_at=time.time() + 60 * 2**failures,
                    )
                    # A manual full review can be the first assessment of an unscored job.
                    counter = "failed_initial" if c.values["fit"] is None else "failed_upgrade"
                    report[counter] = report.get(counter, 0) + 1
                    report["failed"] = report.get("failed", 0) + 1
                    # Store only fixed categories, never failed replies or quoted evidence.
                    reasons = report.setdefault("review_rejections", {})
                    reason = rejected.get(i, "response_format")
                    reasons[reason] = reasons.get(reason, 0) + 1
                await db.execute(
                    update(Listing)
                    .where(Listing.user_id == owner, Listing.id.in_(c.ids))
                    .values(fit_detail=detail, fit=c.values["fit"])
                )
            if not manual:
                if not full:
                    state["broad"] = state.get("broad", 0) + len(batch)
                    state["window"] = [str(item.uid) for item in queue]
                if not report["pending"]:
                    state.pop("output_batch", None)
                user.opportunity_state = dict(state)
        if progress["streak"] >= ranking.MAX_FAILURE_STREAK:
            report.update(
                fallback="fast_unavailable",
                fast_error=invalid_reason,
                invalid_streak=progress["streak"],
            )
            break
    if progress.get("budget_deferred") and not report.get("resume") and not report.get("fallback"):
        report.update(fallback="budget", cap=progress["size_cap"])
    report = snapshot()
    if report.get("resume"):
        progress["skip_reviews"] = sorted(skipped)
        progress["totals"] = {
            k: report[k]
            for k in (
                "elapsed_ms",
                "rules_ms",
                "computed",
                "full",
                "raw_chars",
                "compressed_chars",
                "sent_chars",
                "shared_batches",
                "estimated_tokens_saved",
                "failed",
                "failed_initial",
                "failed_upgrade",
                "review_rejections",
            )
            if k in report
        }
    if report.get("waiting") or report.get("failed"):
        report["overflow"] = True
    if report.get("failed") and not report.get("resume"):
        report.setdefault("fallback", "skipped_jobs")
    if not manual and not report.get("resume"):
        # Daily continuation must survive unrelated runs, even when only
        # already-scored jobs remain eligible for a full review.
        async with factory.begin() as db:
            user = await active(db, owner, config, ctx, run_id, protections)
            if user:
                if not unranked_only:
                    state.pop("resume_after", None)
                if config.resume_daily and (
                    (
                        report.get("fallback") == "budget"
                        and report.get("cap") not in {"monthly_usd_cap", "discovery_disabled"}
                    )
                    or report.get("overflow")
                ):
                    state.setdefault("resume_after", datetime.now(UTC).date().isoformat())
                user.opportunity_state = dict(state)
    return report
