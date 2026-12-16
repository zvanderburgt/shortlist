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
