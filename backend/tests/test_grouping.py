"""Synthetic regression cases for source context and repeated intake."""

import json

import respx

from app.resume.grouping import ResumeIndex
from app.resume.schemas import ExtractedClaimItem
from tests.conftest import _make_client_for_user

RESUME = """## Technical skills
**Languages:** Spanish, French
**Office:** Scheduling, Spreadsheets
## Experience
### Coordinator — Pine Clinic
#### Intake redesign · 2024
- Trained four colleagues on new forms
- Stack: Forms, Sheets
> Evidence check: draft note
### Clerk — Lake Clinic
- Scheduled visits
### Clerk — Oak Clinic
- Scheduled visits
## Key achievements
- Supported community outreach
"""


def fact(text, context="General Skills", category="skill", dates=None):
    return ExtractedClaimItem(
        claim_text=text, employer_or_context=context, category=category, date_range=dates
    )


def test_context_recovery_is_conservative():
    index = ResumeIndex(RESUME)
    assert index.normalize(fact("Spanish")).claim_text == "Languages: Spanish, French"
    assert index.normalize(fact("Stack: Forms, Sheets")).employer_or_context == (
        "Pine Clinic — Intake redesign"
    )
    assert index.normalize(fact("Supported community outreach")).employer_or_context == (
        "Key achievements"
    )
    for item in [
        fact("Scheduled visits", "Oak Clinic"),
        fact("Spanish", "Another job"),
        fact("Evidence check: draft note"),
        fact("Not in the resume"),
    ]:
        assert index.normalize(item) == item
    assert index.review(fact("Scheduled visits", "Oak Clinic")) != index.review(
        fact("Scheduled visits", "Lake Clinic")
    )
    assert index.review(fact("French")) != index.review(fact("Spanish, French"))
    assert index.review(fact("Scheduled visits", "Oak Clinic", dates="2020")) != index.review(
        fact("Scheduled visits", "Oak Clinic", dates="2021")
    )


async def test_repeated_intake_keeps_verified_and_groups_new_claims(test_env):
    factory, user, _, settings = test_env
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        claims = [
            fact("Spanish"),
            fact("French"),
            fact("Languages: Spanish, French"),
            fact("Trained four colleagues on new forms", "Intake redesign", "role", "2024"),
            fact("Stack: Forms, Sheets", "General Skills", "skill", "2024"),
        ]
        answer = json.dumps({"claims": [c.model_dump() for c in claims]})
        router.post(settings.llm_base_url.rstrip("/") + "/chat/completions").respond(
            200,
            json={
                "choices": [{"message": {"content": answer}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 100},
            },
        )

        async def preview():
            data = (
                await client.post("/api/intake/scrub-preview", json={"raw_text": RESUME})
            ).json()
            return {
                "source_doc_id": data["source_doc_id"],
                "redacted_sha256": data["redacted_sha256"],
                "confirm_redaction_reviewed": True,
            }

        body = await preview()
        prior = (
            await client.post(
                "/api/claims",
                json={
                    **fact("Spanish, French").model_dump(),
                    "verified_by_user": True,
                    "source_doc_id": body["source_doc_id"],
                },
            )
        ).json()
        path = "/api/intake/extract-claims"
        first = await client.post(path, json=body)
        assert first.status_code == 201
        assert len(first.json()["claims"]) == 2
        for again in (body, await preview()):
            assert (await client.post(path, json=again)).json()["claims"] == []
        saved = (await client.get("/api/claims")).json()
        assert len(saved) == 3
        original = next(c for c in saved if c["id"] == prior["id"])
        assert original["verified_by_user"] and original["employer_or_context"] == "General Skills"
        assert original["review_group"] == "Skills — Languages"
        assert {c["review_group"] for c in saved} == {
            "Skills — Languages",
            "Pine Clinic — Intake redesign",
        }


def test_plain_resume_sections_end_at_next_heading():
    index = ResumeIndex("""PROFESSIONAL SUMMARY
Coordinated events for clients.
CORE COMPETENCIES
Languages: French, Spanish
PROFESSIONAL EXPERIENCE
Coordinator | Lake Hall | 2020–2024
• Supported events
EDUCATION
Certificate: Events
""")
    assert index.normalize(fact("French")).claim_text == "Languages: French, Spanish"
    assert index.normalize(fact("Events")).employer_or_context == "General Skills"
    assert (
        index.normalize(fact("Supported events", "Lake Hall", "role")).employer_or_context
        == "Lake Hall"
    )
    assert (
        index.normalize(fact("Coordinated events for clients.")).employer_or_context
        == "PROFESSIONAL SUMMARY"
    )


async def test_local_additions_and_owner_scoped_group_changes(test_env):
    factory, user, other, settings = test_env
    add = "/api/claims/experience"
    verify = "/api/claims/verify-bulk"
    delete = "/api/claims/delete-bulk"
    job = {
        "kind": "job",
        "title": "Coordinator",
        "employer": "Pine Clinic",
        "date_range": "2025 – Present",
        "details": "- Managed bookings\n• Trained two staff\nManaged bookings",
    }
    project = {"kind": "project", "title": "Garden", "details": "Planted trees"}
    async with (
        _make_client_for_user(factory, user, settings) as client,
        _make_client_for_user(factory, other, settings) as second,
        respx.mock() as router,
    ):
        assert (await client.post(add, json=job | {"employer": " "})).status_code == 422
        first = await client.post(add, json=job)
        assert first.status_code == 201, first.text
        source = first.json()["document"]["source_doc_id"]
        drafts = first.json()["claims"]
        assert len(drafts) == 2
        assert all(
            c["source_doc_id"] == source
            and not c["verified_by_user"]
            and c["review_group"] == "Pine Clinic — Coordinator"
            for c in drafts
        )
        assert (await client.post(add, json=job)).status_code == 409
        standalone = (await client.post(add, json=project)).json()["claims"][0]
        assert standalone["category"] == "project" and standalone["review_group"] == "Garden"
        assert standalone["source_doc_id"] != source
        assert len((await client.get("/api/intake/documents")).json()) == 2
        foreign = (await second.post(add, json=project)).json()["claims"][0]
        ids = [c["id"] for c in drafts]
        for path in [verify, delete]:
            assert (
                await client.post(path, json={"claim_ids": ids + [foreign["id"]]})
            ).status_code == 409
        assert len((await client.get("/api/claims?verified=false")).json()) == 3
        selection = {"claim_ids": ids, "updated_at": {c["id"]: c["updated_at"] for c in drafts}}
        result = await client.post(verify, json=selection)
        assert result.status_code == 200 and result.json()["updated_count"] == 2
        assert (await client.post(delete, json=selection)).status_code == 409
        assert len((await client.get("/api/claims?verified=true")).json()) == 2
        selection["updated_at"] = {c["id"]: c["updated_at"] for c in result.json()["claims"]}
        header = {**selection, "employer_or_context": "Pine — Coordinator", "date_range": "2025"}
        assert (await second.patch(add + "/header", json=header)).status_code == 409
        edited = await client.patch(add + "/header", json=header)
        assert edited.status_code == 200, edited.text
        assert len(edited.json()) == 2
        assert all(
            c["employer_or_context"] == "Pine — Coordinator"
            and c["date_range"] == "2025"
            and not c["verified_by_user"]
            for c in edited.json()
        )
        selection["updated_at"] = {c["id"]: c["updated_at"] for c in edited.json()}
        assert (await client.post(delete, json=selection)).status_code == 204
        assert (await client.get("/api/claims")).json() == [standalone]
        assert (await client.get("/api/intake/documents/" + source)).status_code == 200
        assert len((await second.get("/api/claims")).json()) == 1
        assert not router.calls


async def test_edit_shared_header_preserves_project_dates_and_checks_versions(test_env):
    factory, user, _, settings = test_env
    async with _make_client_for_user(factory, user, settings) as client:

        async def add(text, kind, parent=None, project=False):
            response = await client.post(
                "/api/claims",
                json={
                    "claim_text": text,
                    "kind": kind,
                    "parent_id": parent,
                    "category": "project" if project else "role",
                    "employer_or_context": "Lake · Maps" if project else "Lake",
                    "date_range": "2024" if project else "2023–2025",
                    "verified_by_user": True,
                },
            )
            assert response.status_code == 201, response.text
            return response.json()

        role = await add("Developer", "heading")
        bullet = await add("Built APIs", "bullet", role["id"])
        project = await add("Maps", "heading", role["id"], True)
        stack = await add("Stack: Python", "stack", project["id"], True)
        rows = [role, bullet, project, stack]
        body = {
            "claim_ids": [c["id"] for c in rows],
            "updated_at": {c["id"]: c["updated_at"] for c in rows},
            "heading_id": role["id"],
            "title": "Engineer",
            "employer_or_context": "Pine",
            "date_range": "2023–Present",
        }
        path = "/api/claims/experience/header"
        incomplete = {**body, "claim_ids": [role["id"], bullet["id"]]}
        assert (await client.patch(path, json=incomplete)).status_code == 409
        response = await client.patch(path, json=body)
        assert response.status_code == 200, response.text
        saved = {c["id"]: c for c in response.json()}
        assert saved[role["id"]]["claim_text"] == "Engineer"
        assert saved[bullet["id"]]["date_range"] == "2023–Present"
        assert saved[stack["id"]]["employer_or_context"] == "Pine · Maps"
        assert saved[project["id"]]["date_range"] == "2024"
        assert not any(c["verified_by_user"] for c in saved.values())
        assert (await client.patch(path, json=body)).status_code == 409
