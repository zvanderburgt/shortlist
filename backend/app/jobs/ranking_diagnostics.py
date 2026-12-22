"""Allowlisted, text-free ranking export. Never serialize a report or ledger row wholesale."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.db.models import LlmRun
from app.jobs.discovery import utc
from app.jobs.opportunity import FORMAT_REVISION, Recommendation, failure_code
from app.llm.ledger import opportunity_metadata, provider_id
from app.llm.pricing import BUILTIN_MODEL_PRICING_USD_PER_1M

LIMIT = 50
TASKS = (
    "discovery_opportunity",
    "discovery_jd",
    "discovery_jd:repair",
    "discovery_skills",
    "discovery_skills:repair",
)
REJECTIONS = (
    "empty",
    "malformed",
    "job_index",
    "passage",
    "protected",
    "claim_index",
    "evidence",
    "response_format",
)
DETAILS = {
    "rejections": REJECTIONS,
    "invalid_fields": (*Recommendation.model_fields, "other"),
    "quote_issues": (
        "short_or_empty",
        "empty",
        "too_short",
        "spacing",
        "case",
        "other_claim",
        "other_job",
        "title_company",
        "cross_field",
        "not_found",
    ),
    "reason_checks": (
        "missing",
        "not_text",
        "blank",
        "too_long",
        "over_400",
        "within_400",
        "over_500",
        "within_500",
    ),
    "claim_issues": ("out_of_range", "minus_one_tier", "minus_one_evidence"),
    "job_issues": ("missing", "duplicate", "invalid"),
}
STATUSES = (
    "pending",
    "budget_blocked",
    "succeeded",
    "error",
    "timeout",
    "http_error",
    "validation_error",
)
CAPS = (
    "discovery_requests",
    "discovery_cost",
    "discovery_disabled",
    "max_daily_requests",
    "max_daily_tokens",
    "daily_usd_cap",
    "monthly_usd_cap",
)


def counts(data, keys):
    if not isinstance(data, dict):
        return {}
    return {k: data[k] for k in keys if type(data.get(k)) is int and data[k] >= 0}


def attempt_summary(row, routes):
    d = row.diagnostics if isinstance(row.diagnostics, dict) else {}
    code = row.error_code
    # Custom deployment names can identify a user or organization.
    model = row.model_id if row.model_id in BUILTIN_MODEL_PRICING_USD_PER_1M else "other"
    result = {
        "at": utc(row.created_at),
        "match": "run_id" if d.get("discovery_run_id") else "time_window_only",
        "task": row.task_type,
        "model": model,
        "provider_status": row.status if row.status in STATUSES else "other",
        "input_tokens": row.input_tokens,
        "output_tokens": row.output_tokens,
        "latency_ms": row.latency_ms,
        **counts(d, ("output_limit", "reasoning_tokens", "visible_tokens", "first_text_ms")),
    }
    if row.provider_id:
        result["route"] = routes.get(row.provider_id, "other")
    if type(d.get("reservation_only")) is bool:
        result["reservation_only"] = d["reservation_only"]
    if d.get("thinking") in (
        "default",
        "disabled",
        "enabled",
        "minimal",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ):
        result["thinking"] = d["thinking"]
    if code:
        result["error"] = code if code in {f"budget_{cap}" for cap in CAPS} else failure_code(code)
    if row.prompt_version in ("v1", "v2", "v3", "v4"):
        result["prompt_version"] = row.prompt_version
    if d.get("finish_reason") in (
        "stop",
        "length",
        "max_tokens",
        "content_filter",
        "tool_calls",
        "completed",
    ):
        result["finish_reason"] = d["finish_reason"]
    result.update(opportunity_metadata(d))
    if result.get("format_revision", 0) > FORMAT_REVISION:
        del result["format_revision"]
    # Provider success can precede a stop/profile change, before any review was validated.
    observed = counts(d, ("valid_reviews", "returned_items"))
    if row.status == "succeeded" and "depth" in result and "valid_reviews" in observed:
        result["validation"] = {
            "depth": d["depth"],
            **counts(d, ("jobs",)),
            **observed,
            **{
                key: counts(d.get(key), fields)
                for key, fields in DETAILS.items()
                if key in d or key in ("rejections", "invalid_fields", "quote_issues")
            },
        }
    return result


def add_attempt(groups, attempt, cost):
    jobs = attempt.get("jobs")
    batch = None if not jobs else "solo" if jobs == 1 else "multi"
    dimensions = {k: attempt.get(k) for k in ("task", "prompt_version", "format_revision", "depth")}
    dimensions["batch"] = batch
    # Ordinary comparison controls must never include batches ineligible for sharing.
    if arm := attempt.get("compression_arm"):
        dimensions.update(compression_arm=arm, batch_size=jobs)
    key = tuple(dimensions.values())
    if key not in groups:
        group = dimensions
        if group["task"] == "discovery_opportunity":
            group["descriptions"] = {"v1": "ordinary", "v2": "shared"}.get(group["prompt_version"])
        group.update(
            attempts=0,
            requests=0,
            budget_blocked=0,
            pending=0,
            succeeded=0,
            format_failures=0,
            provider_failures=0,
            validated_batches=0,
            bad_batches=0,
            zero_batches=0,
            input_tokens=0,
            output_tokens=0,
            latency_ms=0,
            unsuccessful_input_tokens=0,
            unsuccessful_output_tokens=0,
            unsuccessful_latency_ms=0,
            cost_usd=Decimal(0),
        )
        if jobs:
            group["attempted_jobs"] = 0
        groups[key] = group
    group = groups[key]
    group["attempts"] += 1
    status = attempt["provider_status"]
    if "error" in attempt:
        group.setdefault("errors", Counter())[attempt["error"]] += 1
    if status in ("budget_blocked", "pending"):
        # Pending usage is an estimate, not actual spend.
        group[status] += 1
        return
    group["requests"] += 1
    if jobs:
        group["attempted_jobs"] += jobs
    if status == "succeeded":
        group["succeeded"] += 1
    elif status == "validation_error":
        group["format_failures"] += 1
    else:
        group["provider_failures"] += 1
    validation = attempt.get("validation", {})
    valid = validation.get("valid_reviews")
    if valid is not None:
        group["validated_batches"] += 1
        group["valid_reviews"] = group.get("valid_reviews", 0) + valid
        group["zero_batches"] += valid == 0
        if jobs:
            group["validated_jobs"] = group.get("validated_jobs", 0) + jobs
            group["bad_batches"] += valid < jobs
        if "returned_items" in validation:
            returned = validation["returned_items"]
            group["returned_items"] = group.get("returned_items", 0) + returned
            if jobs:
                group["count_checks"] = group.get("count_checks", 0) + 1
                group["count_mismatches"] = group.get("count_mismatches", 0) + (returned != jobs)
        for field in DETAILS:
            if validation.get(field):
                group.setdefault(field, Counter()).update(validation[field])
    group["cost_usd"] += cost
    for field in ("input_tokens", "output_tokens", "latency_ms"):
        group[field] += attempt[field] or 0
        if status != "succeeded" or valid == 0:
            group["unsuccessful_" + field] += attempt[field] or 0


def aggregate_summary(group):
    group["cost_usd"] = str(group["cost_usd"])
    if group["validated_batches"] and group["validated_batches"] == group["succeeded"]:
        valid = group["valid_reviews"]
        group["valid_reviews_per_request"] = round(valid / group["requests"], 3)
        if valid:
            group["tokens_per_valid_review"] = round(
                (group["input_tokens"] + group["output_tokens"]) / valid, 2
            )
    return group


def queue_summary(data):
    summary = counts(data, ("ready", "cooling", "exhausted"))
    if isinstance(data, dict) and isinstance(data.get("next_retry_at"), str):
        try:
            retry = datetime.fromisoformat(data["next_retry_at"])
        except ValueError:
            return summary
        if retry.utcoffset() == timedelta(0):
            summary["next_retry_at"] = retry.isoformat()
    return summary


async def export(db, run):
    report = run.report or {}
    ranking = report.get("ranking") or {}
    summary = counts(
        ranking,
        (
            "count",
            "filtered",
            "reviewed",
            "computed",
            "cached",
            "full",
            "pending",
            "failed",
            "failed_initial",
            "failed_upgrade",
            "waiting",
            "exhausted",
            "invalid_streak",
            "deferred_unreviewed",
            "clarification",
            "clarification_reviewed",
            "rules_ms",
            "elapsed_ms",
            "raw_chars",
            "sent_chars",
            "shared_batches",
        ),
    )
    for key, choices in {
        "mode": ("opportunity", "fast", "off", "preview"),
        "fallback": (
            "fast_unavailable",
            "repeated_timeouts",
            "rate_limited",
            "budget",
            "stopped",
            "skipped_jobs",
            "timed_out_jobs",
            "profile_changed",
            "no_evidence",
            "ranking_failed",
        ),
        "cap": CAPS,
    }.items():
        if ranking.get(key) in choices:
            summary[key] = ranking[key]
    if isinstance(code := ranking.get("fast_error"), str) and code:
        summary["fast_error"] = (
            code if code in ("no_valid_reviews", "configuration") else failure_code(code)
        )
    if ranking.get("compare_shared_passages") is True:
        summary["compare_shared_passages"] = True
    if "review_rejections" in ranking:
        summary["review_rejections"] = counts(ranking["review_rejections"], REJECTIONS)

    queues = ranking.get("queue_states")
    if isinstance(queues, dict):
        summary["queue_states"] = {
            name: queue_summary(queues[name]) for name in ("initial", "upgrade") if name in queues
        }

    # Before run IDs were recorded, timing is context only, not proof of attribution.
    link = LlmRun.diagnostics["discovery_run_id"].as_string()
    window = LlmRun.created_at.between(run.queued_at, run.finished_at or datetime.now(UTC))
    rows = await db.stream_scalars(
        select(LlmRun)
        .where(
            LlmRun.user_id == run.user_id,
            LlmRun.task_type.in_(TASKS),
            (link == str(run.id)) | (link.is_(None) & window),
        )
        .order_by(LlmRun.created_at.desc(), LlmRun.id.desc())
        .execution_options(yield_per=128)
    )
    routes = {
        provider_id(run.user_id, "fast", plan, device, go): name
        for name, plan, device, go in (
            ("api", False, False, False),
            ("chatgpt", True, False, False),
            ("codex_device", True, True, False),
            ("opencode_go", False, False, True),
        )
    }
    attempts = []
    groups = {}
    truncated = False
    async for row in rows:
        attempt = attempt_summary(row, routes)
        if attempt["match"] == "run_id":
            add_attempt(groups, attempt, row.cost_usd)
        if len(attempts) < LIMIT:
            attempts.append(attempt)
        else:
            truncated = True
    return {
        "format": "shortlist-ranking-v1",
        "status": run.status
        if run.status in ("queued", "running", "partial", "completed", "failed")
        else "other",
        "queued_at": utc(run.queued_at),
        "finished_at": utc(run.finished_at) if run.finished_at else None,
        "worker_attempts": run.attempts,
        "unranked_only": bool(report.get("unranked_only")),
        "ranking": summary,
        "aggregates": [aggregate_summary(group) for group in groups.values()],
        "attempts_truncated": truncated,
        "attempts": attempts[::-1],
    }
