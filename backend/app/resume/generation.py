"""Private diagnostics for the first download. Never store rejected text or private records."""

from collections import Counter
from time import monotonic

from sqlalchemy import select

from app.db.models import LlmRun
from app.resume.assembly import print_height
from app.resume.export import section
from app.resume.revisions import fingerprint


def usage(result, prompt):
    """The gateway aggregates successful calls and schema repairs, including retries."""
    return {
        "model": result.model_id,
        "prompt_version": prompt.version,
        "prompt_hash": prompt.prompt_hash,
        "attempts": result.attempts,
        "repair": result.repair_used,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost_usd": str(result.cost_usd),
        "latency_ms": result.latency_ms,
    }


async def totals(db, uid, attempts):
    """Only charge this build with attempts it started, never a worker it joined."""
    runs = list(
        await db.scalars(select(LlmRun).where(LlmRun.user_id == uid, LlmRun.id.in_(attempts)))
    )
    return {
        "attempts": len(runs),
        "failed": sum(run.status != "succeeded" for run in runs),
        "input_tokens": sum(run.input_tokens for run in runs),
        "output_tokens": sum(run.output_tokens for run in runs),
        "latency_ms": sum(run.latency_ms or 0 for run in runs),
        "cost_usd": str(sum(run.cost_usd for run in runs)),
    }


def inputs(job, requirements, rows, aliases, profile, contact, guidance):
    """Bind a run to the exact eligible pool, not just its selected rows."""
    return {
        "posting": fingerprint([job, requirements]),
        "pool": fingerprint(
            [sorted((k, row["evidence_revision"]) for k, row in rows.items()), guidance]
        ),
        "settings": fingerprint([aliases, profile, contact]),
    }


def mark(rows, keys, reason):
    for k in keys:
        # Never echo unknown or out-of-scope IDs returned by a model.
        if k in rows and rows[k].get("model_ranked"):
            reasons = rows[k].setdefault("wording_events", [])
            if reason not in reasons:
                reasons.append(reason)


def outcome(row, selected, display, moved):
    key = row["id"]
    if key == moved:
        return "in_summary"
    if key in selected:
        return "included" if key in display else "combined"
    if row.get("omission") == "Similar accomplishment already included":
        return "duplicate"
    if row.get("omission") in ("Page limit", "Removed by Deep for space"):
        return "page_limit"
    if row.get("context_only"):
        return "context_only"
    if section(row) in ("stack", "education"):
        return "local_detail"
    if not row["sent"]:
        return "candidate_limit"
    if not (row["ranked"] or row["promoted"]):
        return "not_ranked"
    return "not_fitted"


def finish(diagnostics, rows, selected, display, moved, header, summary, started):
    """Record evidence and wording independently. A rejected edit may still print verbatim."""
    counts = Counter()
    for row in rows.values():
        code = outcome(row, selected, display, moved)
        row["outcome"] = code
        counts[code] += 1
    diagnostics.update(
        version=2,
        context_only=sum(r["context_only"] for r in rows.values()),
        elapsed_ms=round((monotonic() - started) * 1000),
        outcomes=dict(counts),
        omitted_promotions=sum(r["promoted"] and k not in selected for k, r in rows.items()),
        paper_points={
            paper: round(print_height(list(display.values()), header, summary, paper=paper), 1)
            for paper in ("Letter", "A4")
        },
    )


def follow_up_focus(topic, gaps):
    """Translate an allowlisted review gap into one locally worded, optional question."""
    targets = {
        "validation": ("AI validation", "testing", "security"),
        "operations": ("operations",),
        "ownership": ("ownership",),
        "scale": ("performance",),
        "decision": ("data modeling", "integrations", "performance", "security"),
        "collaboration": ("collaboration",),
    }
    return next((g for g in targets.get(topic, ()) if g in gaps), None)
