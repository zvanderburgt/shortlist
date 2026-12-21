"""Local, advisory patterns from explicit feedback. Never read private notes."""

from collections import Counter

from sqlalchemy import func, select

from app.db.models import Job, JobScore, ListingReview

MIN_RESULTS = 5
MIN_DISMISSALS = 3


def intake_score(owner):
    """Join one score per job, preserving the evidence available at intake."""
    return JobScore.id == (
        select(JobScore.id)
        .where(JobScore.job_id == Job.id, JobScore.user_id == owner)
        .order_by(JobScore.scored_at, JobScore.id)
        .limit(1)
        .correlate(Job)
        .scalar_subquery()
    )


async def report(db, owner):
    reasons = Counter()
    for table, state in ((Job, Job.application_state), (ListingReview, ListingReview.state)):
        reason = table.dismissal["reason"].as_string()
        rows = await db.execute(
            select(reason, func.count())
            .where(table.user_id == owner, state == "dismissed", reason.is_not(None))
            .group_by(reason)
        )
        reasons.update(dict(rows.all()))

    applications = await db.stream(
        select(Job.work_mode, Job.outcomes, JobScore.breakdown_json["qualification"].as_float())
        .outerjoin(JobScore, intake_score(owner))
        .where(Job.user_id == owner, Job.outcomes["applied"].as_string().is_not(None))
        .execution_options(yield_per=128)
    )
    totals, known, progressed = Counter(), Counter(), Counter()
    first = last = None
    sums, counts = Counter(), Counter()
    async for mode, dates, coverage in applications:
        applied = dates["applied"]
        first, last = min(first or applied, applied), max(last or applied, applied)
        totals["applied"] += 1
        if "withdrawn" in dates:
            totals["withdrawn"] += 1
            continue
        advanced = bool(dates.keys() & {"screen", "interview", "offer", "accepted"})
        if not advanced and "rejected" not in dates:
            totals["pending"] += 1
            continue
        result = "progressed" if advanced else "rejected"
        totals[result] += 1
        if coverage is not None:
            sums[result] += coverage
            counts[result] += 1
        if mode:
            known[mode] += 1
            progressed[mode] += int(advanced)

    # Compare only sufficiently populated cohorts. Unanswered applications
    # would otherwise make the newest roles look artificially unsuccessful.
    cohorts = [
        dict(mode=mode, known=n, progressed=progressed[mode])
        for mode, n in known.items()
        if n >= MIN_RESULTS
    ]
    cohorts.sort(key=lambda row: (-row["progressed"] / row["known"], row["mode"]))
    return dict(
        first=first,
        last=last,
        totals=totals,
        minimum=MIN_RESULTS,
        qualification={
            key: dict(count=n, mean=round(sums[key] / n, 1)) for key, n in counts.items()
        }
        if counts["progressed"] >= MIN_RESULTS and counts["rejected"] >= MIN_RESULTS
        else None,
        cohorts=cohorts if len(cohorts) >= 2 else [],
        recurring=[
            dict(reason=r, count=n)
            for r, n in reasons.most_common()
            if n >= MIN_DISMISSALS and r not in {"other", "timing"}
        ],
    )
