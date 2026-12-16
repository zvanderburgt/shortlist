"""Inbox, saved and dismissed views. Group first, then count and paginate."""

import uuid
from typing import Literal
from urllib.parse import urlsplit

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, func, select

from app.db.models import CandidateProfile, Job, Listing, ListingReview, ProfileClaim, User
from app.jobs.feeds import FEEDS
from app.jobs.ranking import clean, expand_terms, terms
from app.jobs.sources import HOSTS

View = Literal["inbox", "saved", "dismissed"]
PROVIDERS = {**HOSTS, **{urlsplit(f.url).hostname: f.name for f in FEEDS}}


class Decision(BaseModel):
    state: View


async def decide(db, owner, listing_id: uuid.UUID, state: View):
    # Serialize decisions even if two tabs pick different copies of the same job.
    await db.scalar(select(User.id).where(User.id == owner).with_for_update())
    group = await db.scalar(
        select(Listing.group_id).where(Listing.user_id == owner, Listing.id == listing_id)
    )
    if group is None:
        raise HTTPException(404, "Posting not found.")
    review = await db.get(ListingReview, (owner, group))
    if state == "inbox":
        if review:
            await db.delete(review)
    elif review:
        review.state = state
    else:
        db.add(ListingReview(user_id=owner, group_id=group, state=state))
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
    claims = await db.scalars(
        select(ProfileClaim)
        .where(ProfileClaim.user_id == owner, ProfileClaim.verified_by_user.is_(True))
        .order_by(ProfileClaim.id)
    )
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


async def page(db, owner, view, q, source, work_mode, fit, min_fit, sort, offset):
    ranked = (
        select(Listing.group_id)
        .join(Job, Job.canonical_url_hash == Listing.canonical_url_hash)
        .where(Job.user_id == owner, Listing.user_id == owner)
    )
    query = (
        select(
            Listing.id,
            func.row_number()
            .over(
                partition_by=Listing.group_id,
                order_by=(Listing.misses, Listing.first_seen_at, Listing.id),
            )
            .label("position"),
        )
        .outerjoin(
            ListingReview,
            and_(ListingReview.group_id == Listing.group_id, ListingReview.user_id == owner),
        )
        .where(Listing.user_id == owner)
    )
    if view == "inbox":
        query = query.where(
            ListingReview.state.is_(None), Listing.misses < 3, Listing.group_id.not_in(ranked)
        )
    else:
        query = query.where(ListingReview.state == view)
    if view != "inbox" and (source or work_mode or q.strip()):
        # Do not let a stale copy override an available posting through a filter.
        active = select(Listing.group_id).where(Listing.user_id == owner, Listing.misses < 3)
        query = query.where((Listing.misses < 3) | Listing.group_id.not_in(active))
    for term in q.casefold().split()[:10]:
        query = query.where(Listing.search_text.contains(term, autoescape=True))
    if source:
        host = next(host for host, name in PROVIDERS.items() if name == source)
        query = query.where(Listing.board_url.startswith(f"https://{host}/"))
    if work_mode:
        query = query.where(Listing.posting["work_mode"].as_string() == work_mode)
    if fit == "filtered":
        query = query.where(Listing.fit < 0)
    elif fit == "pending":
        query = query.where(Listing.fit.is_(None))
    elif min_fit is not None or fit == "eligible":
        query = query.where(Listing.fit >= (min_fit or 0))
    grouped = query.subquery()
    stmt = select(Listing).join(grouped, Listing.id == grouped.c.id).where(grouped.c.position == 1)
    total = await db.scalar(
        select(func.count()).select_from(grouped).where(grouped.c.position == 1)
    )
    if sort == "fit":
        stmt = stmt.order_by(Listing.fit.desc().nulls_last())
    elif sort == "company":
        stmt = stmt.order_by(func.lower(Listing.posting["company"].as_string()))
    rows = list(
        await db.scalars(
            stmt.order_by(Listing.first_seen_at.desc(), Listing.id).offset(offset).limit(10)
        )
    )
    groups = [r.group_id for r in rows]
    evidence = await current_evidence(db, owner, rows)
    links = {}
    scores = {}
    if groups:
        for group, board, url, misses, job_id in await db.execute(
            select(
                Listing.group_id,
                Listing.board_url,
                Listing.posting["url"].as_string(),
                Listing.misses,
                Job.id,
            )
            .outerjoin(
                Job,
                and_(Job.user_id == owner, Job.canonical_url_hash == Listing.canonical_url_hash),
            )
            .where(Listing.user_id == owner, Listing.group_id.in_(groups))
        ):
            if job_id:
                scores[group] = job_id
            if misses < 3:
                links.setdefault(group, []).append(
                    dict(source=PROVIDERS[urlsplit(board).hostname], url=url)
                )
    return dict(
        total=total,
        more=offset + len(rows) < total,
        items=[
            dict(
                id=r.id,
                posting=r.posting,
                fit=r.fit,
                fit_detail=r.fit_detail,
                last_seen=r.last_seen_at,
                source=PROVIDERS[urlsplit(r.board_url).hostname],
                links=links.get(r.group_id, []),
                expired=r.group_id not in links,
                job_id=scores.get(r.group_id),
                evidence={
                    term: evidence[term]
                    for term in (r.fit_detail or {}).get("matched", [])
                    if term in evidence
                },
            )
            for r in rows
        ],
    )
