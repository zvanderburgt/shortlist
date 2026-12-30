"""Inbox, saved and dismissed views. Group first, then count and paginate."""

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import and_, false, func, or_, select

from app.db.models import CandidateProfile, Job, Listing, ListingReview, User
from app.jobs import handled, priorities
from app.jobs.ranking import clean, expand_terms, terms
from app.jobs.schemas import Dismissal
from app.jobs.sources import FEED_HOSTS, HOSTS, SEARCH_HOST, source_for_url
from app.resume.experience import evidence as experience_evidence

View = Literal["inbox", "saved", "dismissed"]
PROVIDERS = {
    **{h: name for h, name in HOSTS.items() if not h.startswith(".")},
    **FEED_HOSTS,
    SEARCH_HOST: "Google Jobs",
}


def source_clause(source: str):
    clauses = [
        Listing.board_url.startswith(f"https://{host}/")
        for host, name in PROVIDERS.items()
        if name == source
    ]
    if source == "Workday":
        clauses.append(Listing.board_url.like("https://%.myworkdayjobs.com/%"))
    elif source == "Recruitee":
        clauses.append(Listing.board_url.like("https://%.recruitee.com"))
    elif source == "Pinpoint":
        clauses.append(Listing.board_url.like("https://%.pinpointhq.com"))
    return or_(*clauses) if clauses else false()


def fit_order(config=None, sort="fit"):
    assessment = Listing.fit_detail["assessment"]
    legacy = (
        Listing.fit_detail["opportunity"]["tier"].as_string().is_not(None).desc(),
        assessment["qualification"].as_float().desc().nulls_last(),
        func.coalesce(Listing.fit, -0.5).desc(),
        Listing.fit_detail["preference_points"].as_integer().desc().nulls_last(),
        func.coalesce(assessment["preferred"]["ratio"].as_float(), 0).desc(),
        assessment["preference_fit"].as_float().desc().nulls_last(),
        Listing.fit_detail["lowered_for"].as_string().is_not(None),
    )

    if sort == "fit" and (config is None or config.preset == "legacy"):
        return legacy
    if sort == "qualification":
        key = assessment["qualification"].as_float()
    else:
        priority, desirability = priorities.measures(config)
        key = desirability if sort == "desirability" else priority
    return (key.desc().nulls_last(), *legacy)


class Decision(BaseModel):
    state: View
    dismissal: Dismissal | None = None


class BulkDecision(Decision):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=10)


async def decide(db, owner, ids: list[uuid.UUID], decision: Decision):
    state, dismissal = decision.state, decision.dismissal
    # Serialize decisions even if two tabs pick different copies of the same job.
    await db.scalar(select(User.id).where(User.id == owner).with_for_update())
    groups = (
        await db.scalars(
            select(Listing.group_id).where(Listing.user_id == owner, Listing.id.in_(ids))
        )
    ).all()
    if len(groups) != len(set(ids)) or None in groups:
        raise HTTPException(404, "Posting not found.")
    for group in set(groups):
        review = await db.get(ListingReview, (owner, group))
        if state == "inbox":
            if review:
                await db.delete(review)
        else:
            if not review:
                review = ListingReview(user_id=owner, group_id=group)
                db.add(review)
            review.state = state
            review.dismissal = (
                dismissal.model_dump() if state == "dismissed" and dismissal else None
            )
    await db.commit()
    return {"state": state}


async def current_evidence(db, owner, rows):
    """Resolve against current confirmed text so edits or revocation take effect immediately."""
    wanted = {term for row in rows for term in (row.fit_detail or {}).get("matched", [])}
    if not wanted:
        return {}
    aliases = (
        await db.scalar(
            select(CandidateProfile.skill_aliases_json)
            .where(CandidateProfile.user_id == owner)
            .order_by(CandidateProfile.version.desc())
            .limit(1)
        )
        or {}
    )
    matches = {}
    claims = await experience_evidence(db, owner)
    for claim in claims:
        direct = terms(clean(claim.claim_text))
        expanded = expand_terms(direct, aliases)
        for term in expanded & wanted:
            if term not in matches or matches[term]["alias"] and term in direct:
                matches[term] = dict(
                    id=claim.id,
                    context=claim.employer_or_context,
                    text=claim.claim_text,
                    alias=term not in direct,
                )
    return matches


async def page(
    db,
    owner,
    view,
    q,
    source,
    work_mode,
    fit,
    min_fit,
    sort,
    offset,
    decision=None,
    active_run=None,
    listing_id=None,
):
    available = Listing.available(datetime.now(UTC))
    opportunity = Listing.fit_detail["mode"].as_string() == "opportunity"
    order = (Listing.misses, Listing.first_seen_at, Listing.id)
    review = and_(ListingReview.group_id == Listing.group_id, ListingReview.user_id == owner)
    if listing_id:
        # Resolve the original copy, even when the group has since left the inbox.
        target = (
            await db.execute(
                select(Listing.group_id, ListingReview.state)
                .outerjoin(ListingReview, review)
                .where(Listing.user_id == owner, Listing.id == listing_id)
            )
        ).one_or_none()
        if not target:
            raise HTTPException(404, "This posting is no longer in your discovery history.")
        view = target.state or "inbox"
        q, fit, sort, offset = "", "all", "fit", 0
        source = work_mode = min_fit = decision = None
        order = (available.desc(), (Listing.id == listing_id).desc(), *order)
    query = (
        select(
            Listing.id,
            func.row_number()
            .over(
                partition_by=Listing.group_id,
                order_by=order,
            )
            .label("position"),
        )
        .outerjoin(ListingReview, review)
        .where(Listing.user_id == owner)
    )
    if listing_id:
        query = query.where(Listing.group_id == target.group_id)
    elif view == "inbox":
        query = query.where(
            ListingReview.state.is_(None),
            available,
            Listing.group_id.not_in(handled.excluded_groups(owner)),
        )
    else:
        query = query.where(ListingReview.state == view)
        # Prefer available copies even when an expired copy has fewer misses.
        active = select(Listing.group_id).where(Listing.user_id == owner, available)
        query = query.where(available | Listing.group_id.not_in(active))
    for term in q.casefold().split()[:10]:
        query = query.where(Listing.search_text.contains(term, autoescape=True))
    if decision:
        query = query.where(Listing.decision == decision)
    if source:
        query = query.where(source_clause(source))
    if work_mode:
        query = query.where(Listing.posting["work_mode"].as_string() == work_mode)
    waiting = (
        opportunity
        & Listing.fit.is_(None)
        & Listing.fit_detail["deferred"].as_boolean().is_not(True)
        & (func.coalesce(Listing.fit_detail["failures"].as_integer(), 0) < 3)
    )
    pending_count = 0
    if not listing_id and view == "inbox":
        pending_count = await db.scalar(
            query.with_only_columns(func.count(func.distinct(Listing.group_id))).where(
                waiting,
            )
        )
    if fit == "location":
        query = query.where(Listing.fit_detail["location_conflict"].as_boolean().is_not(True))
    if fit == "filtered":
        query = query.where(Listing.fit < 0)
    elif fit == "awaiting":
        query = query.where(waiting)
    elif fit in ("pending", "deferred", "retry", "queued"):
        query = query.where(
            Listing.fit.is_(None),
            opportunity
            | (Listing.fit_detail["mode"].as_string() == "pending")
            | Listing.fit_detail["clarification"][0].as_string().is_(None),
        )
        deferred = Listing.fit_detail["deferred"].as_boolean()
        queued = (
            Listing.fit_detail["queued_run"].as_string().is_not_distinct_from(str(active_run))
            if active_run
            else false()
        )
        if fit == "queued":
            query = query.where(queued)
        elif fit == "deferred":
            query = query.where(deferred.is_(True))
        elif fit == "retry":
            query = query.where(
                ~queued, deferred.is_not(True), Listing.fit_detail["retry"].as_boolean().is_(True)
            )
    elif min_fit is not None or fit == "eligible":
        passed = Listing.fit >= (min_fit or 0)
        if min_fit is None:
            passed = passed | (opportunity & Listing.fit.is_(None))
        if fit == "eligible":
            passed = passed & Listing.fit_detail["opportunity"][
                "tier"
            ].as_string().is_distinct_from("weak")
        query = query.where(passed)
    grouped = query.subquery()
    stmt = select(Listing).join(grouped, Listing.id == grouped.c.id).where(grouped.c.position == 1)
    total = await db.scalar(
        select(func.count()).select_from(grouped).where(grouped.c.position == 1)
    )
    config = await priorities.settings(db, owner)
    if sort in ("fit", "priority", "qualification", "desirability"):
        stmt = stmt.order_by(*fit_order(config, sort))
    elif sort == "company":
        stmt = stmt.order_by(func.lower(Listing.posting["company"].as_string()))
    measures = {}
    stmt = stmt.order_by(Listing.first_seen_at.desc(), Listing.id).offset(offset).limit(10)
    if config.preset != "legacy" or sort in {"priority", "desirability"}:
        rows = []
        for row, priority, desirability in await db.execute(
            stmt.add_columns(*priorities.measures(config))
        ):
            rows.append(row)
            if priority is not None:
                measures[row.id] = {
                    "priority": round(priority, 1),
                    "desirability": round(desirability, 1) if desirability is not None else None,
                }
    else:
        rows = list(await db.scalars(stmt))
    groups = [r.group_id for r in rows]
    feedback = {}
    if groups and view == "dismissed":
        feedback = dict(
            (
                await db.execute(
                    select(ListingReview.group_id, ListingReview.dismissal).where(
                        ListingReview.user_id == owner, ListingReview.group_id.in_(groups)
                    )
                )
            ).all()
        )
    evidence = await current_evidence(db, owner, rows)
    links = {}
    scores = {}
    packages = set()
    possible = await handled.suggested_groups(db, owner, groups)
    external = set()
    if groups and (listing_id or view != "inbox"):
        exact = handled.external_groups(owner).subquery()
        external = set(
            await db.scalars(select(exact.c.group_id).where(exact.c.group_id.in_(groups)))
        )
    if groups:
        for group, board, url, url_hash, is_available, job_id, built in await db.execute(
            select(
                Listing.group_id,
                Listing.board_url,
                Listing.posting["url"].as_string(),
                Listing.canonical_url_hash,
                available,
                Job.id,
                handled.built(owner),
            )
            .outerjoin(
                Job,
                and_(Job.user_id == owner, Job.canonical_url_hash == Listing.canonical_url_hash),
            )
            .where(Listing.user_id == owner, Listing.group_id.in_(groups))
            # Keep the displayed copy's source and URL when several searches found it.
            .order_by(Listing.id.in_([r.id for r in rows]).desc(), Listing.id)
        ):
            if job_id and (built or group not in scores):
                scores[group] = job_id
            if built:
                packages.add(group)
            if is_available:
                links.setdefault(group, {}).setdefault(
                    url_hash, dict(source=source_for_url(board) or "Unknown", url=url)
                )
    return dict(
        **({"focused_view": view} if listing_id else {}),
        priorities=config,
        priority_presets=priorities.PRESETS,
        opportunity_pending=pending_count,
        total=total,
        more=offset + len(rows) < total,
        items=[
            dict(
                id=r.id,
                posting=r.posting,
                dismissal=feedback.get(r.group_id),
                source_metadata=r.source_metadata,
                expires_at=r.expires_at,
                fit=r.fit,
                scores=measures.get(r.id),
                fit_detail=r.fit_detail,
                queued=active_run is not None
                and (r.fit_detail or {}).get("queued_run") == str(active_run),
                decision=r.decision,
                decision_detail=r.decision_detail,
                last_seen=r.last_seen_at,
                source=source_for_url(r.board_url) or "Unknown",
                links=list(links.get(r.group_id, {}).values()),
                expired=r.group_id not in links,
                job_id=scores.get(r.group_id),
                package_built=r.group_id in packages,
                external_package=r.group_id in external,
                possible_package=r.group_id in possible,
                evidence={
                    term: evidence[term]
                    for term in (r.fit_detail or {}).get("matched", [])
                    if term in evidence
                },
            )
            for r in rows
        ],
    )
