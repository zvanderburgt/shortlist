"""On-demand, owner-local discovery measurements. Never contact a source."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import get_args

from fastapi import APIRouter, Depends
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.db.models import DiscoveryRun, Job, Listing, User
from app.db.session import get_db
from app.jobs.discovery import source_origins
from app.jobs.schemas import Milestone
from app.jobs.sources import Preferences, source_for_url

router = APIRouter(prefix="/api/sources", tags=["sources"])
DAYS = 30


@dataclass
class Counts:
    groups: int = 0
    unassessed: int = 0
    eligible: int = 0
    outside: int = 0
    copies: int = 0
    modes: Counter = field(default_factory=Counter)
    locations: Counter = field(default_factory=Counter)
    outcomes: Counter = field(default_factory=Counter)


async def listing_groups(db, owner, since):
    # Apply the window to the whole group: a new copy of an old job isn't a new job.
    recent = (
        select(Listing.group_id)
        .where(Listing.user_id == owner)
        .group_by(Listing.group_id)
        .having(func.min(Listing.first_seen_at) >= since)
    )
    query = (
        select(
            Listing.group_id,
            Listing.board_url,
            Listing.coverage_eligible().label("eligible"),
            Listing.posting["work_mode"].as_string().label("mode"),
            Listing.posting["location"].as_string().label("location"),
            Job.outcomes,
        )
        .outerjoin(
            Job, and_(Job.user_id == owner, Job.canonical_url_hash == Listing.canonical_url_hash)
        )
        .where(Listing.user_id == owner, Listing.group_id.in_(recent))
        .order_by(Listing.group_id, Listing.misses, Listing.first_seen_at, Listing.id)
    )
    group = []
    async for row in await db.stream(query.execution_options(yield_per=512)):
        if group and group[0].group_id != row.group_id:
            yield group
            group = []
        group.append(row)
    if group:
        yield group


async def snapshot(db, owner, since):
    # Listings retain board URLs, not which settings were active on first discovery.
    origins = source_origins(Preferences())
    counts = defaultdict(Counts)
    counts["all"] = Counts()
    async for group in listing_groups(db, owner, since):
        for row in group:
            if row.board_url not in origins:
                source = source_for_url(row.board_url)
                origins[row.board_url] = (
                    "search" if source == "Google Jobs" else "followed" if source else "other"
                )
        copies = Counter(origins[r.board_url] for r in group)
        copies["all"] = len(group)
        representative = next((r for r in group if r.eligible), None)
        milestones = {
            key for r in group for key in (r.outcomes or {}) if key in get_args(Milestone)
        }
        for origin, n in copies.items():
            item = counts[origin]
            item.groups += 1
            if representative is None:
                item.unassessed += all(r.eligible is None for r in group)
                continue
            item.eligible += 1
            item.outside += "catalog" not in copies
            item.copies += n
            item.modes[representative.mode or "unknown"] += 1
            item.locations[representative.location or "Unknown"] += 1
            item.outcomes.update(milestones)
    return {
        key: vars(item) | {"locations": item.locations.most_common(3)}
        for key, item in counts.items()
    }


async def history(db, owner, since):
    query = select(
        DiscoveryRun.status,
        DiscoveryRun.report["results"].label("results"),
        DiscoveryRun.report["coverage"].label("coverage"),
        DiscoveryRun.report["boards"].as_integer().label("boards"),
    ).where(
        DiscoveryRun.user_id == owner,
        DiscoveryRun.trigger.in_(("manual", "scheduled")),
        DiscoveryRun.finished_at >= since,
    )
    complete = empty = searches = 0
    async for run in await db.stream(query.execution_options(yield_per=16)):
        results = run.results or []
        successful = [
            r
            for r in results
            if not r.get("excluded") and not r.get("error") and r.get("seen") is not None
        ]
        searches += sum(r.get("source") == "Google Jobs" for r in successful)
        coverage = run.coverage or {}
        if (
            run.status == "completed"
            and successful
            and len(successful) == run.boards
            and all(r.get("skipped") == 0 for r in successful)
            and all(
                r.get("incomplete") == 0 for r in successful if r.get("source") == "Google Jobs"
            )
            and coverage.get("unassessed") == 0
            and coverage.get("eligible") is not None
        ):
            complete += 1
            empty += coverage["eligible"] == 0
    return dict(complete=complete, empty=empty if complete else None, searches=searches or None)


@router.get("/coverage")
async def coverage(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    since = datetime.now(UTC) - timedelta(days=DAYS)
    pasted = await db.scalar(
        select(func.count(Job.id)).where(
            Job.user_id == user.id, Job.first_seen_at >= since, Job.source_url.is_(None)
        )
    )
    return dict(
        days=DAYS,
        pasted=pasted,
        sources=await snapshot(db, user.id, since),
        runs=await history(db, user.id, since),
    )
