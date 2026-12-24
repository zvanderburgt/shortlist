"""Offline integration checks for reviewed citations, selection, and immutable exports."""

import json
import uuid

import pytest
from sqlalchemy import select

from app.db.models import Job, ProfileClaim, ResumeVariant, SourceDocument
from app.resume.constraints import banned_facts
from tests.test_drafting import bullet, outline, verdict, warm
from tests.test_variants import completion
from tests.test_variants import setup as setup


async def cite(client, text, filename="support.md", **kwargs):
    source = dict(scope_id="real", text=text, filename=filename)
    report = await client.post("/api/support/review", json=source)
    assert report.status_code == 200, report.text
    answer = await client.post(
        "/api/support/accept",
        json=dict(
            **source,
            digest=report.json()["digest"],
            selected=[0],
            confirmed=True,
            use="resume",
            **kwargs,
        ),
    )
    assert answer.status_code == 200, answer.text
    return answer.json()[-1]


@pytest.mark.parametrize("stage", ["review", "save"])
async def test_replacing_citation_during_build_prevents_export(setup, stage):
    client, _, job, route, _ = setup
    claim = await cite(client, "Tested invoice payments")
    cid = claim["id"]
    await cite(client, claim["claim_text"], "another.md")
    digest = next(iter(claim["experience"]["sources"]))

    async def answer(request):
        if len(route.calls) == 0:
            draft = completion(lines=[bullet("Tested invoice payments.", cid)])
            if stage == "save":
                return draft
        else:
            assert "Tested invoice payments." in request.content.decode()
            draft = verdict("supported")
        # A second citation remains. Wording and permission alone cannot detect withdrawal.
        assert (await client.delete(f"/api/support/{cid}/{digest}")).is_success
        return draft

    await warm(client, route)
    route.mock(side_effect=answer)
    result = await client.post(job + "/tailor")
    assert result.status_code == 409, result.text
    assert route.call_count == (1 if stage == "review" else 2)
    assert (await client.get(job + "/variants")).json() == []


async def test_saved_evidence_status_and_legacy_replay(setup, test_env):
    client, _, job, route, _ = setup
    claim = await cite(client, "Tested invoice payments")
    cid = claim["id"]
    route.mock(side_effect=[outline(cid), completion(lines=[bullet(claim["claim_text"], cid)])])
    original = (await client.post(job + "/tailor")).raise_for_status().json()
    path = "/api/variants/" + original["id"]
    assert (await client.get(path)).json()["evidence_status"] == "current"
    assert "support.md" not in str(original)
    assert all("support.md" not in call.request.content.decode() for call in route.calls)
    await client.put("/api/claims/different/permissions", json={"use": "private", "excluded": []})
    assert (await client.get(path)).json()["evidence_status"] == "current"
    async with test_env[0]() as db:
        variant = await db.get(ResumeVariant, uuid.UUID(original["id"]))
        old = variant.validation_report_json
        variant.validation_report_json = {
            **old,
            "choices": [
                {k: v for k, v in row.items() if k != "evidence_revision"} for row in old["choices"]
            ],
        }
        variant.tailoring_plan_json = {**variant.tailoring_plan_json, "prompt_version": "v7"}
        await db.commit()
    assert (await client.get(path)).json()["evidence_status"] == "unknown"
    revision = await client.post(path + "/render", json={"selected_claim_ids": [cid]})
    assert revision.status_code == 201, revision.text
    path = "/api/variants/" + revision.json()["id"]
    assert (await client.get(path)).json()["evidence_status"] == "current"
    digest = next(iter(claim["experience"]["sources"]))
    assert (await client.delete(f"/api/support/{cid}/{digest}")).is_success
    stale = (await client.get(path)).json()
    assert stale["evidence_status"] == "stale"
    assert stale["rendered_markdown"] == revision.json()["rendered_markdown"]
    assert (
        await client.post(path + "/render", json={"selected_claim_ids": [cid]})
    ).status_code == 409
    assert (await client.post("/api/claims/" + cid + "/verify", json={})).status_code == 409
    assert (
        await client.post("/api/claims/verify-bulk", json={"claim_ids": [cid], "verified": True})
    ).status_code == 409
    assert route.call_count == 2


async def test_edited_support_claim_requires_fresh_attestation(setup):
    client, *_ = setup
    claim = await cite(client, "Tested invoice payments", independent=True)
    cid = claim["id"]
    path = f"/api/claims/{cid}"
    response = await client.patch(
        path, json={"claim_text": "Tested and validated invoice payments"}
    )
    assert "independent" not in response.json()["experience"]
    digest = next(iter(claim["experience"]["sources"]))
    removed = await client.delete(f"/api/support/{cid}/{digest}")
    assert not removed.json()["verified_by_user"]
    assert (await client.patch(path, json={"verified_by_user": True})).status_code == 409


async def test_responsibilities_are_local_and_recomputed_on_revision(setup, test_env):
    client, _, job, route, _ = setup
    async with test_env[0]() as db:
        posting = (await db.scalars(select(Job))).one()
        posting.description_plain = "Responsibilities: Build Python services."
        posting.extracted_json = {"required_skills": ["Python"]}
        text = "Built Python services for invoice processing"
        (await db.get(ProfileClaim, "real")).claim_text = text
        await db.commit()
    route.mock(side_effect=[outline("real"), completion(lines=[bullet(text)])])
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    for key in ("_criteria", "posting_revision", "evidence_revision", "demonstrations"):
        assert all(key not in call.request.content.decode() for call in route.calls)
    for key in ("_criteria", "demonstrations"):
        assert key not in json.dumps(draft["validation_report_json"]["choices"])
    work = draft["validation_report_json"]["responsibilities"]["items"][0]
    assert work["available"] == work["displayed"] == "demonstrated"
    revision = await client.post(
        "/api/variants/" + draft["id"] + "/render", json={"selected_claim_ids": ["different"]}
    )
    item = revision.json()["validation_report_json"]["responsibilities"]["items"][0]
    assert item["available"] == "demonstrated" and item["displayed"] == "missing"
    assert item["omission_reason"] == "selection"
    assert route.call_count == 2


async def test_legacy_questions_keep_restrictions(setup, test_env):
    factory, user, *_ = test_env
    async with factory() as db:
        doc = (
            await db.scalars(select(SourceDocument).where(SourceDocument.user_id == user.id))
        ).one()
        doc.constraints_json = {
            "open_questions": ["Legacy scope"],
            "banned_facts": ["Hidden scope"],
        }
        await db.commit()
        assert set(await banned_facts(db, user.id)) == {"Legacy scope", "Hidden scope"}


async def test_explicit_correction_is_tied_to_the_exact_entry(setup):
    client, _, job, route, _ = setup
    path = "/api/claims/real"
    text = "Co-designed the workflow platform"
    edit = await client.patch(path, json={"claim_text": text, "verified_by_user": True})
    assert edit.is_success
    rule = {"use": "resume", "excluded": ["Designed the workflow platform"]}
    denied = await client.put(path + "/permissions", json=rule)
    assert denied.is_success
    route.mock(side_effect=[outline("different"), completion(lines=[bullet(text)])])
    assert (await client.post(job + "/tailor")).status_code == 409
    assert all(text not in call.request.content.decode() for call in route.calls)
    approved = await client.put(
        path + "/permissions",
        json={**rule, "confirm_correction": True, "updated_at": denied.json()["updated_at"]},
    )
    assert approved.is_success, approved.text
    route.mock(side_effect=[outline("real"), completion(lines=[bullet(text[3:])])])
    result = await client.post(job + "/tailor")
    assert result.is_success, result.text
    assert text in result.json()["rendered_markdown"]
    assert not result.json()["validation_report_json"]["suggestions"]
    changed = await client.patch(path, json={"claim_text": text[3:], "verified_by_user": True})
    assert not changed.json()["experience"].get("correction_approval")
    route.mock(side_effect=[outline("different"), completion(lines=[bullet(text[3:])])])
    assert (await client.post(job + "/tailor")).status_code == 409
    assert route.call_count == 6
    assert len((await client.get(job + "/variants")).json()) == 1


async def test_inherited_wording_restriction_during_review_stops_save(setup):
    client, _, job, route, _ = setup
    anchor = "/api/claims/contact"
    response = await client.put(
        anchor + "/answers",
        json=dict(topic="methods", state="answered", use="resume", facts=["Developed Python APIs"]),
    )
    key = response.json()[1]["id"]
    draft = bullet("Built Python APIs", key)

    async def review(request):
        if not route.calls:
            return completion(lines=[draft])
        assert draft["text"] in request.content.decode()
        changed = await client.put(
            anchor + "/permissions", json=dict(use="resume", excluded=[draft["text"]])
        )
        assert changed.is_success
        return verdict("supported")

    await warm(client, route)
    route.mock(side_effect=review)
    response = await client.post(job + "/tailor")
    assert response.status_code == 409 and route.call_count == 2
    assert (await client.get(job + "/variants")).json() == []
