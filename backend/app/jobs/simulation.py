"""Compare local eligibility on the same bounded set of discovery groups."""

import time
from collections import Counter
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.jobs import ranking
from app.jobs.decisions import evaluate
from app.jobs.eligibility import clarification_reasons, hard_rules

LIMIT = 500
MAX_SECONDS = 3


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: set[Literal["work_mode", "salary", "seniority", "titles", "location"]] = Field(
        default_factory=set
    )


def relaxed(prefs, changes):
    patch = {}
    if "work_mode" in changes:
        patch.update(work_modes=[], canada_remote_ok=True)
    if "salary" in changes:
        patch.update(min_salary_cad=None, require_salary=False)
    if "seniority" in changes:
        patch.update(min_seniority=None, max_seniority=None)
    if "location" in changes:
        patch.update(target_locations=[], hometown=None, commute_radius=None)
    if "titles" in changes:
        patch["target_roles"] = []
    if prefs.criteria:
        rules = {}
        if "titles" in changes:
            rules["title_include"] = []
        if "location" in changes:
            rules["allow_cities"] = []
        patch["criteria"] = prefs.criteria.model_copy(update=rules)
    return prefs.model_copy(update=patch)


def classify(job, metadata, prefs, skills, today):
    if prefs.criteria:
        result = evaluate(job, prefs.criteria, prefs, skills, today, metadata)
        return result["decision"], result["reason"]
    reasons = hard_rules(job, job, prefs, today, discovery=True, metadata=metadata)
    if reasons:
        return "reject", reasons[0]
    unknown = clarification_reasons(job, job, prefs, metadata)
    return ("watch", unknown[0]) if unknown else ("match", None)


async def simulate(db, owner, scenario):
    ctx = await ranking.context(db, owner)
    prefs = ranking.filter_preferences(ctx.preferences, ctx.adjacent)
    draft = relaxed(prefs, scenario.changes)
    today = datetime.now(UTC).date()
    seen = set()
    before, after, excluded, held = Counter(), Counter(), Counter(), Counter()
    examples = []
    transitions = Counter()
    truncated = False
    deadline = time.monotonic() + MAX_SECONDS
    rows = await db.stream(ranking.ranking_rows(owner).execution_options(yield_per=32))
    try:
        async for row in rows:
            if time.monotonic() > deadline:
                truncated = True
                break
            if row.group_id in seen:
                continue
            if len(seen) >= LIMIT:
                truncated = True
                break
            seen.add(row.group_id)
            job = ranking.restore_posting(row.posting)
            metadata = row.source_metadata
            state, reason = classify(job, metadata, prefs, ctx.skills, today)
            before[state] += 1
            if state == "reject":
                excluded[reason] += 1
            elif state == "watch":
                held[reason] += 1
            new, new_reason = state, reason
            if scenario.changes:
                new, new_reason = classify(job, metadata, draft, ctx.skills, today)
            after[new] += 1
            if state == new:
                continue
            transitions[f"{state}_to_{new}"] += 1
            if len(examples) < 5:
                # Show the reason on the more restrictive side of the transition.
                if state == "match" or new == "reject":
                    reason = new_reason
                examples.append(
                    dict(
                        title=job.title,
                        company=job.company,
                        reason=reason,
                        previous=state,
                        current=new,
                    )
                )
    finally:
        await rows.close()
    return dict(
        total=len(seen),
        truncated=truncated,
        before=before,
        after=after,
        excluded=excluded,
        held=held,
        examples=examples,
        transitions=transitions,
    )
