"""Synthetic supporting-note privacy, source integrity and export regression checks."""

from uuid import UUID

import pytest

from app.api.support import classify
from app.db.models import ProfileClaim, ResumeVariant
from app.resume.experience import evidence, limits
from app.resume.library import library
from app.resume.validator import PhraseDigest, prohibited
from tests.test_drafting import bullet, outline, verdict
from tests.test_support import approve
from tests.test_variants import ORIGINAL, completion
from tests.test_variants import setup as setup


@pytest.mark.parametrize("private", ["## Private notes", "**Confidential:**", "Private notes"])
async def test_private_prohibitions_never_reopen_text_or_mappings(setup, private):
    client, _, _, provider, _ = setup
    raw = f"""{private}
Do not claim: sole ownership
Safe to claim:
- CANARY
Project: CANARY
### Do not claim
- Directed the team
#### Owner corrections
- CANARY
> Owner correction: CANARY
### Public facts
- CANARY
| Project | Safe to claim | Author of record |
| --- | --- | --- |
| CANARY | CANARY | Shared |
### Do not claim
- Managed recruiting
**Public facts:**
- CANARY
- ## Public facts
- CANARY
### Confidential
- CANARY
Skills
- CANARY
## Safe to claim
- Wrote regression tests
- Took sole ownership
"""
    response = await client.post("/api/support/preview", json={"text": raw})
    assert response.is_success and "CANARY" not in response.text
    data = response.json()
    assert data["restrictions"] == ["sole ownership", "Directed the team", "Managed recruiting"]
    assert not data["mappings"]
    assert data["batch"] == {"facts": ["Wrote regression tests"], "hints": [], "links": []}
    assert not provider.called


async def test_plain_public_sections_can_follow_plain_limits_outside_private_notes(setup):
    client, *_ = setup
    raw = """Do not claim:
- Sole ownership
Safe to claim:
- Tested invoices
## Private notes
Do not claim: led the team
Safe to claim:
- CANARY
"""
    response = await client.post("/api/support/preview", json={"text": raw})
    assert "CANARY" not in response.text
    assert response.json()["batch"]["facts"] == ["Tested invoices"]
    assert response.json()["restrictions"] == ["Sole ownership", "led the team"]


async def test_index_keeps_only_explicit_prohibitions_and_safe_timeline_metadata(setup):
    client, *_ = setup
    raw = """| Project | Author of record | Timeline |
| --- | --- | --- |
| [[Atlas]] | Shared | 202-555-0102 |
| [[News]] | Individual | 2021 – Present |
## Private notes
### Do not claim
- Took credit
#### Detail
- CANARY
### Resume bullets
- CANARY
## Do not claim
- Sole designer
### Safe to claim
- CANARY
## Safe to claim
- Documented reports
"""
    response = await client.post("/api/support/preview", json={"text": raw})
    assert "CANARY" not in response.text and "202-555" not in response.text
    assert response.json()["restrictions"] == ["Took credit", "Sole designer"]
    assert response.json()["batch"]["links"] == [
        {"reference": "[[Atlas]]", "ownership": "shared"},
        {"reference": "[[News]]", "ownership": "individual", "date_range": "2021 – Present"},
    ]


def test_hashed_restrictions_use_the_same_word_boundaries_as_plain_exclusions():
    rule = "Sole ownership of C++"
    digest = PhraseDigest.from_phrase(rule)
    for text, expected in [
        ("Took SOLE-ownership of C++.", True),
        ("Sole ownership of C", False),
        ("Console ownership of C++", False),
        ("Directed reporting", True),
        ("Sole ownership of C++ tools", True),
    ]:
        assert prohibited(text, [digest, "Directed reporting"]) == expected
        assert prohibited(text, ["Directed reporting", digest]) == expected


async def test_source_rules_survive_edits_and_only_their_own_withdrawal_releases_them(
    setup, test_env
):
    client, _, job, provider, _ = setup
    factory, user, *_ = test_env
    source = dict(scope_id="different", filename="first.md", text="Documented payroll exports")
    rule = "Managed payroll"
    first = (await approve(client, source | dict(restrictions=[rule]), use="resume")).json()[0]
    cid = first["id"]
    (version,) = first["experience"]["sources"]
    second = source | dict(filename="second.md", restrictions=["Sole designer"])
    result = await approve(client, second, corrected=[0])
    assert result.is_success and rule not in result.text and "Sole designer" not in result.text
    citations = result.json()[0]["experience"]["sources"]
    (other,) = citations.keys() - {version}
    assert citations[other]["source_kind"] == "owner_correction"
    path = "/api/claims/" + cid
    edit = {"claim_text": "Managed-payroll exports", "verified_by_user": True}
    assert (await client.patch(path, json=edit)).is_success
    assert (
        await client.put(path + "/permissions", json=dict(use="resume", excluded=[]))
    ).is_success
    async with factory() as db:
        for purpose in ("local", "matching", "resume"):
            assert cid not in {c.id for c in await evidence(db, user.id, purpose)}
        assert cid not in (await library(db, user.id))[0]
    provider.mock(side_effect=[outline("real"), completion(lines=[bullet(ORIGINAL)])])
    assert (await client.post(job + "/tailor")).is_success
    assert provider.call_count == 2
    for call in provider.calls:
        assert edit["claim_text"] not in call.request.content.decode()
        assert rule not in call.request.content.decode()
    assert (await client.delete(f"/api/support/{cid}/{version}")).is_success
    async with factory() as db:
        assert cid in (await library(db, user.id))[0]
        claim = await db.get(ProfileClaim, cid)
        assert not prohibited(rule, limits(claim))
        assert prohibited("Sole designer", limits(claim))
    assert (await client.delete(f"/api/support/versions/{other}")).is_success
    async with factory() as db:
        assert cid not in (await library(db, user.id))[0]


async def test_inherited_rules_block_review_and_legacy_replay(setup, test_env):
    client, _, job, route, _ = setup
    factory, *_ = test_env
    path = "/api/claims/different/answers"
    fact = "Utilized Python to review invoices"
    answer = dict(topic="methods", state="answered", use="resume", facts=[fact])
    cid = (await client.put(path, json=answer)).json()[1]["id"]
    rule = "Used Python to review invoices"
    writer = completion(lines=[bullet(rule, cid)])
    route.mock(side_effect=[outline(cid), writer, verdict("supported")])
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    assert draft["validation_report_json"]["reviewed_indices"] == [0]
    assert rule in draft["rendered_markdown"]
    variant = "/api/variants/" + draft["id"]
    replay = dict(selected_claim_ids=[cid], approved_suggestions=[0])
    # Legacy exports had local polish and no evidence revision. Check that the
    # same wording replays before the restriction and fails afterwards.
    copy = (await client.post(variant + "/render", json=replay)).raise_for_status().json()
    legacy = "/api/variants/" + copy["id"]
    async with factory() as db:
        record = await db.get(ResumeVariant, UUID(copy["id"]))
        record.tailoring_plan_json = {**record.tailoring_plan_json, "prompt_version": "v9"}
        old = record.validation_report_json
        record.validation_report_json = {
            **old,
            "reviewed_indices": [],
            "choices": [
                {k: v for k, v in row.items() if k != "evidence_revision"} for row in old["choices"]
            ],
        }
        await db.commit()
    assert (await client.get(legacy)).json()["evidence_status"] == "unknown"
    before = (await client.post(legacy + "/render", json=replay)).raise_for_status().json()
    assert rule in before["rendered_markdown"]
    source = dict(scope_id="different", text="Used Rust", filename="notes.md", restrictions=[rule])
    result = await approve(client, source)
    assert result.is_success and rule not in result.text
    for path in (variant, legacy):
        assert (await client.get(path)).json()["evidence_status"] == "stale"
        assert (await client.post(path + "/render", json=replay)).status_code == 409
    assert route.call_count == 3
    route.mock(side_effect=[outline(cid), writer])
    result = await client.post(job + "/tailor")
    assert result.is_success, result.text
    assert fact in result.json()["rendered_markdown"] and rule not in result.text
    assert result.json()["validation_report_json"]["generation"]["locally_filtered"] == 1
    assert route.call_count == 5
    for call in route.calls[3:]:
        assert rule not in call.request.content.decode()
        assert "notes.md" not in call.request.content.decode()


async def test_measurement_case_conflicts_within_file_and_against_saved_facts(setup):
    client, *_ = setup
    first, second = "Transferred 100 MB", "Transferred 100 Mb"
    peer = ProfileClaim(verified_by_user=True, claim_text=first)
    assert classify(second, [peer], "") == ("conflict", peer)
    similar = ProfileClaim(verified_by_user=True, claim_text="Transferred")
    assert classify(second, [similar, peer], "") == ("conflict", peer)
    assert classify("transferred 100 MB.", [peer], "") == ("corroborating", peer)
    source = dict(scope_id="different", filename="throughput.md", text=first)
    mixed = source | dict(text=first + "\n" + second)
    report = (await client.post("/api/support/review", json=mixed)).json()
    assert [c["relation"] for c in report["candidates"]] == ["conflict", "conflict"]
    assert (await approve(client, mixed)).status_code == 422
    saved = (await approve(client, source)).json()[0]
    dispute = source | dict(filename="other.md", text=second)
    report = (await client.post("/api/support/review", json=dispute)).json()
    assert report["candidates"][0]["relation"] == "conflict"
    assert (await approve(client, dispute)).status_code == 422
    (version,) = saved["experience"]["sources"]
    corrected = await approve(client, dispute | dict(supersedes=version), corrected=[0])
    assert corrected.is_success
    (citation,) = corrected.json()[0]["experience"]["sources"].values()
    assert citation["source_kind"] == "owner_correction" and citation["quote"] == second


@pytest.mark.parametrize("independent", [False, True])
async def test_legacy_conflicting_quote_cannot_keep_measurement_alive(setup, test_env, independent):
    client, *_ = setup
    factory, user, *_ = test_env
    source = dict(
        scope_id="different", filename="first.md", text="Transferred 100 MB", as_of="2023-01-01"
    )
    saved = (await approve(client, source, use="resume", independent=independent)).json()[0]
    cid = saved["id"]
    ((version, link),) = saved["experience"]["sources"].items()
    async with factory() as db:
        claim = await db.get(ProfileClaim, cid)
        bad = dict(link, quote="Transferred 100 Mb", as_of="2026-01-01")
        claim.experience = {**claim.experience, "sources": {version: link, "a" * 64: bad}}
        await db.commit()
    removed = (await client.delete(f"/api/support/versions/{version}")).json()[0]
    assert removed["verified_by_user"] == independent
    assert removed["experience"]["use"] == ("resume" if independent else "private")
    assert removed["as_of"] == ("2023-01-01" if independent else None)
    async with factory() as db:
        assert (cid in (await library(db, user.id))[0]) == independent
        claim = await db.get(ProfileClaim, cid)
        assert classify(source["text"], [claim], "a" * 64) == ("conflict", claim)
    if not independent:
        assert (await client.post(f"/api/claims/{cid}/verify", json={})).status_code == 409
        restored = (await approve(client, source, use="resume")).json()[0]
        assert restored["id"] == cid and restored["as_of"] == "2023-01-01"
