"""Offline two-pass drafting, safety boundaries and immutable revisions."""

import json

import httpx
import pytest

from app.db.models import ProfileClaim
from app.llm.openai_compat import OpenAICompatClient
from app.llm.plan import failure
from app.resume.composition import admissible, assemble
from app.resume.writing import Suggestion
from tests.test_variants import ORIGINAL, completion
from tests.test_variants import setup as variant_setup

setup = variant_setup


def bullet(*keys, text):
    return dict(kind="bullet", source_ids=list(keys), text=text)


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
    route.mock(
        side_effect=[
            completion(
                selected_claim_ids=["one", "two"],
                composition=[
                    bullet("one", "two", text=merged),
                    dict(kind="summary", source_ids=["one"], text=intro),
                    bullet("foreign", text="New private fact"),
                ],
            ),
            completion(
                supported_indices=[0, 1, 55], promote_ids=["real", "foreign"], gaps=["operations"]
            ),
        ]
    )
    response = await client.post(job + "/tailor")
    assert response.status_code == 201, response.text
    draft = response.json()
    report = draft["validation_report_json"]
    assert report["reviewed_indices"] == [0, 1]
    assert report["generation"]["locally_filtered"] == 1
    assert report["generation"]["review_gaps"] == ["operations"]
    request = json.loads(route.calls[1].request.content)["messages"][1]["content"]
    assert merged in request and "New private fact" not in request
    preview = request.split("<provisional_page>")[1].split("</provisional_page>")[0]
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
    if mode == "budget":
        test_env[-1].max_daily_requests = 1
    route.mock(
        side_effect=[
            completion(
                selected_claim_ids=["real"],
                composition=[
                    bullet("real", text="Developed Postgres APIs serving 1,500 users in 200ms.")
                ],
            ),
            httpx.Response(503)
            if mode == "unavailable"
            else completion(supported_indices=[], promote_ids=[], gaps=[]),
        ]
    )
    result = (await client.post(job + "/tailor")).json()
    assert result["validation_report_json"]["generation"]["locally_filtered"] == 0
    assert result["validation_report_json"]["generation"]["review"] == mode
    assert ORIGINAL in result["rendered_markdown"]
    assert "Developed Postgres APIs" not in str(result)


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
    assert not admissible(Suggestion(**bullet("a", text=changed)), rows, [])


async def test_cross_project_merge_never_reaches_review(setup):
    client, _, job, route, _ = setup
    route.mock(
        side_effect=[
            completion(
                selected_claim_ids=["real", "different"],
                composition=[
                    bullet("real", "different", text="Built Rust APIs with Postgres."),
                    bullet("real", text="X" * 451),
                    dict(
                        kind="summary",
                        source_ids=["real", "different"],
                        text="Built Postgres APIs in Rust.",
                    ),
                ],
            ),
            completion(supported_indices=[0], promote_ids=[], gaps=["testing"]),
        ]
    )
    result = (await client.post(job + "/tailor")).json()
    report = result["validation_report_json"]["generation"]
    assert report["locally_filtered"] == report["composed"] == 3
    assert report["review_gaps"] == ["testing"]
    assert (
        "<composition>[]</composition>"
        in json.loads(route.calls[1].request.content)["messages"][1]["content"]
    )


async def test_reviewer_can_restore_unranked_highlight(setup, test_env):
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
    route.mock(
        side_effect=[
            completion(selected_claim_ids=["real"], composition=[]),
            completion(supported_indices=[], promote_ids=["tools"], gaps=[]),
        ]
    )
    draft = (await client.post(job + "/tailor")).json()
    assert "Reviewed generated code using Copilot" in draft["rendered_markdown"]
    assert draft["validation_report_json"]["generation"]["promoted"] == 1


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
        return completion(
            selected_claim_ids=[key], composition=[bullet(key, text="Built Python APIs")]
        )

    route.mock(side_effect=exclude)
    assert (await client.post(job + "/tailor")).status_code == 409
    assert route.call_count == 1


@pytest.mark.parametrize("status", [429, 503])
async def test_plan_review_failure_keeps_first_pass(setup, monkeypatch, status):
    client, _, job, route, _ = setup
    original = OpenAICompatClient.complete_structured

    async def review_failure(self, **kwargs):
        if kwargs["task_type"] == "review_resume":
            raise failure(status)
        return await original(self, **kwargs)

    monkeypatch.setattr(OpenAICompatClient, "complete_structured", review_failure)
    route.mock(
        return_value=completion(
            selected_claim_ids=["real"],
            composition=[
                bullet("real", text="Developed Postgres APIs serving 1,500 users in 200ms.")
            ],
        )
    )
    result = (await client.post(job + "/tailor")).json()
    assert ORIGINAL in result["rendered_markdown"]
    assert result["validation_report_json"]["generation"]["locally_filtered"] == 0
    assert result["validation_report_json"]["generation"]["review"] == (
        "budget" if status == 429 else "unavailable"
    )


def test_rewritten_matches_and_merged_priority():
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
    rows["c"]["promoted"] = True
    edits = [
        bullet("a", text="Built APIs"),
        bullet("b", "c", text="Built tools and tested Python APIs"),
    ]
    ids, _, fitted = assemble(
        ["c", "a", "b"], rows, edits, None, {}, {"required_skills": ["Python"]}, {}
    )
    assert ids == ["b", "c", "a"]
    assert fitted["b"]["promoted"] and fitted["b"]["matches"] == ["Python"]
    assert not fitted["a"]["matches"]
    rows["a"]["originals"][0]["claim_text"] = "Helped build APIs"
    rows["b"]["originals"][0]["claim_text"] = "Helped test clients"
    assert not admissible(
        Suggestion(**bullet("a", "b", text="Helped test clients and built APIs.")), rows, []
    )


def test_temporary_roles_do_not_consume_history_slots():
    from app.resume.assembly import fit

    def entry(key, title, text):
        return dict(
            id=key,
            group=key,
            supports=[key],
            originals=[
                dict(
                    id=key,
                    kind="bullet",
                    category="role",
                    claim_text=text,
                    employer_or_context=title,
                    date_range="2020",
                    parent_id=None,
                )
            ],
        )

    rows = {
        "current": entry("current", "Developer", "Built APIs"),
        "early": entry("early", "Summer Student", "Helped with reports"),
        "other": entry("other", "Intern", "Updated forms"),
        "prior": entry("prior", "Analyst", "Built Python pipelines"),
    }
    rows["prior"]["matches"] = ["Python"]
    assert "prior" in fit(["current", "early", "other"], rows)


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
    route.mock(
        side_effect=[
            completion(
                selected_claim_ids=["real"],
                composition=[dict(kind=kind, source_ids=["real"], text=proposal)],
            ),
            completion(supported_indices=[0], promote_ids=[], gaps=[]),
        ]
    )
    draft = (await client.post(job + "/tailor")).json()
    report = draft["validation_report_json"]
    assert report["generation"]["locally_filtered"] == 1
    assert not report["suggestions"]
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
async def test_condensation_is_opt_in(setup, test_env, source, shorter):
    client, _, job, route, _ = setup
    async with test_env[0]() as db:
        claim = await db.get(ProfileClaim, "real")
        claim.claim_text = source
        await db.commit()
    excerpt = bullet("real", text=shorter)
    route.mock(
        side_effect=[
            completion(selected_claim_ids=["real"], composition=[excerpt]),
            completion(supported_indices=[0], promote_ids=[], gaps=[]),
        ]
    )
    draft = (await client.post(job + "/tailor")).json()
    report = draft["validation_report_json"]
    assert report["suggestions"] == [excerpt] and report["rejected_suggestions"] == 0
    assert not report["automatic_suggestions"] and source in draft["rendered_markdown"]
    saved = await client.post(
        "/api/variants/" + draft["id"] + "/render",
        json=dict(selected_claim_ids=["real"], approved_suggestions=[0]),
    )
    assert excerpt["text"] in saved.json()["rendered_markdown"]
    assert route.call_count == 2
