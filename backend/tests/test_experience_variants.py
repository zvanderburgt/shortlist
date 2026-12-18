import json

from sqlalchemy import select

from app.db.models import JobScore, ProfileClaim, SourceDocument
from app.resume.export import render
from app.resume.schemas import ContactHeaderSchema
from app.resume.tailoring import TailoringPlan, select_evidence
from app.resume.validator import review
from tests.test_variants import completion, suggestion
from tests.test_variants import setup as variant_setup

setup = variant_setup


def record(prefix, employer, dates):
    context = f"{employer} · Portal"
    role, project = prefix + "role", prefix + "project"
    return {
        key: dict(
            id=key,
            category=category,
            employer_or_context=ctx,
            date_range=period,
            kind=kind,
            parent_id=parent,
            claim_text=text,
        )
        for key, category, ctx, period, kind, parent, text in [
            (role, "role", employer, dates, "heading", None, "Engineer · Toronto"),
            (project, "project", context, dates, "heading", role, "Portal · core developer"),
            (prefix, "project", context, dates, "bullet", project, "Co-designed APIs"),
            (prefix + "stack", "project", context, dates, "stack", project, "Stack: Python"),
        ]
    }


def test_bound_project_evidence_and_chronology():
    claims = record("a", "Old", "2020 – March 2024") | record("b", "New", "2024 – Present")
    claims.update(record("c", "Middle", "2020 – September 2024"))
    plan = TailoringPlan(
        bullet_suggestions=[
            suggestion(claims[key]["claim_text"], key, context=claims[key]["employer_or_context"])
            for key in ("a", "bstack", "b", "c")
        ]
        + [
            suggestion("Designed APIs", "a", context="Old · Portal"),
            suggestion("Co-designed APIs", "a", "b", context="Old · Portal"),
            suggestion("Co-designed APIs", "a", "astack", context="Old · Portal"),
        ]
    )
    report, _ = review(plan, claims, {"Co-designed": ["Designed"]})
    rows = report["bullets"]
    assert [r["eligible"] for r in rows] == [True] * 4 + [False] * 3
    for output in render(rows[:4], ContactHeaderSchema()):
        assert output.index("New") < output.index("Middle") < output.index("Old")
        assert output.count("Portal · core developer") == 3
        assert "2024 – Present" in output and output.count("Stack: Python") == 1
    del claims["arole"]
    assert "a" not in select_evidence(claims, {}, "")
    assert not review(plan, claims, {})[0]["bullets"][0]["eligible"]


async def test_only_matches_plus_parents_sent_and_rechecked(setup, test_env):
    client, _, job, route, _ = setup
    factory, user, *_ = test_env
    claims = record("a", "Forest", "2024 – Present")
    async with factory() as db:
        for c in claims.values():
            db.add(ProfileClaim(**c, user_id=user.id, verified_by_user=True))
            await db.flush()
        score = await db.scalar(select(JobScore))
        score.breakdown_json = {
            "required": {"matches": {"Python": ["astack", "foreign", "different"]}},
            "preferred": {"matches": {"APIs": ["a", "draft"]}},
        }
        doc = await db.scalar(select(SourceDocument))
        doc.constraints_json = {"banned_facts": ["Rust"]}
        await db.commit()
    route.mock(
        return_value=completion(
            bullet_suggestions=[suggestion("Co-designed APIs", "a", context="Forest · Portal")]
        )
    )
    response = await client.post(job + "/tailor")
    assert response.status_code == 201, response.text
    message = json.loads(route.calls[0].request.content)["messages"][1]["content"]
    outbound = json.loads(message.split("<verified_claims>")[1].split("</verified_claims>")[0])
    assert {c["id"] for c in outbound} == claims.keys()
    assert "Rust" not in message
    url = "/api/variants/" + response.json()["id"] + "/render"
    body = {"approved_bullet_ids": ["b1"]}
    assert (await client.post(url, json=body)).status_code == 201
    async with factory() as db:
        doc = await db.scalar(select(SourceDocument))
        doc.constraints_json = {"banned_facts": ["CORE developer"]}
        await db.commit()
        assert (await client.post(url, json=body)).status_code == 409
        doc.constraints_json = {}
        role = await db.get(ProfileClaim, "arole")
        role.verified_by_user = False
        await db.commit()
    assert (await client.post(url, json=body)).status_code == 409
