"""Check complete owner journeys against the database and the actual HTTP layer."""

import json
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
import respx
from sqlalchemy import select

from app.api.master import refresh_due
from app.db.models import (
    EditorialBlock,
    ExperienceDocument,
    ExperienceSession,
    ProfileClaim,
    ResumeMaster,
    SourceDocument,
)
from app.resume import assembly, documents
from app.resume.authoring import Block
from app.resume.experience import evidence
from app.resume.library import library
from tests.conftest import _make_client_for_user
from tests.test_authoring import ORIGINAL, REWRITE, support

API = "/api/experience"


@pytest.fixture
async def owners(test_env, tmp_path):
    factory, user, other, cfg = test_env
    cfg.provider_key_dir = tmp_path
    async with (
        _make_client_for_user(factory, user, cfg) as client,
        _make_client_for_user(factory, other, cfg) as second,
    ):
        yield client, second


async def view(client):
    return (await client.get(API + "/workspace")).raise_for_status().json()


def approval(block, **values):
    return {"id": block["id"], "action": "approve", "use": "resume", **values}


async def decide(client, ws, *actions, status=200):
    response = await client.post(
        API + "/decisions", json=dict(revision=ws["revision"], decisions=actions)
    )
    assert response.status_code == status, response.text
    return response.json()


async def draft(test_env, *, overview=False, role_dates="2022 – 2024", project_dates=None):
    factory, person, *_ = test_env
    role = Block(
        id="a",
        category="role",
        kind="heading",
        text="Engineer",
        context="Transit",
        dates=role_dates,
        source="n0",
        quote="Engineer",
        verified=True,
    )
    project = Block(
        id="b",
        category="project",
        kind="heading",
        parent_id="a",
        text="Dispatch",
        dates=project_dates,
        source="n0",
        quote="Dispatch",
        verified=True,
    )
    fact = Block(
        id="c",
        category="project",
        kind="bullet",
        text=ORIGINAL,
        parent_id="b",
        wording=REWRITE,
        source="n0",
        quote=ORIGINAL,
        verified=True,
    )
    blocks = [fact, role, project]
    if overview:
        blocks.append(
            fact.model_copy(update=dict(id="ov", kind="summary", parent_id=None, source_ids=["c"]))
        )
    async with factory.begin() as db:
        await documents.stage(
            db,
            person.id,
            blocks,
            notes=[dict(kind="project_notes", filename="example.md", source_hash="a" * 64)],
        )


@pytest.mark.parametrize(
    "actions, pending",
    [
        ({"project": "reject"}, 3),
        ({"project": "reject", "bullet": "reject"}, 1),
        ({"role": "approve", "project": "reject"}, 2),
        ({"role": "approve", "project": "reject", "bullet": "reject"}, 0),
        ({"role": "edit", "project": "reject", "bullet": "reject", "summary": "reject"}, 0),
        ({"role": "approve", "project": "approve", "bullet": "reject"}, 0),
        ({"role": "approve", "project": "approve", "bullet": "approve"}, 1),
        ({"role": "approve", "project": "approve", "bullet": "approve", "summary": "reject"}, 0),
        ({"role": "approve", "project": "approve", "bullet": "approve", "summary": "approve"}, 0),
    ],
)
async def test_reimport_preserves_decisions(test_env, owners, actions, pending):
    client, _ = owners
    await draft(test_env, overview=True)
    ws = await view(client)
    by_kind = {b["category"] if b["kind"] == "heading" else b["kind"]: b for b in ws["blocks"]}
    decisions = [
        approval(by_kind[k], action=v, text="Engineer", context="Transit Corp", attest=True)
        if v == "edit"
        else approval(by_kind[k], action=v)
        for k, v in actions.items()
    ]
    saved = await decide(client, ws, *decisions)
    assert saved["pending"] == pending
    await draft(test_env, overview=True)
    assert await view(client) == saved


async def test_joint_publication_exports_and_withdrawal(test_env, owners):
    client, other = owners
    await draft(test_env)
    ws = await view(client)
    assert ws["pending"] == 3 and not ws["markdown"]
    assert not (await view(other))["blocks"]
    assert (await client.get(API + "/bundle")).status_code == 409
    a, b, c = ws["blocks"]
    await decide(client, ws, approval(c), status=409)
    saved = await decide(client, ws, approval(c), approval(b), approval(a))
    assert saved["pending"] == 0 and saved["approved"] == 3
    assert REWRITE in saved["markdown"]
    await decide(client, ws, approval(c), status=409)
    dl = (await client.get(API + "/bundle")).raise_for_status()
    with ZipFile(BytesIO(dl.content)) as z:
        assert len(z.namelist()) == 3
        assert all(REWRITE in z.read(name).decode() for name in z.namelist())
        assert z.read("master-resume.md").decode() == saved["markdown"]
    assert saved == (await view(client))
    factory, person, *_ = test_env
    async with factory() as db:
        rows, *_ = await library(db, person.id)
        assert len(rows) == 1
        assert next(iter(rows.values()))["originals"][0]["claim_text"] == ORIGINAL
        assert REWRITE in await documents.guidance(db, person.id, rows)
        assert len((await db.scalars(select(ExperienceDocument))).all()) == 6
    (await client.delete("/api/support/versions/" + "a" * 64)).raise_for_status()
    assert (await client.get(API + "/bundle")).status_code == 409
    assert REWRITE not in (await view(client))["markdown"]


async def test_overview_links_only_outstanding_facts_and_their_headings(test_env, owners):
    client, other = owners
    await draft(test_env, overview=True)
    ws = await view(client)
    overview, role, project, detail = ws["blocks"]
    assert overview["kind"] == "summary"
    assert [b["id"] for b in overview["blocking_facts"]] == [
        role["id"],
        project["id"],
        detail["id"],
    ]
    assert not (await view(other))["blocks"]
    ws = await decide(client, ws, approval(role), approval(project))
    assert ws["blocks"][0]["blocking_facts"] == [
        dict(id=detail["id"], reason="Review and approve for résumés.")
    ]
    ws = await decide(client, ws, approval(detail))
    assert "blocking_facts" not in ws["blocks"][0]
    assert (await decide(client, ws, approval(overview)))["pending"] == 0


async def test_granting_permission_with_a_rewrite_still_retires_the_old_overview(test_env, owners):
    client, _ = owners
    await draft(test_env, overview=True)
    ws = await view(client)
    overview, role, project, detail = ws["blocks"]
    ws = await decide(
        client, ws, approval(role), approval(project), approval(detail, use="private")
    )
    fact = next(b for b in ws["blocks"] if b["kind"] == "bullet")
    assert [b["id"] for b in ws["blocks"][0]["blocking_facts"]] == [fact["id"]]
    corrected = approval(
        fact,
        action="edit",
        text="Tested routing tools.",
        context=fact["context"],
        dates=fact["dates"],
        attest=True,
    )
    ws = await decide(client, ws, corrected)
    assert all(b["id"] != overview["id"] for b in ws["blocks"])


async def test_approve_all_keeps_private_facts_and_skips_unsupported_overview(test_env, owners):
    client, _ = owners
    await draft(test_env, overview=True)
    ws = await view(client)
    overview = next(b for b in ws["blocks"] if b["kind"] == "summary")
    actions = [approval(b, use=b["use"]) for b in ws["blocks"]]
    await decide(client, ws, *actions, status=422)
    assert await view(client) == ws
    body = dict(revision=ws["revision"], decisions=actions, approve_all=True)
    saved = (await client.post(API + "/decisions", json=body)).raise_for_status().json()
    assert set(saved.pop("skipped")) == {overview["id"]}
    assert saved["pending"] == 1 and not saved["markdown"]
    assert [b["status"] for b in saved["blocks"]].count("private") == 3
    issues = saved["blocks"][0]["blocking_facts"]
    assert [b["id"] for b in issues] == [b["id"] for b in saved["blocks"][1:]]
    assert all("permissions" in issue["reason"] for issue in issues)
    assert await view(client) == saved
    assert (await client.post(API + "/decisions", json=body)).status_code == 409
    for fact in saved["blocks"][1:]:
        saved = await decide(
            client,
            saved,
            approval(
                fact,
                action="edit",
                attest=True,
                text=fact["text"],
                context=fact["context"],
                dates=fact["dates"],
            ),
        )
        assert saved["blocks"][0]["id"] == overview["id"]
    assert "blocking_facts" not in saved["blocks"][0]
    assert (await decide(client, saved, approval(overview)))["pending"] == 0


async def test_confirm_project_started_before_role_and_keep_both_dates(test_env, owners):
    client, _ = owners
    role_dates = "September 2024 – Present"
    project_dates = "March 2024 – Present"
    await draft(test_env, role_dates=role_dates, project_dates=project_dates)
    ws = await view(client)
    role, project, detail = ws["blocks"]
    actions = [approval(role), approval(project), approval(detail)]
    error = await decide(client, ws, *actions, status=422)
    assert "before the role" in error["detail"]
    actions[1]["confirm_early_start"] = True
    bulk = dict(revision=ws["revision"], decisions=actions, approve_all=True)
    assert (await client.post(API + "/decisions", json=bulk)).status_code == 422
    saved = await decide(client, ws, *actions)
    assert saved == await view(client)
    assert saved["approved"] == 3
    assert role_dates in saved["markdown"] and project_dates in saved["markdown"]
    role, project, detail = saved["blocks"]
    assert project["early_start_confirmed"] and detail["dates"] == project_dates
    factory, user, *_ = test_env
    async with factory() as db:
        memory = {}
        rows, *_ = await library(db, user.id, memory=memory)
        row = rows[detail["id"]]
        assert not assembly.editorial_review(rows, [row], memory)
    edit = approval(
        project,
        action="edit",
        attest=True,
        text=project["text"],
        context=project["context"],
        dates="February 2024 – Present",
    )
    await decide(client, saved, edit, status=422)
    edited = await decide(client, saved, edit | {"confirm_early_start": True})
    assert edited["blocks"][1]["early_start_confirmed"]
    assert "February 2024" in edited["markdown"]
    role_edit = approval(
        role,
        action="edit",
        attest=True,
        text=role["text"],
        context=role["context"],
        dates="October 2024 – Present",
    )
    changed = await decide(client, edited, role_edit)
    project = changed["blocks"][1]
    assert not project.get("early_start_confirmed")
    await decide(client, changed, approval(project), status=422)
    confirmed = await decide(client, changed, approval(project, confirm_early_start=True))
    assert confirmed["blocks"][1]["early_start_confirmed"]


@pytest.mark.parametrize("dates", ["2021 – 2020", "2010 – 2012", "2021 – 2025", "2021 – Present"])
async def test_early_start_confirmation_cannot_override_other_date_errors(test_env, owners, dates):
    client, _ = owners
    await draft(test_env, project_dates=dates)
    ws = await view(client)
    role, project, _ = ws["blocks"]
    await decide(
        client, ws, approval(role), approval(project, confirm_early_start=True), status=422
    )
    assert await view(client) == ws


async def test_approve_all_skips_invalid_project_and_children(test_env, owners):
    client, _ = owners
    await draft(test_env)
    async with test_env[0].begin() as db:
        for record in await db.scalars(select(EditorialBlock)):
            if record.content["category"] == "project" and record.content["kind"] == "heading":
                record.content = {**record.content, "dates": "2010 – 2012"}
    ws = await view(client)
    _, project, detail = ws["blocks"]
    actions = [approval(b, use=b["use"]) for b in ws["blocks"]]
    body = dict(revision=ws["revision"], decisions=actions, approve_all=True)
    saved = (await client.post(API + "/decisions", json=body)).raise_for_status().json()
    assert set(saved.pop("skipped")) == {project["id"], detail["id"]}
    assert saved["pending"] == 2 and saved["blocks"][0]["status"] == "private"
    assert await view(client) == saved


async def test_approve_all_uses_current_permissions_and_publishes_clean_entries(owners):
    client, _ = owners
    _, ws = await local_import(client, "# Transit\n- Built routing.", "project", approve=False)
    actions = [approval(b) for b in ws["blocks"]]
    body = dict(revision=ws["revision"], decisions=actions, approve_all=True)
    actions[0]["use"] = "private"
    assert (await client.post(API + "/decisions", json=body)).status_code == 422
    actions[0]["use"] = "resume"
    saved = (await client.post(API + "/decisions", json=body)).raise_for_status().json()
    assert saved.pop("skipped") == {}
    assert saved["approved"] == 2 and saved["pending"] == 0
    assert "Built routing." in saved["markdown"]
    assert await view(client) == saved


async def test_approve_each_parent_individually_then_correct_and_dispute(test_env, owners):
    client, _ = owners
    await draft(test_env)
    ws = await view(client)
    for b in ws["blocks"]:
        ws = await decide(client, ws, approval(b))
    leaf = ws["blocks"][-1]
    updated = "Tested billing APIs."
    ws = await decide(client, ws, approval(leaf, action="edit", text=updated, attest=True))
    assert updated in ws["markdown"] and REWRITE not in ws["markdown"]
    assert ws["blocks"][-1]["original"] == ORIGINAL
    assert ws["blocks"][-1]["facts"] == [ORIGINAL]
    ws = await decide(client, ws, approval(leaf, action="dispute"))
    assert updated not in ws["markdown"]


async def test_agent_attestation_and_private_scope(owners):
    client, _ = owners
    body = dict(
        destination="detail",
        local=True,
        notes=[dict(filename="agent.md", text="Built API tests.", kind="agent_report")],
    )
    (await client.post(API + "/sessions", json=body)).raise_for_status()
    ws = await view(client)
    (a,) = ws["blocks"]
    assert a["agent_report"] and a["use"] == "private"
    await decide(client, ws, approval(a), status=422)
    updated = await decide(client, ws, approval(a, use="private", attest=True))
    assert not updated["markdown"]
    assert updated["blocks"][0]["status"] == "private"


async def test_local_primary_does_not_approve_other_passages(owners, test_env):
    client, _ = owners
    res = (
        (
            await client.post(
                "/api/intake/scrub-preview",
                json={
                    "raw_text": "Built dispatch APIs.\nMaintained internal tools.",
                    "filename": "resume.md",
                },
            )
        )
        .raise_for_status()
        .json()
    )
    url = "/api/intake/documents/" + res["source_doc_id"] + "/redaction"
    (
        await client.patch(
            url,
            json=dict(
                redacted_text=res["redacted_text"],
                contact_header={"full_name": "Alex Maple"},
                approve_contact=True,
            ),
        )
    ).raise_for_status()
    run = dict(
        destination="multiple",
        source_doc_id=res["source_doc_id"],
        redacted_sha256=res["redacted_sha256"],
        local=True,
    )
    (await client.post(API + "/sessions", json=run)).raise_for_status()
    ws = await view(client)
    a = next(b for b in ws["blocks"] if "dispatch" in b["text"])
    result = await decide(client, ws, approval(a))
    assert "dispatch" in result["markdown"] and "internal" not in result["markdown"]
    async with test_env[0]() as db:
        assert not (await db.scalar(select(SourceDocument))).confirmed_at
        assert res["source_doc_id"] in (await library(db, test_env[1].id))[1]
    assert (await client.get("/api/intake/documents")).json()[0]["has_contact"]
    (
        await client.patch(
            "/api/intake/documents/" + res["source_doc_id"] + "/redaction",
            json={"redacted_text": "Changed input."},
        )
    ).raise_for_status()
    assert "dispatch" not in (await view(client))["markdown"]


@pytest.mark.parametrize("action", ["approve", "reject", "background", "disable", "remove"])
async def test_deep_edit_with_real_transport(test_env, owners, action):
    client, _ = owners
    factory, user, _, cfg = test_env
    async with factory.begin() as db:
        db.add(
            ProfileClaim(
                user_id=user.id,
                id="source",
                category="project",
                employer_or_context="Freight",
                claim_text=ORIGINAL,
                experience={"use": "resume"},
                verified_by_user=True,
                provenance="owner",
            )
        )
    ws = await view(client)

    def handler(request):
        data = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if "targets" in data:
            t = data["targets"][0]
            out = dict(
                changes=[
                    dict(
                        id="source",
                        base=t["base"],
                        action="remove" if action == "remove" else "replace",
                        source_ids=["source"],
                        assertions=[]
                        if action == "remove"
                        else [dict(text=REWRITE, source_ids=["source"])],
                        reason="Condense wording.",
                    )
                ]
            )
        else:
            out = support(data)
        return httpx.Response(
            200,
            json=dict(
                choices=[dict(message=dict(content=json.dumps(out)))],
                usage=dict(prompt_tokens=100, completion_tokens=70),
            ),
        )

    with respx.mock() as mock:
        route = mock.post(cfg.llm_base_url + "/chat/completions").mock(side_effect=handler)
        if action in ("background", "disable"):
            opt_in = {"enabled": True, "suggestions": True}
            ctx = {"factory": factory, "settings": cfg}
            (await client.put("/api/master", json=opt_in)).raise_for_status()

            async def interrupt(request):
                (await client.put("/api/master", json={"enabled": False})).raise_for_status()
                return handler(request)

            if action == "disable":
                route.mock(side_effect=interrupt)
            await refresh_due(ctx)
            pending = await view(client)
            if action == "disable":
                assert pending == ws and route.call_count == 1
                return
        else:
            response = await client.post(
                API + "/ask",
                json=dict(revision=ws["revision"], ids=["source"], instruction="Condense this."),
            )
            assert response.status_code == 200, response.text
            pending = response.json()
        assert pending["markdown"] == ws["markdown"] and pending["pending"] == 1
        proposal = next(b for b in pending["blocks"] if b["status"] == "pending")
        if action == "remove":
            hidden = await decide(client, pending, approval(proposal))
            assert not hidden["markdown"] and hidden["blocks"][0]["removed"]
            restored = await decide(client, hidden, approval(hidden["blocks"][0]))
            assert restored["markdown"] == ws["markdown"] and route.call_count == 2
            again = await client.post(
                API + "/ask",
                json=dict(
                    revision=restored["revision"], ids=["source"], instruction="Remove this."
                ),
            )
            assert again.raise_for_status().json()["pending"] == 1
            return
        result = await decide(
            client,
            pending,
            approval(proposal, action="reject" if action == "background" else action),
        )
        if action == "background":
            (await client.put("/api/master", json=opt_in)).raise_for_status()
            await refresh_due(ctx)
            assert (await view(client))["pending"] == 0
        assert (REWRITE in result["markdown"]) == (action == "approve")
        assert route.call_count == 2


async def local_import(client, text, destination="multiple", target_id=None, *, approve=True):
    doc = (
        (
            await client.post(
                "/api/intake/scrub-preview", json=dict(raw_text=text, filename="details.md")
            )
        )
        .raise_for_status()
        .json()
    )
    body = dict(
        destination=destination,
        target_id=target_id,
        source_doc_id=doc["source_doc_id"],
        redacted_sha256=doc["redacted_sha256"],
        local=True,
    )
    preview = (await client.post(API + "/preview", json=body)).raise_for_status().json()
    body["authorization"] = preview["authorization"]
    (await client.post(API + "/sessions", json=body)).raise_for_status()
    ws = await view(client)
    if not approve:
        return doc, ws
    return doc, await decide(
        client, ws, *(approval(b) for b in ws["blocks"] if b["status"] == "pending")
    )


@pytest.mark.parametrize("bulk", [False, True])
async def test_approval_merges_a_late_matching_role_project_and_bullet(owners, test_env, bulk):
    client, _ = owners
    text = (
        "## Experience\n### Engineer — Transit\nRemote · 2021–2024\n"
        "#### Maps · 2022–2023\n- Built routing.\n- Tested routing."
    )
    _, draft_ws = await local_import(client, text, approve=False)
    # The same section was saved through another workflow after this draft was staged.
    factory, owner, *_ = test_env
    async with factory.begin() as db:
        for block in draft_ws["blocks"]:
            if block["text"] == "Tested routing.":
                continue
            db.add(
                ProfileClaim(
                    user_id=owner.id,
                    id="saved-" + block["id"],
                    parent_id="saved-" + block["parent_id"] if block["parent_id"] else None,
                    category=block["category"],
                    kind=block["kind"],
                    claim_text=block["text"],
                    employer_or_context=block["context"].replace("Transit", "TRANSIT"),
                    date_range=block["dates"],
                    provenance="owner",
                    verified_by_user=True,
                )
            )
    ws = await view(client)
    actions = [approval(b) for b in reversed(ws["blocks"]) if b["status"] == "pending"]
    if bulk:
        body = dict(revision=ws["revision"], decisions=actions, approve_all=True)
        saved = (await client.post(API + "/decisions", json=body)).raise_for_status().json()
        assert saved.pop("skipped") == {}
    else:
        saved = await decide(client, ws, *actions)
    assert saved.pop("merged") == {
        b["id"]: "saved-" + b["id"] for b in draft_ws["blocks"] if b["text"] != "Tested routing."
    }
    assert saved["approved"] == 4 and saved["pending"] == 0
    project = next(b for b in saved["blocks"] if b["text"] == "Maps")
    for detail in [b for b in saved["blocks"] if b["kind"] == "bullet"]:
        assert detail["parent_id"] == project["id"]
        assert detail["context"] == "TRANSIT · Maps"
        assert saved["markdown"].count(detail["text"]) == 1
    _, repeated = await local_import(client, text, approve=False)
    assert repeated == saved


async def test_merging_a_detail_relinks_a_pending_overview(owners, test_env):
    client, _ = owners
    await draft(test_env, overview=True)
    ws = await view(client)
    ws = await decide(client, ws, *(approval(b) for b in ws["blocks"] if b["kind"] == "heading"))
    project = next(b for b in ws["blocks"] if b["text"] == "Dispatch")
    detail = next(b for b in ws["blocks"] if b["kind"] == "bullet")
    _, ws = await local_import(client, "Built routing.", "detail", project["id"], approve=False)
    existing = next(b for b in ws["blocks"] if b["text"] == "Built routing.")
    ws = await decide(client, ws, approval(existing))
    existing = next(b for b in ws["blocks"] if b["text"] == "Built routing.")
    saved = await decide(
        client, ws, approval(detail, action="edit", text=existing["text"], attest=True)
    )
    assert saved.pop("merged") == {detail["id"]: existing["id"]}
    overview = next(b for b in saved["blocks"] if b["kind"] == "summary")
    assert overview["facts"] == [existing["text"]] and overview["status"] == "conflict"
    assert saved == await view(client)


async def test_repeated_pending_heading_uses_one_context_for_both_imports(owners):
    client, _ = owners
    await local_import(client, "# Maps\n- Built routing.", "project", approve=False)
    _, ws = await local_import(client, "# MAPS\n- BUILT ROUTING\n- Tested routing.", "project")
    assert ws["approved"] == 3 and not ws["pending"]
    assert all(b["context"] == "Maps" for b in ws["blocks"])
    assert ws["markdown"].count("Built routing.") == 1
    assert "Tested routing." in ws["markdown"]


async def test_similar_details_keep_their_scope_and_conflicting_measurements(owners):
    client, _ = owners
    await local_import(client, "# Maps\n- Processed 5 MB.", "project")
    _, ws = await local_import(client, "# Routing\n- Processed 5 MB.", "project")
    assert ws["approved"] == 4
    _, ws = await local_import(client, "# Maps\n- Processed 5 Mb.", "project", approve=False)
    incoming = next(b for b in ws["blocks"] if b["status"] == "pending")
    error = await decide(client, ws, approval(incoming), status=409)
    assert "Conflicting measurement" in error["detail"]
    assert await view(client) == ws


async def test_duplicate_cannot_publish_a_private_original_or_revive_a_dispute(owners):
    client, _ = owners
    _, ws = await local_import(client, "# Maps", "project", approve=False)
    saved = await decide(client, ws, approval(ws["blocks"][0], use="private"))
    original = saved["blocks"][0]
    _, ws = await local_import(client, "# Other", "project", approve=False)
    incoming = next(b for b in ws["blocks"] if b["status"] == "pending")
    result = await decide(client, ws, approval(incoming, action="edit", text="Maps", attest=True))
    assert result.pop("merged") == {incoming["id"]: original["id"]}
    assert result == saved and not result["markdown"]
    await decide(client, saved, approval(original, action="dispute"))
    _, ws = await local_import(client, "# Another", "project", approve=False)
    incoming = next(b for b in ws["blocks"] if b["status"] == "pending")
    await decide(
        client, ws, approval(incoming, action="edit", text="Maps", attest=True), status=422
    )
    assert await view(client) == ws


async def test_correcting_a_duplicate_section_merges_details_and_survives_reimport(owners):
    client, _ = owners
    _, base = await local_import(client, "# Maps\n- Built routing.", "project")
    heading, original = base["blocks"]
    text = "# Route maps\n- Built routing.\n- Tested routing."
    _, ws = await local_import(client, text, "project", approve=False)
    incoming = next(b for b in ws["blocks"] if b["text"] == "Route maps")
    saved = await decide(
        client,
        ws,
        approval(incoming, action="edit", text="Maps", context="Route maps", attest=True),
    )
    assert saved.pop("merged")[incoming["id"]] == heading["id"]
    assert saved == await view(client)
    assert saved["approved"] == 2 and saved["pending"] == 1
    assert saved["markdown"] == base["markdown"]
    new = next(b for b in saved["blocks"] if b["text"] == "Tested routing.")
    assert new["parent_id"] == heading["id"] and new["context"] == "Maps"
    saved = await decide(client, saved, approval(new, action="edit", text=new["text"], attest=True))
    assert {b["id"] for b in saved["blocks"]} >= {heading["id"], original["id"]}
    assert saved["markdown"].count("Built routing.") == 1
    assert "Tested routing." in saved["markdown"]
    _, repeated = await local_import(client, text, "project", approve=False)
    assert repeated == saved


@pytest.mark.parametrize(
    "project_name, ownership",
    [
        ("Maps", ("Shared responsibility for dispatch and routing. " * 6).strip()),
        ("Regional maps " * 19 + "routing", "Shared responsibility"),
    ],
)
async def test_long_project_context_survives_approval_and_correction(
    owners, project_name, ownership
):
    client, _ = owners
    text = (
        "## Experience\n### Engineer — Transit\nRemote · 2021–2024\n"
        f"#### {project_name} · 2022–2023 · {ownership}\n- Built routing."
    )
    _, ws = await local_import(client, text, approve=False)
    context = f"Transit · {project_name} · {ownership}"
    assert len(context) > 255
    role, project, detail = ws["blocks"]
    assert project["context"] == detail["context"] == context
    saved = await decide(client, ws, approval(role), approval(project))
    detail = saved["blocks"][-1]
    saved = await decide(
        client,
        saved,
        approval(
            detail,
            action="edit",
            text="Built route planning.",
            attest=True,
            context=detail["context"],
            dates=detail["dates"],
        ),
    )
    assert saved["approved"] == 3
    assert ownership in saved["markdown"]
    assert "Built route planning." in saved["markdown"]
    assert all(b["context"] == context for b in saved["blocks"][1:])
    assert await view(client) == saved


async def test_context_limit_preserves_the_entire_value_or_rejects_the_edit(owners):
    client, _ = owners
    _, ws = await local_import(client, "# Maps", "project", approve=False)
    heading = ws["blocks"][0]
    context = "Transit " * 499 + "Delivery"
    assert len(context) == 4000
    edit = approval(heading, action="edit", text="Maps", attest=True, context=context)
    await decide(client, ws, {**edit, "context": context + "!"}, status=422)
    assert await view(client) == ws
    saved = await decide(client, ws, edit)
    assert saved["blocks"][0]["context"] == context
    assert await view(client) == saved


async def test_reset_experience_allows_clean_reimport(owners, test_env):
    client, other = owners
    factory, owner, *_ = test_env
    text = "# Transit\n- Built routing.\n- Tested routing."
    _, untouched = await local_import(other, text, "project")
    doc, ws = await local_import(client, text, "project", approve=False)
    heading, first, second = ws["blocks"]
    await decide(client, ws, approval(heading), approval(first), approval(second, action="reject"))
    preferences = dict(
        target_roles=["Engineer"],
        resume_sources=[doc["source_doc_id"]],
        resume_contact=doc["source_doc_id"],
    )
    version = (await client.get("/api/profile")).json()["version"]
    (
        await client.put("/api/profile", json=dict(version=version, preferences=preferences))
    ).raise_for_status()
    async with factory.begin() as db:
        db.add(ResumeMaster(user_id=owner.id, automatic=True, outline={"old": True}))

    assert (await client.post(API + "/reset", json={"confirmation": "yes"})).status_code == 422
    assert (await view(client))["approved"] == 2
    result = (await client.post(API + "/reset", json={"confirmation": "DELETE"})).raise_for_status()
    prefs = result.json()["preferences"]
    assert prefs["target_roles"] == ["Engineer"]
    assert prefs["resume_sources"] is None and prefs["resume_contact"] is None
    async with factory() as db:
        for model in (
            SourceDocument,
            ProfileClaim,
            EditorialBlock,
            ExperienceSession,
            ExperienceDocument,
            ResumeMaster,
        ):
            assert not await db.scalar(select(model).where(model.user_id == owner.id))
    assert (await view(client))["blocks"] == []
    assert await view(other) == untouched
    fresh, ws = await local_import(client, text, "project", approve=False)
    assert fresh["source_doc_id"] != doc["source_doc_id"]
    assert ws["pending"] == 3 and not ws["approved"]


@pytest.mark.parametrize("correct_heading", [False, True])
async def test_same_local_file_preserves_mixed_decisions_on_fresh_preview(owners, correct_heading):
    client, _ = owners
    text = "# Transit\n- Built routing.\n- Tested routing."
    _, ws = await local_import(client, text, "project", approve=False)
    heading, first, second = ws["blocks"]
    if correct_heading:
        actions = [
            approval(heading, action="edit", text="Transit Co", dates="2022 – 2024", attest=True)
        ]
    else:
        actions = [approval(heading), approval(first)]
    saved = await decide(client, ws, *actions, approval(second, action="reject"))
    assert saved["approved"] == len(actions) and saved["pending"] == int(correct_heading)
    _, repeated = await local_import(client, text, "project", approve=False)
    assert repeated == saved
    if correct_heading:
        child = next(b for b in repeated["blocks"] if b["status"] == "conflict")
        assert (child["context"], child["dates"]) == ("Transit Co", "2022 – 2024")
        confirmed = await decide(
            client,
            repeated,
            approval(
                child,
                action="edit",
                attest=True,
                text=child["text"],
                context=child["context"],
                dates=child["dates"],
            ),
        )
        assert confirmed["approved"] == 2 and not confirmed["pending"]


@pytest.mark.parametrize("targeted", [False, True])
async def test_reimport_after_editing_approved_heading(owners, targeted, test_env):
    client, _ = owners
    text = "# Transit\n- Built routing.\n- Tested routing."
    target = None
    if targeted:
        _, base = await local_import(client, "# Transit", "project")
        target = base["blocks"][0]["id"]
    _, ws = await local_import(client, text, "project", target, approve=False)
    saved = await decide(
        client,
        ws,
        *[
            approval(b, action="reject" if b["text"] == "Tested routing." else "approve")
            for b in ws["blocks"]
            if b["status"] == "pending"
        ],
    )
    heading, child = saved["blocks"]
    edited = await decide(
        client,
        saved,
        approval(
            heading,
            action="edit",
            text="Transit" if targeted else "Transit Co",
            dates="2022 – 2024",
            attest=True,
        ),
    )
    assert edited["pending"] == 1
    _, repeated = await local_import(client, text, "project", target, approve=False)
    assert repeated == edited
    confirmed = await decide(client, edited, approval(child))
    # An abandoned import can leave a second receipt without a surviving fact.
    factory, user, *_ = test_env
    async with factory.begin() as db:
        for old in await documents.receipts(db, user.id, ["superseded"]):
            db.add(
                EditorialBlock(
                    user_id=user.id,
                    digest=old.digest,
                    state="superseded",
                    content={},
                    decided_at=old.decided_at,
                    created_at=old.decided_at,
                )
            )
    _, repeated = await local_import(client, text, "project", target, approve=False)
    assert repeated == confirmed


@pytest.mark.parametrize("withdraw", ["heading", "detail"])
async def test_scoped_detail_from_another_primary_needs_both_sources(owners, test_env, withdraw):
    client, _ = owners
    first, ws = await local_import(client, "# Dispatch\n- Built route planning.", "project")
    project, original = ws["blocks"]
    assert project["kind"] == "heading" and original["parent_id"] == project["id"]
    second, ws = await local_import(
        client, "Added retries for slow connections.", "detail", project["id"]
    )
    assert ws["approved"] == 3 and "Dispatch · Dispatch" not in ws["markdown"]
    detail = next(b for b in ws["blocks"] if "retries" in b["text"])
    assert detail["parent_id"] == project["id"] and detail["category"] == "project"
    factory, owner, *_ = test_env
    async with factory() as db:
        rows, *_ = await library(db, owner.id)
        assert [r["source_doc_id"] for r in rows[detail["id"]]["originals"]] == [
            second["source_doc_id"],
            first["source_doc_id"],
        ]
    source = first if withdraw == "heading" else second
    (
        await client.patch(
            "/api/intake/documents/" + source["source_doc_id"] + "/redaction",
            json={"redacted_text": "Replaced."},
        )
    ).raise_for_status()
    result = await view(client)
    async with factory() as db:
        for purpose in ("local", "matching"):
            assert detail["id"] not in {c.id for c in await evidence(db, owner.id, purpose)}
    assert "retries" not in result["markdown"]
    assert ("route planning" in result["markdown"]) == (withdraw == "detail")


@pytest.mark.parametrize("approved", [False, True])
async def test_continue_with_deep_proposes_wording_once_for_saved_local_original(
    test_env, owners, approved
):
    client, _ = owners
    doc, initial = await local_import(client, ORIGINAL, approve=approved)
    body = dict(
        destination="multiple",
        source_doc_id=doc["source_doc_id"],
        redacted_sha256=doc["redacted_sha256"],
    )
    preview = (await client.post(API + "/preview", json=body)).raise_for_status().json()
    body["authorization"] = preview["authorization"]

    def handler(request):
        data = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if "passages" in data:
            out = dict(
                blocks=[
                    dict(
                        id="a",
                        source="primary",
                        category="role",
                        kind="bullet",
                        text=ORIGINAL,
                        quote=ORIGINAL,
                    )
                ]
            )
        elif "facts" in data:
            out = dict(blocks=[dict(id="a", assertions=[dict(text=REWRITE, source_ids=["a"])])])
        else:
            out = support(data)
        return httpx.Response(
            200,
            json=dict(
                choices=[dict(message=dict(content=json.dumps(out)))],
                usage=dict(prompt_tokens=100, completion_tokens=70),
            ),
        )

    with respx.mock() as mock:
        route = mock.post(test_env[3].llm_base_url + "/chat/completions").mock(side_effect=handler)
        for _ in range(2):
            (await client.post(API + "/sessions", json=body)).raise_for_status()
        assert route.call_count == 3
    ws = await view(client)
    assert ws["markdown"] == initial["markdown"] and ws["pending"] == 1
    proposal = next(b for b in ws["blocks"] if b["status"] == "pending")
    assert proposal["text"] == REWRITE and proposal["ai"]
    assert proposal["previous"] == (ORIGINAL if approved else None)
    assert proposal["facts"] == [ORIGINAL]
    ws = await decide(client, ws, approval(proposal))
    assert ws["approved"] == 1 and ws["markdown"].count(REWRITE) == 1
    assert ws["blocks"][0]["facts"] == [ORIGINAL]


async def clarification_draft(test_env, client):
    factory, user, *_ = test_env
    block = Block(
        id="summary",
        category="role",
        kind="summary",
        text="Professional software work began in March 2021.",
        reason="Does March 2021 intentionally exclude the 2019 student role?",
        source="n0",
        quote="Original source excerpt kept out of the chat.",
    )
    async with factory.begin() as db:
        await documents.stage(
            db,
            user.id,
            [block],
            restrictions=["confidential tool"],
            notes=[dict(kind="project_notes", filename="notes.md", source_hash="a" * 64)],
        )
    ws = await view(client)
    entry = ws["blocks"][0]
    assert entry["use"] == "private" and entry["status"] == "conflict"
    return ws, dict(id=entry["id"], revision=ws["revision"], wording=entry["text"], answer="Yes.")


async def test_clarify_is_a_conversation_until_the_owner_saves(test_env, owners):
    client, _ = owners
    ws, body = await clarification_draft(test_env, client)
    entry = ws["blocks"][0]
    first = dict(reply="What changed in March 2021?", wording=None)
    second = dict(
        reply="This distinguishes the student role from full-time work.",
        wording="After a 2019 student role, I began full-time software work in March 2021.",
    )
    replies = iter([first, second])
    requests = []

    def handler(request):
        data = json.loads(request.content)
        assert data["model"] == test_env[-1].llm_deep_model
        requests.append(json.loads(data["messages"][-1]["content"]))
        return httpx.Response(
            200,
            json=dict(
                choices=[dict(message=dict(content=json.dumps(next(replies))))],
                usage=dict(prompt_tokens=100, completion_tokens=70),
            ),
        )

    with respx.mock() as mock:
        mock.post(test_env[-1].llm_base_url + "/chat/completions").mock(side_effect=handler)
        response = await client.post(API + "/clarify", json=body)
        assert response.raise_for_status().json() == first
        assert await view(client) == ws
        assert requests == [
            dict(question=entry["reason"], wording=entry["text"], answer="Yes.", history=[])
        ]
        history = [dict(answer="Yes.", **first)]
        body.update(history=history, answer="Full-time work started then.")
        response = await client.post(API + "/clarify", json=body)
        assert response.raise_for_status().json() == second
        assert requests[-1]["history"] == history
        assert await view(client) == ws
        result = await decide(
            client,
            ws,
            approval(
                entry,
                action="edit",
                text=second["wording"],
                context="Summary",
                use="private",
                attest=True,
            ),
        )
        assert result["blocks"][0]["text"] == second["wording"]
        assert result["blocks"][0]["status"] == "private"
        assert not result["markdown"] and not result["pending"]
        assert (await client.post(API + "/clarify", json=body)).status_code == 409
        assert len(requests) == 2


async def test_clarify_checks_owner_and_screens_the_whole_exchange(test_env, owners):
    client, other = owners
    _, body = await clarification_draft(test_env, client)
    with respx.mock() as mock:
        route = mock.post(test_env[-1].llm_base_url + "/chat/completions")
        wrong_owner = dict(body, revision=(await view(other))["revision"])
        assert (await other.post(API + "/clarify", json=wrong_owner)).status_code == 422
        for change in [
            dict(answer="   "),
            dict(answer="me@example.com"),
            dict(wording="confidential tool"),
            dict(history=[dict(reply="Try this", answer="ok", wording="confidential tool")]),
        ]:
            response = await client.post(API + "/clarify", json=body | change)
            assert response.status_code == 422
        assert not route.called
        out = dict(reply="Try this.", wording="Developed a confidential tool.")
        route.respond(
            200,
            json=dict(
                choices=[dict(message=dict(content=json.dumps(out)))],
                usage=dict(prompt_tokens=100, completion_tokens=70),
            ),
        )
        response = await client.post(API + "/clarify", json=body)
        assert response.status_code == 422 and "restricted wording" in response.text
