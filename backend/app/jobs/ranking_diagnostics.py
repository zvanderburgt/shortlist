"""Allowlisted, text-free ranking export. Never serialize a report or ledger row wholesale."""

from datetime import UTC, datetime

from sqlalchemy import select

from app.db.models import LlmRun
from app.jobs.discovery import utc
from app.jobs.opportunity import Recommendation, failure_code
from app.llm.ledger import provider_id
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
    return {k: data[k] for k in keys if type(data.get(k)) is int}


def attempt_summary(row):
    d = row.diagnostics or {}
    code = row.error_code
    # Custom deployment names can identify a user or organization.
    model = row.model_id if row.model_id in BUILTIN_MODEL_PRICING_USD_PER_1M else "other"
    result = {
        "at": utc(row.created_at),
        "match": "run_id" if d.get("discovery_run_id") else "time_window_only",
        "task": row.task_type,
        "model": model,
        "provider_status": row.status,
        "input_tokens": row.input_tokens,
        "output_tokens": row.output_tokens,
        "latency_ms": row.latency_ms,
        **counts(d, ("output_limit", "reasoning_tokens", "visible_tokens", "first_text_ms")),
    }
    if row.provider_id:
        routes = {
            provider_id(row.user_id, "fast", plan, device, go): name
            for name, plan, device, go in (
                ("api", False, False, False),
                ("chatgpt", True, False, False),
                ("codex_device", True, True, False),
                ("opencode_go", False, False, True),
            )
        }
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
    if d.get("depth") in ("initial", "full"):
        result["validation"] = {
            "depth": d["depth"],
            **counts(d, ("jobs", "valid_reviews")),
            "rejections": counts(d.get("rejections", {}), REJECTIONS),
            "invalid_fields": counts(
                d.get("invalid_fields", {}), (*Recommendation.model_fields, "other")
            ),
            "quote_issues": counts(
                d.get("quote_issues", {}), ("short_or_empty", "spacing", "case", "not_found")
            ),
        }
        if "reason_checks" in d:
            result["validation"]["reason_checks"] = counts(
                d["reason_checks"],
                ("missing", "not_text", "blank", "too_long", "over_400", "within_400"),
            )
    return result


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
    if code := ranking.get("fast_error"):
        summary["fast_error"] = (
            code if code in ("no_valid_reviews", "configuration") else failure_code(code)
        )
    if "review_rejections" in ranking:
        summary["review_rejections"] = counts(ranking["review_rejections"], REJECTIONS)

    # Before run IDs were recorded, timing is context only, not proof of attribution.
    link = LlmRun.diagnostics["discovery_run_id"].as_string()
    rows = list(
        await db.scalars(
            select(LlmRun)
            .where(
                LlmRun.user_id == run.user_id,
                LlmRun.task_type.in_(TASKS),
                LlmRun.created_at.between(run.queued_at, run.finished_at or datetime.now(UTC)),
                (link == str(run.id)) | link.is_(None),
            )
            .order_by(LlmRun.created_at.desc(), LlmRun.id.desc())
            .limit(LIMIT + 1)
        )
    )
    return {
        "format": "shortlist-ranking-v1",
        "status": run.status,
        "queued_at": utc(run.queued_at),
        "finished_at": utc(run.finished_at) if run.finished_at else None,
        "worker_attempts": run.attempts,
        "unranked_only": bool(report.get("unranked_only")),
        "ranking": summary,
        "attempts_truncated": len(rows) > LIMIT,
        "attempts": [attempt_summary(row) for row in reversed(rows[:LIMIT])],
    }
