"""Daily, user-scoped snapshots. PostgreSQL owns the delivery state."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select, update

from app.config import get_settings
from app.db.models import (
    CandidateProfile,
    DailyDigest,
    DiscoveryRun,
    Listing,
    ListingReview,
    LlmRun,
    User,
)
from app.jobs import gaps, handled, mail, priorities
from app.jobs.sources import source_for_url
from app.jobs.workspace import current_evidence, fit_order


def utc(value):
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def summary(db, owner, prefs, start, end, *, record=False):
    # A new duplicate must not cause an old group to appear in a second digest.
    fresh = (
        select(Listing.group_id)
        .where(Listing.user_id == owner)
        .group_by(Listing.group_id)
        .having(func.min(Listing.first_seen_at) >= start, func.min(Listing.first_seen_at) < end)
    )
    # A late review enters once, even after the first-seen digest window.
    # Mark only actually selected groups, not the entire ranked backlog.
    notified = select(Listing.group_id).where(
        Listing.user_id == owner, Listing.notified_at.is_not(None)
    )
    opportunity = Listing.fit_detail["mode"].as_string() == "opportunity"
    reviewed = select(ListingReview.group_id).where(ListingReview.user_id == owner)
    groups = (
        select(
            Listing.id,
            func.row_number()
            .over(
                partition_by=Listing.group_id,
                order_by=(Listing.misses, Listing.first_seen_at, Listing.id),
            )
            .label("pos"),
        )
        .where(
            Listing.user_id == owner,
            Listing.available(datetime.now(UTC)),
            Listing.group_id.in_(fresh) | opportunity,
            opportunity.is_not(True) | Listing.group_id.not_in(notified),
            Listing.group_id.not_in(reviewed),
            Listing.group_id.not_in(handled.excluded_groups(owner)),
        )
        .subquery()
    )
    # Choose a representative before applying thresholds. A newer duplicate
    # must not move an existing group to a different section.
    criteria = await db.scalar(
        select(CandidateProfile.preferences_json["criteria"])
        .where(CandidateProfile.user_id == owner)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
    )
    eligible = Listing.decision == "match"
    if not criteria:
        eligible = eligible | Listing.decision.is_(None)
    watching = Listing.decision == "watch"
    reviewed_opportunity = opportunity & Listing.fit.is_not(None)
    uncertain = Listing.fit_detail["clarification"][0].as_string().is_not(None)
    promoted = func.coalesce(reviewed_opportunity & ~uncertain, False)
    watching = (watching & ~promoted) | (reviewed_opportunity & uncertain)
    eligible = (eligible & ~uncertain) | promoted
    section = case((watching, "watch"), else_="match")
    config = await priorities.settings(db, owner)
    ranked = (
        select(
            Listing.id,
            section.label("section"),
            func.count().over(partition_by=section).label("total"),
            func.row_number()
            .over(partition_by=section, order_by=(*fit_order(config), Listing.id))
            .label("position"),
        )
        .join(groups, Listing.id == groups.c.id)
        .where(
            groups.c.pos == 1,
            opportunity.is_not(True) | reviewed_opportunity,
            Listing.fit_detail["opportunity"]["tier"].as_string().is_distinct_from("weak"),
            (eligible & (Listing.fit >= prefs.min_fit))
            | (watching & ((Listing.fit >= 0) | Listing.fit.is_(None))),
        )
        .subquery()
    )
    selected = await db.execute(
        select(Listing, ranked.c.section, ranked.c.total)
        .join(ranked, Listing.id == ranked.c.id)
        .where(ranked.c.position <= prefs.limit)
        .order_by(ranked.c.position)
    )
    counts = {"match": 0, "watch": 0}
    rows = []
    sections = {}
    for row, name, count in selected:
        sections[row.id] = name
        counts[name] = count
        rows.append(row)
    if record and rows:
        await db.execute(
            update(Listing)
            .where(Listing.user_id == owner, Listing.group_id.in_([r.group_id for r in rows]))
            .values(notified_at=end)
        )
    evidence = await current_evidence(db, owner, rows) if prefs.personalized else {}
    possible = await handled.suggested_groups(db, owner, [row.group_id for row in rows])
    top = []
    watch = []
    for row in rows:
        item = {k: row.posting[k] for k in ("title", "company", "url")}
        item.update(
            listing_id=str(row.id), source=source_for_url(row.board_url) or "Unknown", fit=row.fit
        )
        detail = row.fit_detail or {}
        if detail.get("opportunity"):
            item["tier"] = detail["opportunity"]["tier"]
        if detail.get("clarification"):
            item["held"] = True
        elif detail.get("mode") == "provisional":
            item["provisional"] = True
        if row.group_id in possible:
            item["possible_package"] = True
        if prefs.personalized:
            item["terms"] = [
                term for term in (row.fit_detail or {}).get("matched", []) if term in evidence
            ][:5]
        detail = row.decision_detail or {}
        if detail.get("region_note") in {"confirm_remote_eligibility", "confirm_location"}:
            item["region_note"] = detail["region_note"]
        if sections[row.id] == "watch":
            item["reason"] = detail.get("reason")
            watch.append(item)
        else:
            top.append(item)
    usage = (
        await db.execute(
            select(
                func.sum(LlmRun.input_tokens + LlmRun.output_tokens), func.sum(LlmRun.cost_usd)
            ).where(LlmRun.user_id == owner, LlmRun.created_at >= start, LlmRun.created_at < end)
        )
    ).one()
    runs = await db.scalars(
        select(DiscoveryRun).where(
            DiscoveryRun.user_id == owner,
            DiscoveryRun.finished_at >= start,
            DiscoveryRun.finished_at < end,
        )
    )
    fetched = 0
    warnings = set()
    for run in runs:
        report = run.report or {}
        fetched += report.get("seen", 0)
        if run.error_code:
            warnings.add(run.error_code)
        for source in report.get("results", []):
            reason = source.get("error") or ("skipped records" if source.get("skipped") else None)
            if reason:
                warnings.add(f"{source['company']} · {reason}")
        fallback = report.get("ranking", {}).get("fallback")
        if fallback:
            warnings.add("budget_cap_reached" if fallback == "budget" else fallback)
    return dict(
        start=start.isoformat(),
        end=end.isoformat(),
        min_fit=prefs.min_fit,
        matches=counts["match"],
        watch_count=counts["watch"],
        watch=watch,
        new=await db.scalar(select(func.count()).select_from(fresh.subquery())),
        fetched=fetched,
        top=top,
        gaps=[
            {"skill": item["skill"], "count": item["count"]}
            for item in await gaps.report(db, owner, start, end, 5)
        ],
        warnings=sorted(warnings),
        tokens=int(usage[0] or 0),
        usd=float(usage[1] or 0),
    )


async def prepare(db, user, now):
    prefs = mail.Preferences.model_validate(user.digest_preferences or {})
    schedule = prefs.schedule()
    if user.next_digest_at is None:
        user.next_digest_at = schedule.next_after(now)
        return
    if utc(user.next_digest_at) > now:
        return
    # Wait for an overlapping discovery/ranking run before closing this window.
    if await db.scalar(
        select(DiscoveryRun.id).where(
            DiscoveryRun.user_id == user.id, DiscoveryRun.status.in_(["queued", "running"])
        )
    ):
        return
    due = utc(user.next_digest_at)
    if due < now - timedelta(days=1):
        due = schedule.next_after(now - timedelta(days=2))
    while schedule.next_after(due) <= now:
        due = schedule.next_after(due)
    day = due.astimezone(ZoneInfo(prefs.timezone)).date().isoformat()
    user.next_digest_at = schedule.next_after(now)
    previous = await db.scalar(
        select(DailyDigest)
        .where(DailyDigest.user_id == user.id, DailyDigest.digest_date.is_not(None))
        .order_by(DailyDigest.created_at.desc())
        .limit(1)
    )
    if previous and previous.digest_date >= day:
        return
    start = utc(previous.created_at) if previous else now - timedelta(days=1)
    report = await summary(db, user.id, prefs, start, now, record=True)
    status = "in_app"
    if prefs.enabled:
        deliver = report["matches"] or (prefs.include_watch and report["watch_count"])
        status = "queued" if deliver or prefs.empty else "empty"
    db.add(
        DailyDigest(
            user_id=user.id,
            digest_date=day,
            created_at=now,
            report=report,
            status=status,
            version=prefs.version,
            next_attempt_at=now if status == "queued" else None,
        )
    )


async def dispatch_digests(ctx):
    now = datetime.now(UTC)
    async with ctx["factory"].begin() as db:
        owners = await db.scalars(
            select(User)
            .where(User.next_digest_at.is_(None) | (User.next_digest_at <= now))
            .with_for_update(skip_locked=True)
        )
        for user in owners:
            await prepare(db, user, now)
        # A process crash after SMTP submission has an ambiguous outcome. Do not resend.
        await db.execute(
            update(DailyDigest)
            .where(DailyDigest.status == "sending", DailyDigest.next_attempt_at <= now)
            .values(status="unknown", error="interrupted", next_attempt_at=None)
        )
        # Tests run inline in the API. Never send a stale test from the scheduler.
        await db.execute(
            update(DailyDigest)
            .where(
                DailyDigest.digest_date.is_(None),
                DailyDigest.status == "queued",
                DailyDigest.created_at < now - timedelta(minutes=2),
            )
            .values(status="failed", error="interrupted", next_attempt_at=None)
        )
        await db.flush()
        ready = (
            await db.execute(
                select(DailyDigest.id, DailyDigest.attempts).where(
                    DailyDigest.digest_date.is_not(None),
                    DailyDigest.status.in_(["queued", "retry"]),
                    DailyDigest.next_attempt_at <= now,
                )
            )
        ).all()
    for uid, attempt in ready:
        await ctx["redis"].enqueue_job(
            "deliver_digest", str(uid), _job_id=f"digest:{uid}:{attempt}"
        )


async def deliver_digest(ctx, uid):
    factory = ctx["factory"]
    now = datetime.now(UTC)
    key = uuid.UUID(uid)
    async with factory.begin() as db:
        row = await db.get(DailyDigest, key, with_for_update=True)
        if not row or row.status not in {"queued", "retry"} or utc(row.next_attempt_at) > now:
            return
        user = await db.get(User, row.user_id)
        prefs = mail.Preferences.model_validate(user.digest_preferences or {})
        if prefs.version != row.version or (row.digest_date and not prefs.enabled):
            row.status = "cancelled"
            row.next_attempt_at = None
            return
        try:
            server, password = mail.unseal(ctx.get("settings") or get_settings(), user)
            msg = mail.message(server, row, include_watch=prefs.include_watch)
        except Exception:
            row.status, row.error, row.next_attempt_at = "failed", "settings", None
            return
        row.status = "sending"
        row.attempts += 1
        row.next_attempt_at = now + timedelta(minutes=2)
    try:
        async with asyncio.timeout(60):
            status, error = await asyncio.to_thread(mail.send, server, password, msg)
    except Exception:
        status, error = "unknown", "interrupted"
    async with factory.begin() as db:
        row = await db.get(DailyDigest, key, with_for_update=True)
        row.next_attempt_at = None
        if status == "retry":
            if row.attempts >= 3 or not row.digest_date:
                status = "failed"
            else:
                row.next_attempt_at = datetime.now(UTC) + timedelta(minutes=5 ** (row.attempts - 1))
        row.status, row.error = status, error
