"""Full-draft integration with real authorization, replay and mocked model requests."""

import json
import uuid

import pytest
from sqlalchemy import select

from app.db.models import EditorialBlock, Job, ProfileClaim, ResumeVariant
from app.resume import documents
from tests.test_experience_variants import record
from tests.test_variants import ORIGINAL, completion
from tests.test_variants import setup as setup

MODE = "/tailor"
EDIT = ORIGINAL.replace("Built", "Developed")


def outline(*keys):
    return completion(stories=[dict(focus="delivery", source_ids=list(keys))], highlights=[keys[0]])


async def warm(client, route):
    route.mock(return_value=outline("real"))
    (await client.post("/api/master")).raise_for_status()
    route.reset()


def bullet(text=EDIT, *keys):
    return dict(kind="bullet", source_ids=list(keys or ("real",)), text=text)


def verdict(*values):
    return completion(decisions=[dict(index=i, verdict=v) for i, v in enumerate(values)], gaps=[])


async def test_full_master_scoped_review_and_reversible_export(setup, test_env):
    client, _, job, route, doc = setup
    factory, user, *_ = test_env
    facts = record("a", "Lake", "2022 – Present")
    facts["a"]["claim_text"] = "Developed a payment service in Python for the checkout portal."
    facts["b"] = dict(facts["a"], id="b", claim_text="Added contract tests.")
    facts["ed"] = dict(
        id="ed", category="education", employer_or_context="Academy", claim_text="Private degree"
    )
    for i in range(100):
        facts[str(i)] = dict(
            id=str(i),
            category="project",
            employer_or_context="Studio",
            claim_text=f"Maintained service number {i}.",
        )
    guidance = "Developed a checkout payment service with Python."
    async with factory.begin() as db:
        for fact in facts.values():
            db.add(ProfileClaim(**fact, user_id=user.id, verified_by_user=True, provenance="owner"))
        await db.flush()
        claims = await documents.claims(db, user.id)
        db.add(
            EditorialBlock(
                user_id=user.id,
                state="approved",
                digest="a" * 64,
                claim_id="a",
                content=dict(
                    narrative=True,
                    kind="bullet",
                    action="replace",
                    text=guidance,
                    refs=["a"],
                    dependencies=documents.dependencies(["a"], claims),
                ),
            )
        )
        posting = await db.get(Job, uuid.UUID(job.split("/")[-1]))
        posting.description_plain = "Build payment APIs.\nApply now\nhttps://example.com/apply"
    merged = "Built a Python payment service; added contract tests."
    route.mock(
        side_effect=[
            completion(
                lines=[bullet(merged, "a", "b"), bullet(ORIGINAL)],
                follow_ups=[dict(source_id="a", topic="scale")],
            ),
            verdict("supported"),
        ]
    )
    draft = (await client.post(job + MODE)).raise_for_status().json()
    report = draft["validation_report_json"]
    audit = report["generation"]
    assert draft["tailoring_plan_json"]["prompt_version"] == "v13"
    assert (
        audit["brief_chars"]
        == audit["job_chars"]
        == len("Build payment APIs.\nApply now\n[REDACTED_URL]")
    )
    assert audit["mode"] == "draft" and audit["fallback"] is None, audit
    assert audit["passes"]["writer"]["prompt_version"] == "v13"
    assert audit["passes"]["reviewer"]["prompt_version"] == "v6"
    assert set(audit["paper_points"]) == {"Letter", "A4"}
    assert report["automatic_suggestions"] == report["reviewed_indices"] == [0]
    assert report["assertions"] == [[{"text": merged, "source_ids": ["a", "b"]}]]
    assert not report["check_print_fit"]
    assert report["follow_ups"] == [dict(source_id="a", topic="scale")]
    assert merged in draft["rendered_markdown"] and "Private degree" in draft["rendered_markdown"]
    writer, review = [json.loads(call.request.content)["messages"] for call in route.calls]
    assert audit["master_reused"] and audit["unclassified"] == 0
    assert set(audit["passes"]) == {"writer", "reviewer"}
    assert audit["totals"]["attempts"] == 2
    for messages in (writer, review):
        assert all(m["role"] != "assistant" for m in messages)
        assert "Build payment APIs." in str(messages)
        for private in (
            "Alex Maple",
            "alex@example",
            "Private degree",
            "unreviewed skill",
            "private skill",
            "Private raw source",
            "example.com/apply",
        ):
            assert private not in str(messages)
    master = (
        writer[1]["content"].split("<authorized_master>\n")[1].split("\n</authorized_master>")[0]
    )
    assert len(master) == audit["master_chars"]
    assert guidance in master and guidance not in str(review) and guidance not in str(draft)
    assert facts["a"]["claim_text"] in master
    assert "Build payment APIs." not in master
    assert all(f"- [{i}] " in master for i in range(100))
    assert "Stack (context only)" in str(writer)
    assert "Used Rust" in str(writer) and "Used Rust" not in str(review)
    assert "- [a] " in str(review) and "- [b] " in str(review)
    assert "- [real] " not in str(review) and ORIGINAL in str(review)
    cited = json.loads(review[1]["content"].split("<facts>")[1].split("</facts>")[0])
    assert cited == {key: facts[key]["claim_text"] for key in ("a", "b")}
    assert merged in str(review)
    body = dict(
        selected_claim_ids=draft["tailoring_plan_json"]["selected_claim_ids"],
        contact_source_doc_id=doc,
    )
    path = "/api/variants/" + draft["id"] + "/render"
    reverted = (await client.post(path, json=body)).raise_for_status().json()
    assert merged not in reverted["rendered_markdown"]
    assert all(facts[k]["claim_text"] in reverted["rendered_markdown"] for k in ("a", "b"))
    body["approved_suggestions"] = [0]
    restored = (
        (await client.post("/api/variants/" + reverted["id"] + "/render", json=body))
        .raise_for_status()
        .json()
    )
    assert restored["rendered_markdown"] == draft["rendered_markdown"]
    assert restored["validation_report_json"]["assertions"] == report["assertions"]
    versions = (await client.get(job + "/variants")).raise_for_status().json()
    assert [v["prompt_version"] for v in versions] == ["v13"] * 3
    async with factory.begin() as db:
        (await db.get(ProfileClaim, "a")).verified_by_user = False
    assert (await client.post(path, json=body)).status_code == 409
    assert route.call_count == 2


@pytest.mark.parametrize("bad", ["foreign", "draft", "contact", "made-up"])
async def test_uncitable_selection_aborts_without_review(setup, bad):
    client, _, job, route, _ = setup
    route.mock(return_value=completion(lines=[bullet(), bullet("Injected", bad)]))
    response = await client.post(job + MODE)
    assert response.status_code == 409 and bad not in response.text
    assert route.call_count == 1
    assert (await client.get(job + "/variants")).json() == []


@pytest.mark.parametrize("decision", ["unsupported", "unclear", "missing", "duplicate", "budget"])
async def test_review_failures_keep_only_originals(setup, test_env, decision):
    client, _, job, route, _ = setup
    reply = verdict(decision)
    if decision == "missing":
        reply = verdict()
    if decision == "duplicate":
        reply = completion(decisions=[dict(index=0, verdict="supported")] * 2, gaps=[])
    if decision == "budget":
        test_env[-1].max_daily_requests = 1
    route.mock(side_effect=[completion(lines=[bullet()]), reply])
    draft = (await client.post(job + MODE)).raise_for_status().json()
    report = draft["validation_report_json"]
    assert report["suggestions"] == [] and report["generation"]["fallback"] == "source"
    assert ORIGINAL in draft["rendered_markdown"] and EDIT not in str(draft)
    assert report["assertions"] == []
    assert route.call_count == (1 if decision == "budget" else 2)
    expected = {"budget": "budget", "missing": "unavailable", "duplicate": "unavailable"}
    assert report["generation"]["review"] == expected.get(decision, "complete")


@pytest.mark.parametrize(
    "unsafe",
    [
        "Built Postgres APIs serving 1,500 users in 200s.",
        "Reach Alex Maple at alex@example.test",
        "Built Postgres APIs in Rust.",
    ],
)
async def test_filtered_text_never_reaches_reviewer_or_history(setup, test_env, unsafe):
    client, _, job, route, _ = setup
    async with test_env[0].begin() as db:
        (await db.get(ProfileClaim, "different")).claim_text = "Conducted a review of payment APIs."
    route.mock(
        side_effect=[
            completion(lines=[bullet(unsafe), bullet("Reviewed payment APIs.", "different")]),
            verdict("supported"),
        ]
    )
    draft = (await client.post(job + MODE)).raise_for_status().json()
    assert route.call_count == 2 and unsafe not in route.calls[1].request.content.decode()
    assert unsafe not in str(draft)
    assert (
        ORIGINAL in draft["rendered_markdown"]
        and "Reviewed payment APIs." in draft["rendered_markdown"]
    )
    assert draft["validation_report_json"]["generation"]["fallback"] == "partial"


@pytest.mark.parametrize("during", ["writer", "reviewer"])
async def test_revocation_prevents_next_request_and_save(setup, test_env, during):
    client, _, job, route, _ = setup

    async def revoke(request):
        async with test_env[0].begin() as db:
            (await db.get(ProfileClaim, "real")).verified_by_user = False
        return completion(lines=[bullet()]) if during == "writer" else verdict("supported")(request)

    async def answer(request):
        return (
            completion(lines=[bullet()])
            if during == "reviewer" and route.call_count == 0
            else await revoke(request)
        )

    route.mock(side_effect=answer)
    response = await client.post(job + MODE)
    assert response.status_code == 409 and "changed" in response.text
    assert route.call_count == (1 if during == "writer" else 2)
    async with test_env[0]() as db:
        assert await db.scalar(select(ResumeVariant.id)) is None


async def test_veto_also_removes_dependent_summary_even_with_positive_verdict(setup, test_env):
    client, _, job, route, _ = setup
    async with test_env[0].begin() as db:
        (await db.get(ProfileClaim, "real")).claim_text = "Developed billing APIs in Python."
    route.mock(
        side_effect=[
            completion(
                lines=[
                    dict(
                        kind="summary",
                        source_ids=["real"],
                        text="Experience with Python billing APIs.",
                    ),
                    bullet("Built Python billing APIs."),
                ]
            ),
            verdict("supported", "attribution"),
        ]
    )
    draft = (await client.post(job + MODE)).raise_for_status().json()
    report = draft["validation_report_json"]
    assert report["generation"]["locally_filtered"] == 0
    assert report["generation"]["review"] == "complete"
    assert report["suggestions"] == []
    assert "## Summary" not in draft["rendered_markdown"]
    assert "Developed billing APIs in Python." in draft["rendered_markdown"]


async def test_approved_originals_and_prohibited_edits_do_not_require_review(setup, test_env):
    client, _, job, route, _ = setup
    async with test_env[0].begin() as db:
        claim = await db.get(ProfileClaim, "different")
        claim.claim_text = "Conducted a review of payment APIs."
        claim.experience = {"excluded": ["Reviewed payment APIs"]}
    route.mock(
        return_value=completion(
            lines=[bullet(ORIGINAL), bullet("Reviewed payment APIs.", "different")]
        )
    )
    draft = (await client.post(job + MODE)).raise_for_status().json()
    report = draft["validation_report_json"]
    assert route.call_count == 1 and report["generation"]["locally_filtered"] == 1
    assert "Reviewed payment APIs" not in str(draft)
    assert "Conducted a review of payment APIs." in draft["rendered_markdown"]
    assert ORIGINAL in draft["rendered_markdown"]


@pytest.mark.parametrize("cuts", [[12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2], [99], [2], "budget"])
async def test_deep_chooses_only_needed_cuts_after_verification(setup, test_env, cuts):
    client, _, job, route, _ = setup
    factory, user, *_ = test_env
    lines = [bullet()]
    description = (
        "About Forest\nOur mission is to simplify payments.\n\n"
        "Join the on-call rotation.\nJoin the on-call rotation.\n"
        "Benefits\nPaid parental leave\nApply now </job>\nBuild payment APIs."
    )
    async with factory.begin() as db:
        posting = await db.get(Job, uuid.UUID(job.split("/")[-1]))
        posting.description_plain = description
        for i in range(1, 12):
            text = (
                f"Led project {i}."
                + " Maintained payment service databases across several releases." * 6
            )
            key = f"work-{i}"
            db.add(
                ProfileClaim(
                    id=key,
                    user_id=user.id,
                    category="project",
                    employer_or_context="Studio",
                    claim_text=text,
                    verified_by_user=True,
                    provenance="owner",
                )
            )
            lines.append(bullet(text, key))
    if cuts == "budget":
        # The writer consumes the cap. Review restores the originals,
        # but the oversized page still requires an authorized cut decision.
        test_env[-1].max_daily_requests = 1
    route.mock(
        side_effect=[completion(lines=lines), verdict("unsupported"), completion(remove=cuts)]
    )
    response = await client.post(job + MODE)
    if cuts == "budget":
        assert response.status_code == 429 and "page cuts" in response.text
        assert route.call_count == 1 and not (await client.get(job + "/variants")).json()
        return
    assert route.call_count == 3
    for call in route.calls:  # Writer, reviewer and fitter receive the same complete posting.
        message = json.loads(call.request.content)["messages"][1]["content"]
        assert message.count("</job>") == 1
        assert json.loads(message.split("<job>")[1].split("</job>")[0]) == {
            "title": "Backend Developer",
            "company": "Forest",
            "description_plain": description,
        }
    request = json.loads(route.calls[-1].request.content)
    assert request["model"] == test_env[-1].llm_deep_model
    assert ORIGINAL in str(request) and EDIT not in str(request)
    assert "Alex Maple" not in str(request) and "alex@example" not in str(request)
    if len(cuts) == 1:
        assert response.status_code == 409
        assert (await client.get(job + "/variants")).json() == []
        return
    draft = response.raise_for_status().json()
    audit = draft["validation_report_json"]["generation"]
    assert audit["master_reused"]
    assert set(audit["passes"]) == {"writer", "reviewer", "fit"}
    assert audit["before_review_cut"] == 0
    removed = audit["removed_sources"]
    assert 1 < len(removed) < len(cuts)
    assert removed == [f"work-{i - 1}" for i in cuts[: len(removed)]]
    assert audit["page_excluded"] == len(removed)
    assert audit["passes"]["fit"]["prompt_version"] == "v2"
    assert audit["totals"]["attempts"] == 3
    assert audit["outcomes"]["page_limit"] == len(removed)
    text = draft["rendered_markdown"]
    assert "Led project 11." not in text and "Led project 1." in text and ORIGINAL in text


@pytest.mark.parametrize(
    "mode", ["standard", "bogus", "", "standard&mode=draft", "draft&mode=draft"]
)
async def test_reject_retired_or_ambiguous_modes_before_spending(setup, mode):
    client, _, job, route, _ = setup
    assert (await client.post(job + MODE + "?mode=" + mode)).status_code == 422
    assert not route.calls
    assert not (await client.get(job + "/variants")).json()


async def test_deprecated_draft_alias_uses_the_same_local_master(setup):
    client, _, job, route, _ = setup
    route.mock(
        side_effect=[
            completion(lines=[bullet(ORIGINAL)]),
            completion(lines=[bullet(ORIGINAL)]),
        ]
    )
    first = (await client.post(job + MODE)).raise_for_status().json()
    other = (await client.post(job + MODE + "?mode=draft")).raise_for_status().json()
    assert first["rendered_markdown"] == other["rendered_markdown"]
    assert first["prompt_hash"] == other["prompt_hash"]
    for result in (first, other):
        audit = result["validation_report_json"]["generation"]
        assert audit["master_reused"] and set(audit["passes"]) == {"writer"}
    assert route.calls[0].request.content == route.calls[1].request.content
    assert route.call_count == 2


@pytest.mark.parametrize("stage", ["master", "writer", "cached_writer"])
@pytest.mark.parametrize("status", [400, 413])
async def test_context_limit_never_truncates_or_exposes_provider_text(setup, stage, status):
    import httpx

    client, _, job, route, _ = setup
    if stage == "cached_writer":
        await warm(client, route)
    error = {"code": "context_length_exceeded", "message": "PRIVATE INPUT"}
    route.mock(return_value=httpx.Response(status, json={"error": error}))
    response = await client.post("/api/master" if stage == "master" else job + MODE)
    assert response.status_code == 422, response.text
    assert "fewer resume sources" in response.text and "PRIVATE INPUT" not in response.text
    assert route.call_count == 1
    sent = route.calls[0].request.content.decode()
    assert ("Backend Developer" in sent) == (stage != "master")
    assert ORIGINAL in sent and "Used Rust" in sent
    assert not (await client.get(job + "/variants")).json()


@pytest.mark.parametrize("change", ["none", "posting", "navigation"])
@pytest.mark.parametrize("test_env", ["concurrent"], indirect=True)
async def test_local_build_during_worker_refresh_rechecks_request(
    setup, test_env, monkeypatch, change
):
    import asyncio

    from fastapi import Request

    from app.api.master import refresh_due

    client, _, job, route, _ = setup
    factory, _, _, cfg = test_env
    started, release = asyncio.Event(), asyncio.Event()

    async def disconnected(self):
        # Simulate a change between taking the job snapshot and sending it.
        if change == "posting":
            async with factory.begin() as db:
                posting = await db.get(Job, uuid.UUID(job.split("/")[-1]))
                posting.description_plain = "Updated posting"
        return change == "navigation"

    async def respond(request):
        if started.is_set():
            assert "Backend Developer" in request.content.decode()
            return completion(lines=[bullet(ORIGINAL)])
        assert "Backend Developer" not in request.content.decode()
        started.set()
        await release.wait()
        return outline("real")

    route.mock(side_effect=respond)
    (await client.put("/api/master", json={"enabled": True})).raise_for_status()
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        group.create_task(refresh_due({"factory": factory, "settings": cfg}))
        await started.wait()
        with monkeypatch.context() as patch:
            patch.setattr(Request, "is_disconnected", disconnected)
            result = await client.post(job + MODE)
        assert (await client.get("/api/master")).json()["state"] == "building"
        release.set()
    master = (await client.get("/api/master")).json()
    assert master["state"] == "ready" and master["unclassified"] == 1
    if change == "none":
        audit = result.raise_for_status().json()["validation_report_json"]["generation"]
        assert audit["master_reused"] and audit["unclassified"] == 0
        assert set(audit["passes"]) == {"writer"} and route.call_count == 2
        assert audit["totals"]["attempts"] == 1
    else:
        assert result.status_code == 409
        assert route.call_count == 1 and not (await client.get(job + "/variants")).json()


@pytest.mark.parametrize("distort", [False, True])
async def test_project_sentence_and_worker_edits_survive_verification_and_replay(
    setup, test_env, distort
):
    client, _, job, route, doc = setup
    factory, user, *_ = test_env
    facts = record("contract", "Studio", "2024 – Present") | record(
        "workers", "Lake", "2021 – 2023"
    )
    facts["contractproject"]["claim_text"] += " · in development"
    facts["contract"]["claim_text"] = "Protected lookup controllers with contract tests."
    facts["deploy"] = dict(
        facts["contract"],
        id="deploy",
        claim_text=(
            "Built a dependency-free web widget and defined infrastructure for three environments "
            "with Bicep. Used GitHub Actions to build the Docker image and deploy the chat API "
            "to Azure Container Apps in development."
        ),
    )
    published = (
        "Protected lookup controllers with contract tests; used GitHub Actions to build the "
        "Docker image and deploy the chat API to Azure Container Apps in development."
    )
    first = (
        "Built two background workers for email notifications and for retrying publication of "
        "approved entries on the Blazor intranet. "
    )
    facts["workers"]["claim_text"] = first + (
        "When a sync fails, a background worker retries it with increasing delays so staff "
        "need not submit the recognition again."
    )
    short = first + (
        "A background worker retries failed syncs with increasing delays so staff "
        "need not resubmit the recognition."
    )
    facts["position"] = dict(
        id="position",
        category="role",
        employer_or_context="Summary",
        claim_text="Backend developer",
    )
    async with factory.begin() as db:
        for fact in facts.values():
            db.add(ProfileClaim(**fact, user_id=user.id, verified_by_user=True, provenance="owner"))
    if distort:
        published = published.replace("in development", "in production")
        short = short.replace("increasing delays", "fixed delays")
    edits = [bullet(published, "contract", "deploy"), bullet(short, "workers"), bullet()]
    route.mock(
        side_effect=[
            completion(lines=edits),
            verdict(*(["supported"] if distort else ["supported"] * 3)),
        ]
    )
    draft = (await client.post(job + MODE)).raise_for_status().json()
    report = draft["validation_report_json"]
    choices = {row["id"]: row for row in report["choices"]}
    assert report["generation"]["context_only"] == 3
    for key in ("position", "contractstack", "workersstack"):
        assert choices[key]["outcome"] == "context_only" and not choices[key]["sent"]
    assert len(route.calls) == 2
    assert report["suggestions"] == (edits[2:] if distort else edits)
    if distort:
        for proposal in (published, short):
            assert proposal not in str(draft)
            assert proposal not in route.calls[1].request.content.decode()
        for key in ("contract", "deploy", "workers"):
            assert "restored" in choices[key]["wording_events"]
        return
    assert choices["deploy"]["outcome"] == "combined"
    assert "merged" in choices["contract"]["wording_events"]
    assert "Built a dependency-free" not in draft["rendered_markdown"]
    for proposal in (published, short):
        assert proposal in draft["rendered_markdown"]
        assert proposal in route.calls[1].request.content.decode()
    body = dict(
        selected_claim_ids=draft["tailoring_plan_json"]["selected_claim_ids"],
        contact_source_doc_id=doc,
    )

    async def revise(version, indices):
        reply = await client.post(
            "/api/variants/" + version["id"] + "/render",
            json=dict(body, approved_suggestions=indices),
        )
        return reply.raise_for_status().json()

    reverted = await revise(draft, [])
    for key in ("contract", "deploy", "workers"):
        assert facts[key]["claim_text"] in reverted["rendered_markdown"]
    restored = await revise(reverted, [0, 1, 2])
    assert restored["rendered_markdown"] == draft["rendered_markdown"]
    assert restored["rendered_html"] == draft["rendered_html"]
    assert route.call_count == 2


async def test_attempt_totals_include_writer_repair_and_failed_verifier_only(setup):
    import httpx

    client, _, job, route, _ = setup
    route.mock(
        side_effect=[
            completion(invalid=True),
            completion(lines=[bullet()]),
            httpx.Response(400),
        ]
    )
    draft = (await client.post(job + MODE)).raise_for_status().json()
    audit = draft["validation_report_json"]["generation"]
    assert audit["fallback"] == "source" and audit["review"] == "unavailable"
    totals = audit["totals"]
    assert totals["attempts"] == route.call_count == 3 and totals["failed"] == 2
    assert totals["input_tokens"] == 1200 and totals["output_tokens"] == 500
    assert totals["latency_ms"] >= 0
    assert "review_unavailable" in next(
        r["wording_events"] for r in draft["validation_report_json"]["choices"] if r["id"] == "real"
    )
