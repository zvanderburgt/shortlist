"""Historical first-observation windows and live verified-evidence filtering."""

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.db.models import CandidateProfile, ListingGap, ProfileClaim
from app.jobs.criteria import name_key
from app.jobs.decisions import known_skills, matches


async def observe(db, owner, observations, rules, now):
    definitions = {rule.name: rule.pattern for rule in rules.gaps}
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    table = ListingGap.__table__
    stmt = insert(table)
    stmt = stmt.on_conflict_do_update(
        index_elements=list(table.primary_key),
        set_={"last_observed_at": stmt.excluded.last_observed_at},
        where=table.c.last_observed_at < stmt.excluded.last_observed_at,
    )
    batch = []
    for group, names, example in observations:
        for name in names:
            batch.append(
                dict(
                    user_id=owner,
                    group_id=group,
                    skill_key=name_key(name),
                    name=name,
                    pattern=definitions[name],
                    example=example,
                    first_observed_at=now,
                    last_observed_at=now,
                )
            )
            if len(batch) == 128:
                await db.execute(stmt, batch)
                batch.clear()
    if batch:
        await db.execute(stmt, batch)


async def evidence(db, owner):
    aliases = await db.scalar(
        select(CandidateProfile.skill_aliases_json)
        .where(CandidateProfile.user_id == owner)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
    )
    claims = await db.scalars(
        select(ProfileClaim.claim_text).where(
            ProfileClaim.user_id == owner, ProfileClaim.verified_by_user.is_(True)
        )
    )
    return known_skills(list(claims), aliases or {})


async def report(db, owner, start, end, limit, still_missing=False):
    # The primary key already counts a group just once per normalized skill.
    gap = ListingGap
    conditions = [gap.user_id == owner]
    if start:
        conditions.append(gap.first_observed_at >= start)
    if end:
        conditions.append(gap.first_observed_at < end)
    if still_missing:
        skills = await evidence(db, owner)
        patterns = await db.scalars(select(gap.pattern).where(*conditions).distinct())
        known = [pattern for pattern in patterns if matches(pattern, skills)]
        if known:
            conditions.append(gap.pattern.not_in(known))

    # Count before limiting examples so large histories need only return three
    # rows per reported skill. Resolve ties consistently across runs.
    rows = (
        select(
            gap.skill_key,
            gap.name,
            gap.example,
            gap.first_observed_at,
            gap.last_observed_at,
            func.count().over(partition_by=gap.skill_key).label("total"),
            func.row_number()
            .over(partition_by=gap.skill_key, order_by=(gap.first_observed_at.desc(), gap.group_id))
            .label("position"),
        )
        .where(*conditions)
        .subquery()
    )
    query = (
        select(rows)
        .where(rows.c.position <= 3)
        .order_by(rows.c.total.desc(), rows.c.skill_key, rows.c.position)
        .limit(limit * 3)
    )
    totals = {}
    for row in await db.execute(query):
        item = totals.setdefault(row.skill_key, dict(skill=row.name, count=row.total, examples=[]))
        item["examples"].append(
            dict(
                **row.example,
                first_observed_at=row.first_observed_at,
                last_observed_at=row.last_observed_at,
            )
        )
    return list(totals.values())[:limit]
