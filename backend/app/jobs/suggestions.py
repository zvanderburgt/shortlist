"""Local candidates from active feeds and Google Jobs, plus optional employer boards."""

from datetime import UTC, datetime

from sqlalchemy import or_, select

from app.db.models import CandidateProfile, Listing, ListingReview
from app.jobs.boards import provider
from app.jobs.criteria import name_key
from app.jobs.discovery import selected
from app.jobs.finder import try_board
from app.jobs.sources import CATALOG, OPTIONAL_BOARDS, Board, SavedSearch, source_for_url


def search_context(rules):
    modes = rules.get("work_modes", [])
    mode = modes[0] if len(modes) == 1 else ""
    locations = rules.get("target_locations", [])
    remote_ok = rules.get("canada_remote_ok") is not False and (not modes or "remote" in modes)
    for location in locations:
        if name_key(location) in {"remote", "remote canada"}:
            if remote_ok:
                return "Remote Canada"
        elif location.strip():
            return f"{mode} {location}".strip()
    hometown = rules.get("hometown") if mode != "remote" else None
    return f"{mode} {hometown or ''}".strip()


def role_searches(profile, prefs):
    if not profile or len(prefs.searches) >= 5 or "Google Jobs" in prefs.disabled:
        return []
    seen = {name_key(s.query) for s in prefs.searches if s.country == "ca"}
    suggestions = []
    context = search_context(profile.preferences_json)
    for reason, roles in (
        ("Target role", profile.preferences_json.get("target_roles")),
        ("Adjacent role", profile.expanded_roles_json.get("adjacent")),
    ):
        if not isinstance(roles, list):
            continue
        for role in roles:
            if not isinstance(role, str) or name_key(role) in seen:
                continue
            try:
                search = SavedSearch(query=role)
            except ValueError:
                continue
            if context and name_key(context) not in name_key(role):
                try:
                    search = SavedSearch(query=f"{role} {context}")
                except ValueError:
                    pass  # Keep the role alone if the combined query exceeds JSearch limits.
            if name_key(search.query) in seen:
                continue
            seen.update((name_key(role), name_key(search.query)))
            suggestions.append({"query": search.query, "reason": reason})
            if len(suggestions) == 5:
                return suggestions
    return suggestions


async def suggest(db, owner, prefs):
    profile = await db.scalar(
        select(CandidateProfile)
        .where(CandidateProfile.user_id == owner)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
    )
    rules = profile.preferences_json if profile else {}
    # Direct boards are already represented by the catalog and Followed companies.
    sources = [s.url for s in selected(prefs, rules) if not isinstance(s, Board)]
    known = prefs.followed if prefs.followed_only else [*CATALOG, *prefs.followed]
    names = {name_key(b.name) for b in known}
    names.update(name_key(name) for name in rules.get("blocked_companies", []))
    roots = {b.url.split("?")[0].casefold() for b in known}
    by_name = {name_key(b.name): b for b in [*CATALOG, *OPTIONAL_BOARDS]}
    for key, board in by_name.items():
        if board.url.casefold() in roots or provider(board) in prefs.disabled:
            names.add(key)
    dismissed = select(ListingReview.group_id).where(
        ListingReview.user_id == owner, ListingReview.state == "dismissed"
    )
    # Project only the public fields needed here. Avoid loading job descriptions.
    rows = await db.execute(
        select(
            Listing.group_id,
            Listing.board_url,
            Listing.posting["company"].as_string().label("company"),
            Listing.posting["title"].as_string().label("title"),
            Listing.posting["url"].as_string().label("link"),
        )
        .where(
            Listing.user_id == owner,
            Listing.available(datetime.now(UTC)),
            Listing.board_url.in_(sources),
            Listing.group_id.not_in(dismissed),
            Listing.decision.is_distinct_from("reject"),
            or_(Listing.fit.is_(None), Listing.fit >= 0),
            Listing.fit_detail["opportunity"]["tier"].as_string().is_distinct_from("weak"),
        )
        .order_by(Listing.fit.desc().nulls_last(), Listing.first_seen_at.desc(), Listing.id)
        .limit(500)
    )
    employers = {}
    groups = set()
    for row in rows:
        if not row.company or len(row.company) > 120:
            continue
        key = name_key(row.company)
        if not key or key in names:
            continue
        # Never present a tracking query or feed-provided Workday filter for reuse.
        board = try_board(row.company, row.link or "", strip_query=True)
        source = provider(board) if board else source_for_url(row.link or "")
        if (board and board.url.casefold() in roots) or source in prefs.disabled:
            # Exclude the employer even if another posting has only a generic apply link.
            names.add(key)
            employers.pop(key, None)
            continue
        item = employers.setdefault(
            key,
            dict(
                name=row.company,
                title=row.title,
                source=source_for_url(row.board_url),
                count=0,
                url=None,
            ),
        )
        if row.group_id not in groups:
            groups.add(row.group_id)
            item["count"] += 1
        if board and not item["url"]:
            item["url"] = board.url
    discovered = []
    for key, item in employers.items():
        if not item["count"]:
            continue
        board = by_name.get(key)
        url = item["url"] or (board.url if board else None)
        if url:
            if url.casefold() in roots:
                continue
            roots.add(url.casefold())
        item["url"] = url
        discovered.append(item)
        if len(discovered) == 8:
            break
    return {
        "employers": discovered,
        "boards": [
            b
            for b in OPTIONAL_BOARDS
            if name_key(b.name) not in names and b.url.casefold() not in roots
        ],
        "searches": role_searches(profile, prefs),
    }
