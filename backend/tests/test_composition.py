"""Offline two-pass drafting, safety boundaries and immutable revisions."""

import json

import httpx
import pytest

from app.db.models import ProfileClaim
from app.llm.openai_compat import OpenAICompatClient
from app.llm.plan import failure
from app.resume.composition import admissible
from app.resume.writing import Suggestion
from tests.test_drafting import EDIT, bullet, outline, verdict, warm
from tests.test_variants import ORIGINAL, completion
from tests.test_variants import setup as variant_setup

setup = variant_setup


async def test_two_pass_resume_and_reversible_merge(setup, test_env):
    client, _, job, route, _ = setup
    factory, user, *_ = test_env
    async with factory() as db:
        db.add(
            ProfileClaim(
                id="role",
                user_id=user.id,
                provenance="owner",
                category="role",
                kind="heading",
                employer_or_context="Portal",
                claim_text="Software Developer · Toronto",
                verified_by_user=True,
            )
        )
        await db.flush()
        for key, text in [
            ("one", "Developed APIs in Python"),
            ("two", "Implemented automated tests for APIs"),
        ]:
            db.add(
                ProfileClaim(
                    id=key,
                    user_id=user.id,
                    provenance="owner",
                    category="role",
                    kind="bullet",
                    parent_id="role",
                    employer_or_context="Portal",
                    claim_text=text,
                    verified_by_user=True,
                )
            )
        await db.commit()
    merged = "Built Python APIs and implemented automated tests for APIs."
    intro = "Software developer focused on Python APIs."
    await warm(client, route)
    route.mock(
        side_effect=[
            completion(
                lines=[
                    bullet(merged, "one", "two"),
                    dict(kind="summary", source_ids=["one"], text=intro),
                    bullet("New private fact"),
                ],
            ),
            completion(
                decisions=[dict(index=i, verdict="supported") for i in (1, 0)],
                gaps=["operations"],
            ),
        ]
    )
    response = await client.post(job + "/tailor")
    assert response.status_code == 201, response.text
    draft = response.json()
    report = draft["validation_report_json"]
    assert report["reviewed_indices"] == report["automatic_suggestions"] == [0, 1]
    assert report["generation"]["fallback"] == "partial"
    assert "New private fact" not in str(draft)
    assert report["generation"]["locally_filtered"] == 1
    assert report["generation"]["review_gaps"] == ["operations"]
    request = json.loads(route.calls[1].request.content)["messages"][1]["content"]
    assert merged in request and "New private fact" not in request
    preview = request.split("<candidate_page>")[1].split("</candidate_page>")[0]
    assert merged in preview and intro in preview and "Implemented automated" not in preview
    assert "Alex Maple" not in request and "alex@example.test" not in request
    ids = draft["tailoring_plan_json"]["selected_claim_ids"]
    assert set(ids) == {"one", "two", "real"}
    for key in ("rendered_html", "rendered_markdown"):
        assert merged in draft[key] and intro in draft[key] and ORIGINAL in draft[key]
        assert "Implemented automated" not in draft[key]
    path = "/api/variants/" + draft["id"] + "/render"
    reverted = (await client.post(path, json=dict(selected_claim_ids=ids))).json()
    assert merged not in reverted["rendered_markdown"]
    assert "Implemented automated" in reverted["rendered_markdown"]
    assert "Developed APIs in Python" in reverted["rendered_markdown"]
    partial = await client.post(
        path, json=dict(selected_claim_ids=["one"], approved_suggestions=[0])
    )
    assert partial.status_code == 409
    restored = await client.post(
        "/api/variants/" + reverted["id"] + "/render",
        json=dict(selected_claim_ids=ids, approved_suggestions=[0]),
    )
    assert merged in restored.json()["rendered_markdown"]
    assert route.call_count == 2


@pytest.mark.parametrize("mode", ["budget", "unavailable", "complete"])
async def test_review_failures_or_rejections_keep_originals(setup, test_env, mode):
    client, _, job, route, _ = setup
    await warm(client, route)
    if mode == "budget":
        test_env[-1].max_daily_requests = 2
    route.mock(
        side_effect=[
            completion(lines=[bullet()]),
            httpx.Response(503) if mode == "unavailable" else verdict("unsupported"),
        ]
    )
    result = (await client.post(job + "/tailor")).raise_for_status().json()
    assert route.call_count == (1 if mode == "budget" else 2)
    assert result["validation_report_json"]["generation"]["fallback"] == "source"
    assert not result["validation_report_json"]["suggestions"]
    assert result["validation_report_json"]["generation"]["locally_filtered"] == 0
    assert result["validation_report_json"]["generation"]["review"] == mode
    assert ORIGINAL in result["rendered_markdown"]
    assert EDIT not in str(result)


@pytest.mark.parametrize(
    "source, changed",
    [
        ("Helped build APIs", "Built APIs"),
        ("Evaluated APIs", "Designed and deployed software."),
        ("Co-authored APIs", "Authored APIs."),
        ("Reduced latency by 40 ms", "Reduced latency by 40 %."),
        ("Reduced latency from 400 ms to 120 ms", "Reduced latency from 120 ms to 400 ms"),
        ("Migrated data from Oracle to PostgreSQL", "Migrated data from PostgreSQL to Oracle"),
        ("Co-designed APIs", "Designed APIs"),
        ("Built APIs for 40 users", "Built APIs for 400 users"),
        ("Built APIs for 40 users across teams", "Built APIs for 40 teams"),
        ("Built APIs for 40+ users", "Built APIs for 40 users"),
        ("Designed APIs", "Built Django APIs"),
        ("Planned production deployment", "Deployed to production"),
        ("Built APIs", "Built production APIs"),
        ("Supported application development", "Developed applications"),
    ],
)
def test_local_rejection_before_review(source, changed):
    rows = {
        "a": {
            "group": "portal",
            "originals": [
                dict(
                    category="project",
                    kind="bullet",
                    employer_or_context="Portal",
                    claim_text=source,
                )
            ],
        }
    }
    assert not admissible(Suggestion(**bullet(changed, "a")), rows, [])


async def test_cross_project_merge_never_reaches_review(setup):
    client, _, job, route, _ = setup
    await warm(client, route)
    merged = "Developed Postgres APIs serving 1,500 users in 200ms; used Rust."
    intro = "Experience with Postgres APIs in Rust."
    route.mock(
        return_value=completion(
            lines=[
                bullet(merged, "real", "different"),
                dict(kind="summary", source_ids=["real", "different"], text=intro),
            ],
        )
    )
    result = (await client.post(job + "/tailor")).raise_for_status().json()
    report = result["validation_report_json"]["generation"]
    assert report["locally_filtered"] == report["composed"] == 2
    assert route.call_count == 1 and "reviewer" not in report["passes"]
    assert merged not in str(result) and intro not in str(result)
    for field in ("rendered_markdown", "rendered_html"):
        assert ORIGINAL in result[field] and "Used Rust" in result[field]


@pytest.mark.parametrize("lines", [[bullet("X" * 451)], [bullet(), bullet(ORIGINAL)]])
async def test_invalid_lines_fail_after_writer_repair_without_saving(setup, lines):
    client, _, job, route, _ = setup
    await warm(client, route)
    route.mock(return_value=completion(lines=lines))
    response = await client.post(job + "/tailor")
    assert response.status_code == 502
    assert route.call_count == 2
    repair = json.loads(route.calls[1].request.content)["messages"]
    assert repair[-2]["role"] == "assistant" and "schema validation" in repair[-1]["content"]
    assert (await client.get(job + "/variants")).raise_for_status().json() == []


@pytest.mark.parametrize("selected", [True, False])
async def test_writer_controls_highlights_without_reviewer_promotion(setup, test_env, selected):
    client, _, job, route, _ = setup
    factory, user, *_ = test_env
    async with factory() as db:
        db.add(
            ProfileClaim(
                id="tools",
                user_id=user.id,
                provenance="owner",
                category="role",
                employer_or_context="Key Achievements",
                claim_text="Reviewed generated code using Copilot",
                verified_by_user=True,
            )
        )
        await db.commit()
    highlight = "Reviewed generated code using Copilot"
    lines = [bullet()]
    if selected:
        lines.append(bullet(highlight, "tools"))
    route.mock(side_effect=[outline("tools"), completion(lines=lines), verdict("supported")])
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    assert route.call_count == 3
    assert highlight in route.calls[1].request.content.decode()
    assert (highlight in route.calls[2].request.content.decode()) == selected
    assert (highlight in draft["rendered_markdown"]) == selected
    assert ("tools" in draft["tailoring_plan_json"]["selected_claim_ids"]) == selected


async def test_recheck_ineligible_anchor_before_review(setup):
    client, _, job, route, _ = setup
    anchor = "/api/claims/contact"
    answer = await client.put(
        anchor + "/answers",
        json=dict(topic="methods", state="answered", use="resume", facts=["Developed Python APIs"]),
    )
    key = answer.json()[1]["id"]

    async def exclude(request):
        saved = await client.put(
            anchor + "/permissions", json=dict(use="resume", excluded=["Built Python APIs"])
        )
        assert saved.status_code == 200
        return completion(lines=[bullet("Built Python APIs", key)])

    await warm(client, route)
    route.mock(side_effect=exclude)
    assert (await client.post(job + "/tailor")).status_code == 409
    assert route.call_count == 1
    assert (await client.get(job + "/variants")).raise_for_status().json() == []


@pytest.mark.parametrize("status", [429, 503])
async def test_plan_review_failure_keeps_first_pass(setup, monkeypatch, status):
    client, _, job, route, _ = setup
    original = OpenAICompatClient.complete_structured

    async def review_failure(self, **kwargs):
        if kwargs["task_type"] == "review_resume":
            raise failure(status)
        return await original(self, **kwargs)

    await warm(client, route)
    monkeypatch.setattr(OpenAICompatClient, "complete_structured", review_failure)
    route.mock(return_value=completion(lines=[bullet()]))
    result = (await client.post(job + "/tailor")).raise_for_status().json()
    assert route.call_count == 1 and EDIT not in str(result)
    assert ORIGINAL in result["rendered_markdown"]
    assert result["validation_report_json"]["generation"]["locally_filtered"] == 0
    assert result["validation_report_json"]["generation"]["review"] == (
        "budget" if status == 429 else "unavailable"
    )


def test_coverage_uses_rewritten_and_merged_text():
    def row(key, text):
        return dict(
            id=key,
            group="team",
            supports=["team"],
            originals=[
                dict(
                    id=key,
                    claim_text=text,
                    kind="bullet",
                    category="role",
                    employer_or_context="Team",
                    date_range=None,
                    parent_id=None,
                )
            ],
            matches=["Python"],
        )

    rows = {
        "a": row("a", "Built Python APIs"),
        "b": row("b", "Built tools"),
        "c": row("c", "Tested Python APIs"),
    }
    from app.resume.assembly import gap_flags
    from app.resume.draft_layout import Page

    edits = [
        bullet("Built APIs", "a"),
        bullet("Built tools and tested Python APIs", "b", "c"),
    ]
    page = Page(["a", "b", "c"], rows, edits, None)
    requirements = {"required_skills": ["Python"]}
    assert gap_flags(requirements, {}, rows, [page.display["a"]], None) == [
        "Required · not shown · Python"
    ]
    assert not gap_flags(requirements, {}, rows, list(page.display.values()), None)
    rows["a"]["originals"][0]["claim_text"] = "Helped build APIs"
    rows["b"]["originals"][0]["claim_text"] = "Helped test clients"
    assert not admissible(
        Suggestion(**bullet("Helped test clients and built APIs.", "a", "b")), rows, []
    )


@pytest.mark.parametrize(
    "kind,source,proposal",
    [
        ("bullet", "Built a dashboard and maintained payment APIs.", "Built payment APIs."),
        ("summary", "Used Python for reporting.", "Software developer focused on Python."),
        ("bullet", "Reduced downtime by 0 hours.", "Reduced downtime."),
        (
            "bullet",
            "The team launched the platform while I documented it.",
            "Launched the platform.",
        ),
    ],
)
async def test_unsafe_prose_cannot_reach_download_even_with_positive_review(
    setup, test_env, kind, source, proposal
):
    client, _, job, route, _ = setup
    async with test_env[0]() as db:
        claim = await db.get(ProfileClaim, "real")
        claim.claim_text = source
        claim.employer_or_context = "Reporting Analyst"
        await db.commit()
    await warm(client, route)
    unsafe = dict(kind=kind, source_ids=["real"], text=proposal)
    safe = bullet("Used Rust.", "different")
    lines = [unsafe, safe]
    if kind == "summary":
        lines.append(bullet(source))
    route.mock(side_effect=[completion(lines=lines), verdict("supported")])
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    report = draft["validation_report_json"]
    assert report["generation"]["locally_filtered"] == 1
    assert report["suggestions"] == [safe] and report["reviewed_indices"] == [0]
    assert proposal not in str(draft)
    assert proposal not in json.loads(route.calls[1].request.content)["messages"][1]["content"]
    for field in ("rendered_markdown", "rendered_html"):
        assert source in draft[field] and proposal not in draft[field]


@pytest.mark.parametrize(
    "source,shorter",
    [
        ("Built a dashboard and maintained payment APIs.", "Built a dashboard."),
        (
            "Managed SQL Server administration: scripts, deployments, migrations, and tuning.",
            "Managed SQL Server deployments, migrations, and tuning.",
        ),
    ],
)
@pytest.mark.parametrize("decision", ["supported", "unsupported"])
async def test_condensation_requires_verification_and_replays(
    setup, test_env, source, shorter, decision
):
    client, _, job, route, _ = setup
    async with test_env[0]() as db:
        claim = await db.get(ProfileClaim, "real")
        claim.claim_text = source
        await db.commit()
    await warm(client, route)
    excerpt = bullet(shorter)
    route.mock(side_effect=[completion(lines=[excerpt]), verdict(decision)])
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    report = draft["validation_report_json"]
    path = "/api/variants/" + draft["id"] + "/render"
    body = dict(selected_claim_ids=["real"])
    if decision == "supported":
        assert report["suggestions"] == [excerpt] and report["rejected_suggestions"] == 0
        assert report["automatic_suggestions"] == report["reviewed_indices"] == [0]
        assert shorter in draft["rendered_markdown"] and source not in draft["rendered_markdown"]
        reverted = (await client.post(path, json=body)).raise_for_status().json()
        assert (
            source in reverted["rendered_markdown"] and shorter not in reverted["rendered_markdown"]
        )
        path = "/api/variants/" + reverted["id"] + "/render"
    else:
        assert report["suggestions"] == [] and report["rejected_suggestions"] == 1
        assert source in draft["rendered_markdown"] and shorter not in str(draft)
    saved = await client.post(path, json=dict(body, approved_suggestions=[0]))
    if decision == "supported":
        assert shorter in saved.raise_for_status().json()["rendered_markdown"]
    else:
        assert saved.status_code == 409
    assert route.call_count == 2
