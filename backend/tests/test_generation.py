"""Inspect only synthetic data, from request boundaries through revision replay."""

import uuid

import pytest
from sqlalchemy import select

from app.db.models import CandidateProfile, Job, ProfileClaim, ResumeVariant, User
from app.resume.composition import admissible
from app.resume.writing import Suggestion
from tests.test_drafting import bullet, outline, verdict, warm
from tests.test_experience_variants import record
from tests.test_variants import ORIGINAL, completion
from tests.test_variants import setup as setup
from tests.test_writing import example


async def test_private_loss_trace_has_usage_and_no_rejected_prose(setup):
    client, _, job, route, _ = setup
    invalid = "Invented this private metric of 98%."
    route.mock(
        side_effect=[
            outline("real"),
            completion(
                lines=[bullet(invalid), bullet("used Rust.", "different")],
                follow_ups=[
                    dict(source_id="private-id", topic="validation"),
                    dict(source_id="real", topic="scale"),
                    dict(source_id="real", topic="validation"),
                ],
            ),
            completion(decisions=[dict(index=0, verdict="unsupported")], gaps=["testing"]),
        ]
    )
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    report = draft["validation_report_json"]
    audit = report["generation"]
    rows = {r["id"]: r for r in report["choices"]}
    assert report["follow_ups"][0]["topic"] == "validation"
    assert report["question_focus"] == {"validation": "testing"}
    assert audit["unapproved"] == 1 and audit["restricted"] == 1
    assert set(audit["inputs"]) == {"posting", "pool", "settings"}
    assert not audit["master_reused"] and route.call_count == 3
    assert {name: call["prompt_version"] for name, call in audit["passes"].items()} == {
        "master": "v2",
        "writer": "v12",
        "reviewer": "v5",
    }
    assert all(p["input_tokens"] == 600 and p["attempts"] == 1 for p in audit["passes"].values())
    assert set(audit["paper_points"]) == {"Letter", "A4"}
    assert sum(audit["outcomes"].values()) == len(rows)
    assert rows["real"]["wording_events"] == ["edited", "filtered", "restored"]
    assert rows["different"]["wording_events"] == ["edited", "review_rejected", "restored"]
    assert rows["real"]["outcome"] == "included" and ORIGINAL in draft["rendered_markdown"]
    for value in (invalid, "private-id", "unreviewed skill", "Private raw source."):
        assert value not in str(draft)
        assert all(value not in call.request.content.decode() for call in route.calls)


async def test_posting_changed_before_save_discards_attempt(setup, test_env):
    client, _, job, route, _ = setup
    factory, *_ = test_env

    async def replace(request):
        async with factory.begin() as db:
            row = await db.get(Job, uuid.UUID(job.split("/")[-1]))
            row.description_plain = "Maintain new reports"
        return completion(lines=[bullet(ORIGINAL)])

    await warm(client, route)
    route.mock(side_effect=replace)
    response = await client.post(job + "/tailor")
    assert response.status_code == 409 and "changed" in response.text
    assert route.call_count == 1
    async with factory() as db:
        assert await db.scalar(select(ResumeVariant.id)) is None


async def test_verified_intro_keeps_achievement_in_its_project_on_replay(setup, test_env):
    client, _, job, route, doc = setup
    factory, user, *_ = test_env
    facts = record("a", "Lake", "2022 – Present")
    facts["a"]["claim_text"] = "Developed services for search and billing."
    facts["b"] = dict(facts["a"], id="b", claim_text="Maintained nightly reporting tools.")
    async with factory.begin() as db:
        for fact in facts.values():
            db.add(ProfileClaim(**fact, user_id=user.id, verified_by_user=True, provenance="owner"))
    await warm(client, route)
    intro = dict(
        kind="summary", source_ids=["a"], text="Engineer with experience building services."
    )
    lines = [intro, bullet(facts["a"]["claim_text"], "a"), bullet(facts["b"]["claim_text"], "b")]
    route.mock(side_effect=[completion(lines=lines), verdict("supported")])
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    report = draft["validation_report_json"]
    assert report["reviewed_indices"] == report["automatic_suggestions"] == [0]
    assert report["summary_source"] is None
    markdown = draft["rendered_markdown"]
    assert markdown.count("search and billing") == 1
    assert (
        markdown.index(intro["text"])
        < markdown.index("Portal")
        < markdown.index("search and billing")
    )
    body = dict(
        selected_claim_ids=draft["tailoring_plan_json"]["selected_claim_ids"],
        contact_source_doc_id=doc,
    )
    path = "/api/variants/" + draft["id"] + "/render"
    reverted = (await client.post(path, json=body)).raise_for_status().json()
    assert "## Summary" not in reverted["rendered_markdown"]
    assert facts["a"]["claim_text"] in reverted["rendered_markdown"]
    restored = (
        (
            await client.post(
                "/api/variants/" + reverted["id"] + "/render",
                json=dict(body, approved_suggestions=report["automatic_suggestions"]),
            )
        )
        .raise_for_status()
        .json()
    )
    assert restored["rendered_markdown"] == draft["rendered_markdown"]
    # Removing the cited project fact invalidates the intro, even if its sibling remains.
    missing = await client.post(path, json=dict(selected_claim_ids=["b"], approved_suggestions=[0]))
    assert missing.status_code == 409
    solo = (
        (await client.post(path, json=dict(selected_claim_ids=["a"], approved_suggestions=[0])))
        .raise_for_status()
        .json()
    )
    assert intro["text"] in solo["rendered_markdown"]
    assert solo["rendered_markdown"].count("search and billing") == 1
    assert facts["b"]["claim_text"] not in solo["rendered_markdown"]
    assert route.call_count == 2


@pytest.mark.parametrize(
    "source",
    [
        "Built reporting tools.",
        "Helped build reporting tools.",
        "Built two reporting tools.",
        "Tested reporting tools.",
        "Built reporting tools in Python.",
    ],
)
def test_same_action_never_pools_qualifiers_or_changes_project(source):
    rows = {
        "a": dict(example("Built dashboards."), supports=["p", "r"]),
        "b": dict(example(source), supports=["p", "r"]),
    }
    edit = Suggestion(
        kind="bullet", source_ids=["a", "b"], text="Built dashboards and reporting tools."
    )
    assert admissible(edit, rows, []) == (source == "Built reporting tools.")
    rows["b"]["supports"] = ["other", "r"]
    assert not admissible(edit, rows, [])


async def test_reviewer_veto_cannot_reenter_through_local_polish(setup, test_env):
    client, _, job, route, _ = setup
    factory, *_ = test_env
    async with factory.begin() as db:
        claim = await db.get(ProfileClaim, "real")
        claim.claim_text = "Conducted a review of payment APIs."
    await warm(client, route)
    edit = bullet("Reviewed payment APIs.")
    route.mock(side_effect=[completion(lines=[edit]), verdict("unsupported")])
    export = (await client.post(job + "/tailor")).raise_for_status().json()
    assert "Conducted a review" in export["rendered_markdown"]
    assert edit["text"] not in str(export)
    assert route.call_count == 2 and edit["text"] in route.calls[1].request.content.decode()
    report = export["validation_report_json"]
    assert report["suggestions"] == [] and report["generation"]["review"] == "complete"
    response = await client.post(
        "/api/variants/" + export["id"] + "/render",
        json=dict(selected_claim_ids=["real"], approved_suggestions=[0]),
    )
    assert response.status_code == 409 and route.call_count == 2


@pytest.mark.parametrize(
    "change", ["description", "requirements", "aliases", "repair", "connection"]
)
async def test_changed_inputs_stop_before_the_next_request(setup, test_env, change):
    client, _, job, route, _ = setup
    factory, user, *_ = test_env

    async def replace(request):
        async with factory.begin() as db:
            row = await db.get(Job, uuid.UUID(job.split("/")[-1]))
            if change == "connection":
                account = await db.get(User, user.id)
                account.provider_ciphertext = "new connection"
            elif change == "aliases":
                profile = await db.scalar(
                    select(CandidateProfile)
                    .where(CandidateProfile.user_id == user.id)
                    .order_by(CandidateProfile.version.desc())
                )
                profile.skill_aliases_json = {"Redis": ["KV"]}
            elif change == "requirements":
                row.extracted_json = {"required_skills": ["Ruby"]}
            else:
                row.description_plain = "This is a different job"
        if change == "repair":
            return completion(invalid="trigger repair")
        return completion(lines=[bullet()])

    await warm(client, route)
    route.mock(side_effect=replace)
    response = await client.post(job + "/tailor")
    assert response.status_code == 409 and "changed" in response.text
    assert route.call_count == 1
    async with factory() as db:
        assert await db.scalar(select(ResumeVariant.id)) is None


async def add_result(test_env, title):
    factory, user, *_ = test_env
    facts = record("a", "Lake", "2022 – Present")
    facts["aproject"]["claim_text"] = title
    facts["a"]["claim_text"] = "Achieved a 25% reduction in API latency."
    facts["b"] = dict(facts["a"], id="b", claim_text="Conducted a review of payment APIs.")
    async with factory.begin() as db:
        for fact in facts.values():
            db.add(ProfileClaim(**fact, user_id=user.id, verified_by_user=True, provenance="owner"))


@pytest.mark.parametrize("stop,with_intro", [("", False), (".", False), ("", True)])
async def test_veto_covers_equivalent_edits_and_derived_summary(setup, test_env, stop, with_intro):
    client, _, job, route, _ = setup
    await add_result(test_env, "Portal")
    await warm(client, route)
    edit = bullet("Reduced API latency by 25%" + stop, "a")
    other = bullet("Reviewed payment APIs.", "b")
    lines = [edit, other]
    decisions = ["measurement", "supported"]
    if with_intro:
        lines.append(
            dict(kind="summary", source_ids=["a"], text="Engineer who reduced API latency by 25%.")
        )
        decisions.append("supported")
    route.mock(side_effect=[completion(lines=lines), verdict(*decisions)])
    result = (await client.post(job + "/tailor")).raise_for_status().json()
    assert "Achieved a 25% reduction" in result["rendered_markdown"]
    assert "reduced api latency" not in str(result).lower()
    assert "Reviewed payment APIs." in result["rendered_markdown"]
    report = result["validation_report_json"]
    assert report["generation"]["locally_filtered"] == 0
    assert report["generation"]["fallback"] == "partial"
    assert report["suggestions"] == [other] and report["reviewed_indices"] == [0]


@pytest.mark.parametrize(
    "title",
    [
        "Unreleased hackathon prototype (not shipped)",
        "Portal · in development",
        "Proof-of-concept",
        "Portal · shared ownership",
    ],
)
async def test_qualified_result_stays_in_context_in_preview_and_export(setup, test_env, title):
    client, _, job, route, _ = setup
    await add_result(test_env, title)
    intro = dict(kind="summary", source_ids=["a"], text="Engineer who reduced API latency by 25%.")
    await warm(client, route)
    lines = [
        intro,
        bullet("Achieved a 25% reduction in API latency.", "a"),
        bullet("Reviewed payment APIs.", "b"),
    ]
    route.mock(side_effect=[completion(lines=lines), verdict("supported")])
    result = (await client.post(job + "/tailor")).raise_for_status().json()
    report = result["validation_report_json"]
    review = route.calls[1].request.content.decode()
    assert intro["text"] not in review and title in review and "25%" in review
    assert report["generation"]["locally_filtered"] == 1
    assert not report["summary_source"] and "## Summary" not in result["rendered_markdown"]
    assert all(s["kind"] != "summary" for s in report["suggestions"])
    assert title in result["rendered_html"] and "25%" in result["rendered_markdown"]
    assert next(row for row in report["choices"] if row["id"] == "a")["summary_eligible"] is False
