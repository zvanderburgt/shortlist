"""Synthetic master resume and free narrative; no live provider."""

import json

import respx

from app.resume.constraints import banned_facts
from tests.conftest import _make_client_for_user

MASTER = """---
owner: Private Name
---
# Master resume — Private Name
## Contact
Private Street
## Experience
### Developer — Pine
Lake City · January 2024 – Present
#### Calendar · 2025 – Present · co-designed
> Evidence check — Private server
- Built schedule filters
- Stack: Python · SQLite
#### Billing · 2024 – 2025 · core developer
- Added receipts
## Do not claim
- Sole authorship
## Gaps and open questions
- Number of customers
## Variant log
- Private application
"""


async def extract(client, text):
    preview = (await client.post("/api/intake/scrub-preview", json={"raw_text": text})).json()
    response = await client.post(
        "/api/intake/extract-claims",
        json={
            "source_doc_id": preview["source_doc_id"],
            "redacted_sha256": preview["redacted_sha256"],
            "confirm_redaction_reviewed": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["claims"]


async def test_plain_resume_keeps_all_projects_and_stacks(test_env):
    factory, user, _, settings = test_env
    text = """TECHNICAL SKILLS
- Languages: Python, SQL
EXPERIENCE
Developer — Elm
Toronto · 2023 – Present
Maps · co-designed · 2024 – Present
- Built a dashboard
- Stack: Python, SQL
Additional project work at Elm
- Calendar: built the API
- Receipts: added reporting
Analyst — Elm
Toronto · 2020 – 2023
- Automated reports
KEY ACHIEVEMENTS
- Presented at a conference"""
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        claims = await extract(client, text)
        assert not router.calls
        skill, role, project, fact, stack, calendar, api, receipts, report, analyst, task, win = (
            claims
        )
        assert skill["claim_text"] == "Languages: Python, SQL"
        assert project["claim_text"] == "Maps · co-designed"
        assert project["date_range"] == stack["date_range"] == "2024 – Present"
        assert fact["parent_id"] == stack["parent_id"] == project["id"]
        assert calendar["parent_id"] == receipts["parent_id"] == role["id"]
        assert api["parent_id"] == calendar["id"] and report["parent_id"] == receipts["id"]
        assert task["parent_id"] == analyst["id"]
        assert win["parent_id"] is None
        assert not await extract(client, text)


async def test_master_record_and_corrections(test_env):
    factory, user, other, settings = test_env
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        claims = await extract(client, MASTER)
        role, project, fact, stack, second, receipt = claims
        assert not router.calls
        assert all(not c["verified_by_user"] for c in claims)
        assert role["date_range"] == "January 2024 – Present"
        assert project["claim_text"] == "Calendar · co-designed"
        assert project["parent_id"] == second["parent_id"] == role["id"]
        assert stack["parent_id"] == fact["parent_id"] == project["id"]
        assert stack["kind"] == "stack" and stack["date_range"] == "2025 – Present"
        assert (
            receipt["parent_id"] == second["id"]
            and receipt["employer_or_context"] == "Pine · Billing"
        )
        async with factory() as db:
            assert await banned_facts(db, user.id) == ["Sole authorship", "Number of customers"]
            assert not await banned_facts(db, other.id)
        path = "/api/claims/" + fact["id"]
        assert (await client.patch(path, json={"parent_id": second["id"]})).status_code == 422
        assert (await client.post(path + "/verify", json={})).status_code == 200
        corrected = (
            await client.patch(path, json={"claim_text": "Co-designed schedule filters"})
        ).json()
        assert not corrected["verified_by_user"] and corrected["provenance"] == "owner_correction"
        assert corrected["as_of"] and corrected["original_text"] == "Built schedule filters"
        heading = await client.patch(
            "/api/claims/" + project["id"], json={"claim_text": "Calendar · core developer"}
        )
        assert heading.status_code == 200
        assert not await extract(client, MASTER)
    async with _make_client_for_user(factory, other, settings) as client:
        assert (
            await client.post("/api/claims", json=stack | {"source_doc_id": None})
        ).status_code == 404


async def test_narrative_uses_only_public_evidence(test_env):
    factory, user, _, settings = test_env
    role = dict(
        category="role",
        employer_or_context="Elm",
        claim_text="Engineer",
        kind="heading",
        evidence="Engineer at Elm",
    )
    project = dict(
        category="project",
        employer_or_context="Elm · Maps",
        claim_text="Maps",
        kind="heading",
        parent_index=0,
        evidence="Maps",
    )
    fact = dict(
        project, kind="bullet", parent_index=1, claim_text="Built Maps", evidence="built Maps"
    )
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        route = router.post(settings.llm_base_url.rstrip("/") + "/chat/completions").respond(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"claims": [role, project, fact, dict(fact, evidence="invented")]}
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 100},
            },
        )
        a, b, c = await extract(
            client, "I was an Engineer at Elm and built Maps.\n## Do not claim\n- Secret savings"
        )
        assert b["parent_id"] == a["id"] and c["parent_id"] == b["id"]
        assert c["original_text"] == "built Maps"
        assert "Secret savings" not in route.calls[0].request.content.decode()
