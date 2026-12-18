"""Read-only Fast queue preview. No provider calls or changes to ranking."""

import argparse
import asyncio
import json
import resource
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

import numpy as np
from sqlalchemy import select

from app.config import get_settings
from app.db.models import DiscoveryExtraction, ListingReview, User
from app.db.session import get_session_factory
from app.jobs import extraction, local_model, ranking
from app.jobs.decisions import evaluate
from app.llm.connection import account_settings


@dataclass
class Item:
    title: str
    excerpt: str
    rules: int
    watch: bool
    saved: bool


async def queue(db, owner, settings):
    user = await db.get(User, owner)
    if not user:
        raise SystemExit("Unknown user ID")
    cfg = account_settings(user, settings)
    ctx = await ranking.context(db, owner)
    prefs = ctx.preferences
    roles = {role: 0.8 for role in ctx.adjacent if role.strip()}
    roles.update({role: 1.0 for role in prefs.target_roles if role.strip()})
    if not roles:
        raise SystemExit("Set target or adjacent roles in Job Preferences first.")
    saved = set(
        await db.scalars(
            select(ListingReview.group_id).where(
                ListingReview.user_id == owner, ListingReview.state == "saved"
            )
        )
    )
    seen = set()
    pending = {}
    rejected = duplicates = 0
    today = datetime.now(UTC).date()
    rows = await db.stream(ranking.ranking_rows(owner).execution_options(yield_per=64))
    async for row in rows:
        if row.group_id in seen:
            continue
        seen.add(row.group_id)
        job = row.posting
        decision = None
        if prefs.criteria:
            decision = evaluate(
                ranking.restore_posting(job),
                prefs.criteria,
                prefs,
                ctx.skills,
                today,
                row.source_metadata,
            )
        detail = ranking.estimate(job, ctx, today, decision)
        if detail["filters"]:
            rejected += 1
            continue
        key = extraction.input_hash(job, cfg.llm_fast_model)
        if key in pending:
            duplicates += 1
            pending[key].saved |= row.group_id in saved
            continue
        pending[key] = Item(
            job["title"],
            job["description"][:600],
            detail["rules"],
            bool(decision and decision["decision"] == "watch"),
            row.group_id in saved,
        )
    keys = list(pending)
    for start in range(0, len(keys), 500):
        for key in await db.scalars(
            select(DiscoveryExtraction.input_hash).where(
                DiscoveryExtraction.user_id == owner,
                DiscoveryExtraction.input_hash.in_(keys[start : start + 500]),
            )
        ):
            del pending[key]
    counts = dict(
        active_groups=len(seen),
        rejected=rejected,
        repeated_inputs=duplicates,
        cached_inputs=len(keys) - len(pending),
        uncached_inputs=len(pending),
    )
    return (
        roles,
        list(pending.values()),
        counts,
        extraction.preferences(user.matching).daily_requests,
    )


def vectors(texts):
    matrix = np.asarray(local_model.encode(texts), dtype=np.float32)
    return matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)


def preview(roles, items, budget):
    if not items:
        return {"message": "No uncached eligible jobs."}
    started = time.monotonic()
    targets = vectors(list(roles))
    if not targets.any():
        raise SystemExit("No target roles could be encoded.")
    weights = np.array(list(roles.values()))
    titles = list(dict.fromkeys(item.title for item in items))
    scores = (vectors(titles) @ targets.T) * weights
    best = dict(zip(titles, scores.argmax(axis=1), strict=True))
    similarity = dict(zip(titles, scores.max(axis=1), strict=True))
    semantic = np.array([similarity[item.title] for item in items])
    # Experimental tie-breaker: descriptions can rescue weak titles, never lower them.
    ambiguous = [i for i, item in enumerate(items) if semantic[i] < 0.5 and item.excerpt]
    for start in range(0, len(ambiguous), 64):
        batch = ambiguous[start : start + 64]
        evidence = vectors([items[i].excerpt for i in batch]) @ targets.T * weights
        semantic[batch] = np.maximum(semantic[batch], evidence.max(axis=1))
    rules = np.array([item.rules for item in items])
    saved = {i for i, item in enumerate(items) if item.saved}
    methods = {
        "rules": rules,
        "title": [similarity[x.title] for x in items],
        "hybrid": rules + 45 * semantic,
    }
    orders = {}
    metrics = {}
    for name, values in methods.items():
        order = sorted(range(len(items)), key=lambda i: (items[i].watch, -values[i]))
        chosen = order[:budget]
        orders[name] = order
        hits = len(saved.intersection(chosen))
        metrics[name] = dict(
            selected=len(chosen),
            saved_retained=hits,
            saved_recall=round(hits / len(saved), 4) if saved else None,
        )
    baseline = set(orders["rules"][:budget])
    hybrid = set(orders["hybrid"][:budget])
    role_names = list(roles)

    def sample(order, exclude):
        return [
            dict(
                title=items[i].title,
                saved=items[i].saved,
                rules=items[i].rules,
                title_similarity=round(float(similarity[items[i].title]), 3),
                closest_title_role=role_names[best[items[i].title]],
                relevance=round(float(semantic[i]), 3),
            )
            for i in [i for i in order if i not in exclude][:10]
        ]

    return dict(
        model=local_model.MODEL,
        unique_titles=len(titles),
        excerpts=len(ambiguous),
        budget=budget,
        deferred=len(items) - len(hybrid),
        saved_examples=len(saved),
        methods=metrics,
        changed=len(hybrid - baseline),
        promoted=sample(orders["hybrid"][:budget], baseline),
        displaced=sample(orders["rules"][:budget], hybrid),
        first_deferred=sample(orders["hybrid"][budget:], set()),
        saved_outside_budget=sample(sorted(saved), hybrid),
        screening_seconds=round(time.monotonic() - started, 3),
    )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--download", action="store_true", help="Fetch and verify pinned model files only"
    )
    action.add_argument("--user", type=UUID, help="Account UUID to preview")
    parser.add_argument(
        "--budget", type=int, help="Compare top N jobs (default: discovery daily limit)"
    )
    args = parser.parse_args()
    if args.download:
        for name in local_model.FILES:
            local_model.artifact(name, download=True)
        print(local_model.MODEL)
        return
    if args.budget is not None and args.budget < 1:
        parser.error("--budget must be positive")
    async with get_session_factory()() as db:
        roles, items, counts, daily = await queue(db, args.user, get_settings())
    report = preview(roles, items, args.budget or daily)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    report["peak_rss_mib"] = round(rss / (1024**2 if sys.platform == "darwin" else 1024), 1)
    print(json.dumps({**counts, **report}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
