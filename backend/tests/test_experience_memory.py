import pytest
from sqlalchemy import select

from app.db.models import LlmRun
from app.resume.experience import evidence
from app.resume.library import library
from tests.test_drafting import bullet
from tests.test_variants import ORIGINAL, completion
from tests.test_variants import setup as setup


async def test_questions_are_scoped_reversible_and_private(setup):
    client, other, job, route, _ = setup
    url = "/api/claims/real/answers"
    response = dict(topic="operations", state="denied", phrase="formal on-call")
    assert (await other.put(url, json=response)).status_code == 404
    assert (await client.put(url, json=response)).status_code == 200
    assert (await client.put(url, json=response)).status_code == 409
    draft = completion(
        lines=[bullet(ORIGINAL), bullet("Used Rust", "different")],
        follow_ups=[dict(source_id=k, topic="operations") for k in ("real", "different")],
    )
    route.mock(side_effect=[draft, draft])
    export = (await client.post(job + "/tailor")).raise_for_status().json()
    assert export["validation_report_json"]["follow_ups"] == [
        dict(source_id="different", topic="operations")
    ]
    assert "formal on-call" not in str(export)
    assert all("formal on-call" not in call.request.content.decode() for call in route.calls)
    assert (await client.put(url, json=dict(topic="operations", state="reset"))).status_code == 200
    revision = await client.post(
        f"/api/variants/{export['id']}/render", json={"selected_claim_ids": ["real"]}
    )
    assert revision.status_code == 201
    assert route.call_count == 1
    rebuilt = (await client.post(job + "/tailor")).raise_for_status().json()
    assert len(rebuilt["validation_report_json"]["follow_ups"]) == 2
    for result in (export, rebuilt):
        audit = result["validation_report_json"]["generation"]
        assert audit["master_reused"] and set(audit["passes"]) == {"writer"}
    assert route.call_count == 2


async def test_own_facts_with_scoped_permissions(setup, test_env):
    client, _, job, route, doc = setup
    factory, user, *_ = test_env
    heading = (
        await client.post(
            "/api/claims",
            json=dict(
                category="role",
                kind="heading",
                claim_text="Engineer",
                employer_or_context="Studio",
                source_doc_id=doc,
                verified_by_user=True,
            ),
        )
    ).json()
    url = "/api/claims/" + heading["id"]
    result = await client.put(
        url + "/answers",
        json=dict(
            topic="operations",
            state="answered",
            facts=["Provided production support", "Maintained databases"],
            use="resume",
            updated_at=heading["updated_at"],
        ),
    )
    assert result.status_code == 200, result.text
    parent, first, second = result.json()
    assert first["source_doc_id"] is None and first["provenance"] == "owner"
    assert first["parent_id"] == heading["id"]
    assert (await client.delete(url)).status_code == 409
    skip = dict(topic="methods", state="skipped")
    assert (
        await client.put(url + "/answers", json=dict(skip, updated_at=parent["updated_at"]))
    ).status_code == 200
    assert (await client.put(f"/api/claims/{first['id']}/answers", json=skip)).status_code == 422
    async with factory() as db:
        assert first["id"] in (await library(db, user.id))[0]
    for use, visible in [
        ("local", [True, False, False]),
        ("private", [False] * 3),
        ("matching", [True, True, False]),
        ("resume", [True] * 3),
    ]:
        saved = await client.put(url + "/permissions", json=dict(use=use, excluded=["databases"]))
        assert saved.status_code == 200
        async with factory() as db:
            for purpose, expected in zip(("local", "matching", "resume"), visible, strict=True):
                ids = {c.id for c in await evidence(db, user.id, purpose)}
                assert (first["id"] in ids) == expected and second["id"] not in ids
    assert (
        await client.put(
            url + "/permissions",
            json=dict(use="private", excluded=[], updated_at=parent["updated_at"]),
        )
    ).status_code == 409
    assert not route.called


async def test_standalone_answer_inherits_wording_restrictions(setup):
    client, _, job, route, _ = setup
    response = await client.put(
        "/api/claims/real/answers",
        json=dict(
            topic="methods", state="answered", use="resume", facts=["Developed billing APIs"]
        ),
    )
    fact = response.json()[1]["id"]
    assert (
        await client.put(
            "/api/claims/real/permissions", json=dict(use="resume", excluded=["Built billing APIs"])
        )
    ).status_code == 200
    route.mock(return_value=completion(lines=[bullet("Built billing APIs", fact)]))
    export = (await client.post(job + "/tailor")).raise_for_status().json()
    assert route.call_count == 1
    assert export["validation_report_json"]["generation"]["locally_filtered"] == 1
    assert export["validation_report_json"]["suggestions"] == []
    assert "Built billing APIs" not in str(export)
    assert "Developed billing APIs" in export["rendered_markdown"]


@pytest.mark.parametrize("stage", ["master", "writer"])
async def test_revocation_stops_repair(setup, test_env, stage):
    client, _, job, route, _ = setup

    async def revoke(request):
        saved = await client.put(
            "/api/claims/real/permissions", json=dict(use="private", excluded=[])
        )
        assert saved.status_code == 200
        return completion(stories=[]) if stage == "master" else completion(lines=[])

    endpoint = "/api/master" if stage == "master" else job + "/tailor"
    route.mock(side_effect=revoke)
    assert (await client.post(endpoint)).status_code == 409
    assert route.call_count == 1
    assert (await client.get(job + "/variants")).json() == []
    async with test_env[0]() as db:
        runs = (await db.scalars(select(LlmRun))).all()
        assert len(runs) == 1
        assert runs[0].task_type == ("build_master" if stage == "master" else "tailor_resume")
        assert all(run.status != "pending" for run in runs)
