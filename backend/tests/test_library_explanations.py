"""Offline evidence and owner-only diagnostics. No writer or live service required."""

from types import SimpleNamespace

import pytest

from app.db.models import ProfileClaim
from app.resume.assembly import Source
from app.resume.dossier import master
from app.resume.experience import has_support
from app.resume.grouping import master_experience, narrative_reference
from app.resume.library import explanations, library
from tests.test_career_record import extract
from tests.test_variants import completion
from tests.test_variants import setup as setup

WRAPPED = """## Experience
### Engineer — Elm
London · 2022 – 2025
Helped with a prototype
for internal use only.
#### Maps · 2023 – 2024 · shared
- Built route previews
  in staging only.
- Stack: Python,
  SQLite
## Private notes
- CANARY"""


@pytest.mark.parametrize("plain", [False, True])
def test_wrapped_items_have_a_single_parent_and_preserve_qualifiers(plain):
    text = WRAPPED.split("## Private")[0]
    if plain:
        text = text.replace("#### ", "").replace("### ", "").replace("## ", "")
    prose, items = master_experience(text)
    assert not prose
    role, paragraph, project, bullet, stack = items
    assert role.claim_text == "Engineer · London"
    assert project.parent_index == paragraph.parent_index == 0
    assert paragraph.claim_text == "Helped with a prototype for internal use only."
    assert bullet.parent_index == stack.parent_index == 2
    assert bullet.claim_text == "Built route previews in staging only."
    assert stack.claim_text == "Stack: Python, SQLite"
    assert stack.kind == "stack"


async def test_owner_dispositions_match_the_actual_master_and_cover_source_lines(setup, test_env):
    client, _, _, provider, _ = setup
    factory, user, *_ = test_env
    claims = await extract(client, WRAPPED)
    role, paragraph, project, bullet, stack = [c["id"] for c in claims]
    doc_id = claims[0]["source_doc_id"]
    detail = (await client.get("/api/intake/documents/" + doc_id)).json()
    audit = detail["intake_lines"]
    assert sorted(sum(audit.values(), [])) == list(range(1, 13))
    assert audit["private"] == [11, 12]
    assert all(i in audit["mapped"] for i in (4, 5, 7, 8, 9, 10))
    response = await client.post(
        "/api/claims/verify-bulk", json={"claim_ids": [role, paragraph, project, bullet, stack]}
    )
    response.raise_for_status()
    async with factory() as db:
        reasons = await explanations(db, user.id)
        rows, *_ = await library(db, user.id)
        markdown, ids = master(rows)
        assert reasons[role] == reasons[project] == "heading"
        assert reasons[stack] == "context"
        assert reasons[paragraph] == reasons[bullet] == "citable"
        assert {i for i, status in reasons.items() if status == "citable"} == set(ids)
        assert "Unverified" in reasons["draft"]
        assert "personal details" in reasons["contact"]
        assert "foreign" not in reasons
        assert "CANARY" not in str(reasons) + markdown
    await client.post(f"/api/claims/{bullet}/verify", json={"verified": False})
    async with factory() as db:
        assert "Orphaned stack" in (await explanations(db, user.id))[stack]
    assert not provider.called


def test_matching_quote_requires_scope_and_exact_words_even_without_measurements():
    fact = SimpleNamespace(
        claim_text="Reviewed release notes",
        experience={"support_only": True, "anchor": "project"},
    )
    for scope, quote, expected in (
        ("project", "Reviewed release notes.", True),
        ("project", "Managed payroll", False),
        ("other", fact.claim_text, False),
        ("project", "", False),
    ):
        fact.experience["sources"] = {"ref": {"quote": quote, "scope_id": scope}}
        assert has_support(fact) is expected


def test_narrative_citation_cannot_be_reassigned_or_lose_a_qualifier():
    quote = "At Elm, I built scripts in staging."
    source = "I worked at Pine. " + quote
    item = SimpleNamespace(
        kind="bullet",
        category="role",
        claim_text=quote,
        original_text=quote,
        employer_or_context="Elm",
        date_range=None,
        parent_id=None,
    )
    item.experience = {"passage": narrative_reference(source, item)}
    assert item.experience["passage"]
    check = Source(SimpleNamespace(redacted_text=source))
    assert check.supports(item, {})
    assert not Source(SimpleNamespace(redacted_text=source + " More.")).supports(item, {})
    assert not narrative_reference(source + " " + quote, item)
    item.employer_or_context = "Pine"
    assert not check.supports(item, {})
    item.employer_or_context = "Elm"
    item.claim_text = item.original_text = "At Elm, I built scripts"
    assert not narrative_reference(source, item)
    assert not check.supports(item, {})


async def test_v4_excerpt_and_explicit_owner_attestation(setup, test_env):
    client, _, _, provider, _ = setup
    factory, user, *_ = test_env
    quote = "At Elm I documented the release."
    fact = dict(category="role", employer_or_context="Elm", claim_text=quote, evidence=quote)
    provider.mock(return_value=completion(claims=[fact, dict(fact, claim_text="Wrote docs")]))
    supported, unsupported = await extract(client, "I worked in engineering. " + quote)
    for c in (supported, unsupported):
        (await client.post(f"/api/claims/{c['id']}/verify", json={})).raise_for_status()
    async with factory() as db:
        reasons = await explanations(db, user.id)
        assert reasons[supported["id"]] == "citable"
        assert "attest" in reasons[unsupported["id"]]
    path = "/api/claims/" + unsupported["id"]
    body = {"attest": True, "updated_at": unsupported["updated_at"]}
    assert (await client.post(path + "/verify", json=body)).status_code == 409
    body["updated_at"] = (await client.get(path)).json()["updated_at"]
    (await client.post(path + "/verify", json=body)).raise_for_status()
    async with factory() as db:
        assert (await explanations(db, user.id))[unsupported["id"]] == "citable"
    assert provider.call_count == 1


async def test_real_manual_heading_and_explicit_link_require_both_sources(setup, test_env):
    client, other, _, provider, _ = setup
    factory, user, *_ = test_env
    response = await client.post(
        "/api/claims/experience?structured=true",
        json={
            "kind": "job",
            "employer": "Birch",
            "title": "Engineer",
            "details": "Developed scripts",
        },
    )
    heading, detail = response.raise_for_status().json()["claims"]
    assert heading["kind"] == "heading" and heading["claim_text"] == "Engineer"
    assert detail["parent_id"] == heading["id"] and not heading["verified_by_user"]
    role, _, project, *_ = await extract(client, WRAPPED)
    fact = dict(
        parent_id=project["id"],
        category="project",
        kind="bullet",
        employer_or_context=project["employer_or_context"],
        date_range=project["date_range"],
        verified_by_user=True,
        claim_text="Documented routes",
    )
    assert (await other.post("/api/claims", json=fact)).status_code == 404
    assert (await client.post("/api/claims", json=dict(fact, date_range="2031"))).status_code == 422
    child = (await client.post("/api/claims", json=fact)).raise_for_status().json()
    assert child["experience"]["anchor"] == project["id"] and child["source_doc_id"] is None
    async with factory() as db:
        assert "Unverified parent" in (await explanations(db, user.id))[child["id"]]
    (
        await client.post(
            "/api/claims/verify-bulk", json={"claim_ids": [role["id"], project["id"]]}
        )
    ).raise_for_status()
    for sources in (["manual"], [role["source_doc_id"]], ["manual", role["source_doc_id"]]):
        version = (await client.get("/api/profile")).json()["version"]
        (
            await client.put(
                "/api/profile",
                json={"version": version, "preferences": {"resume_sources": sources}},
            )
        ).raise_for_status()
        async with factory() as db:
            status = (await explanations(db, user.id))[child["id"]]
            assert (status == "citable") == (len(sources) == 2)
            if len(sources) == 1:
                assert "Source excluded" in status
    (
        await client.put(
            "/api/claims/" + role["id"] + "/permissions",
            json={"use": "resume", "excluded": ["Documented routes"]},
        )
    ).raise_for_status()
    async with factory() as db:
        assert "Excluded phrase" in (await explanations(db, user.id))[child["id"]]
    assert not provider.called


@pytest.mark.parametrize("supersede", [False, True])
async def test_reopening_preserves_history_and_only_retires_selected_facts(
    setup, test_env, supersede
):
    client, _, _, provider, _ = setup
    factory, user, *_ = test_env
    path = "/api/claims/real/answers"
    answer = dict(topic="scale", state="answered", use="resume", facts=["Supported five vendors"])
    scope, old = (await client.put(path, json=answer)).raise_for_status().json()
    reset = dict(topic="scale", state="reset", supersede=supersede, updated_at=scope["updated_at"])
    result = (await client.put(path, json=reset)).raise_for_status().json()
    assert len(result) == 1 + supersede
    (record,) = result[0]["experience"]["answer_history"]
    assert record["ids"] == [old["id"]] and record["supersede"] is supersede
    assert (await client.put(path, json=reset)).status_code == 409
    answer["facts"] = ["Supported six vendors"]
    _, new = (await client.put(path, json=answer)).raise_for_status().json()
    async with factory() as db:
        reasons = await explanations(db, user.id)
        assert reasons[new["id"]] == "citable"
        assert ("Superseded" in reasons[old["id"]]) is supersede
        assert (await db.get(ProfileClaim, old["id"])).claim_text == old["claim_text"]
    if supersede:
        verify = await client.post("/api/claims/verify-bulk", json={"claim_ids": [old["id"]]})
        assert verify.status_code == 409
    assert not provider.called


async def test_draft_source_changes_and_conflicting_or_withdrawn_support(setup, test_env):
    from uuid import UUID

    from app.db.models import SourceDocument

    _, _, _, provider, doc_id = setup
    factory, user, *_ = test_env
    async with factory() as db:
        doc = await db.get(SourceDocument, UUID(doc_id))
        fact = await db.get(ProfileClaim, "real")
        fact.source_doc_id = doc.id
        fact.experience = {"draft_document": doc.redacted_sha256}
        await db.flush()
        assert (await explanations(db, user.id))["real"] == "citable"
        doc.confirmed_at = None
        await db.flush()
        assert "confirm" in (await explanations(db, user.id))["real"]
        doc.confirmed_at = doc.uploaded_at
        doc.redacted_sha256 = "f" * 64
        await db.flush()
        assert "changed" in (await explanations(db, user.id))["real"]
        for meta, expected in (
            ({"support_only": True, "sources": {}}, "withdrawn"),
            ({"support_only": True, "sources": {"ref": {"quote": "Unrelated"}}}, "Conflicting"),
            ({"disputed": True}, "disputed"),
            ({"use": "matching"}, "matching"),
        ):
            fact.experience = meta
            await db.flush()
            assert expected in (await explanations(db, user.id))["real"]
    assert not provider.called


async def test_manual_project_under_imported_role_requires_compatible_dates(setup, test_env):
    client, _, _, provider, _ = setup
    factory, user, *_ = test_env
    role, *_ = await extract(client, WRAPPED)
    (await client.post(f"/api/claims/{role['id']}/verify", json={})).raise_for_status()
    project = dict(
        parent_id=role["id"],
        kind="heading",
        category="project",
        claim_text="Routes",
        employer_or_context="Elm · Routes",
        verified_by_user=True,
    )
    assert (
        await client.post("/api/claims", json=dict(project, date_range="2021"))
    ).status_code == 422
    project["date_range"] = "2023"
    result = (await client.post("/api/claims", json=project)).raise_for_status().json()
    assert result["experience"]["approved_role"]
    detail = dict(project, parent_id=result["id"], kind="bullet", claim_text="Fixed map bugs")
    child = (
        (await client.post("/api/claims?for_resume=true", json=detail)).raise_for_status().json()
    )
    async with factory() as db:
        reasons = await explanations(db, user.id)
        assert reasons[result["id"]] == "heading" and reasons[child["id"]] == "citable"
    assert not provider.called


async def test_replacing_drafts_keeps_prior_restrictions_and_marks_duplicate_lines(setup):
    client, _, _, provider, _ = setup
    role, *old = await extract(client, WRAPPED)
    path = "/api/claims/" + role["id"]
    (
        await client.put(path + "/permissions", json={"use": "private", "excluded": []})
    ).raise_for_status()
    document = "/api/intake/documents/" + role["source_doc_id"]
    detail = (await client.get(document)).json()
    response = await client.post(
        "/api/intake/extract-claims",
        json={
            "source_doc_id": role["source_doc_id"],
            "redacted_sha256": detail["redacted_sha256"],
            "confirm_redaction_reviewed": True,
            "replace_unverified_from_source": True,
        },
    )
    replaced = response.raise_for_status().json()["claims"]
    assert len(replaced) == len(old)
    assert replaced[0]["parent_id"] == role["id"]
    assert (await client.get(path)).json()["experience"]["use"] == "private"
    assert (await client.get(document)).json()["intake_lines"]["duplicate"] == [2, 3]
    assert not provider.called
