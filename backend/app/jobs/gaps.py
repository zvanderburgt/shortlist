"""Historical first-observation windows and live verified-evidence filtering."""

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.db.models import CandidateProfile, LearningGoal, ListingGap, User
from app.jobs.criteria import Name, StrictModel, name_key
from app.jobs.decisions import known_skills, matches
from app.resume.experience import evidence as experience_evidence


class GoalUpdate(StrictModel):
    skill: Name
    enabled: bool


async def goals(db, owner):
    return [
        {"key": goal.skill_key, "skill": goal.name}
        for goal in await db.scalars(
            select(LearningGoal)
            .where(LearningGoal.user_id == owner)
            .order_by(LearningGoal.skill_key)
        )
    ]


async def set_goal(db, owner, body: GoalUpdate):
    key = name_key(body.skill)
    await db.scalar(select(User.id).where(User.id == owner).with_for_update())
    existing = await db.get(LearningGoal, (owner, key))
    if body.enabled and not existing:
        # Only accept names from the owner's observed gaps. Once saved, the goal
        # can still be removed after discovery history has been cleared.
        name = await db.scalar(
            select(ListingGap.name)
            .where(ListingGap.user_id == owner, ListingGap.skill_key == key)
            .order_by(ListingGap.last_observed_at.desc(), ListingGap.group_id)
            .limit(1)
        )
        if not name:
            raise HTTPException(404, "Skill gap no longer available. Refresh gap history.")
        db.add(LearningGoal(user_id=owner, skill_key=key, name=name))
    elif not body.enabled and existing:
        await db.delete(existing)
    await db.commit()
    return await goals(db, owner)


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
    claims = await experience_evidence(db, owner)
    return known_skills([c.claim_text for c in claims], aliases or {})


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
        item = totals.setdefault(
            row.skill_key, dict(key=row.skill_key, skill=row.name, count=row.total, examples=[])
        )
        item["examples"].append(
            dict(
                **row.example,
                first_observed_at=row.first_observed_at,
                last_observed_at=row.last_observed_at,
            )
        )
    return list(totals.values())[:limit]
