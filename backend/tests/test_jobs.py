"""Offline manual intake and explainable ranking examples."""

import asyncio
import json
from datetime import date, timedelta

import httpx
import pytest
import respx
from sqlalchemy import select

from app.db.models import LlmRun
from app.jobs.schemas import Facts, ManualJob
from app.jobs.scoring import contains, hard_rules
from app.prompts.loader import load_prompt
from app.resume.schemas import ProfilePreferencesSchema
from tests.conftest import _make_client_for_user

POST = "/api/jobs/manual"
BASE = {"company": "Lake Labs", "title": "Developer", "description": "Build data services."}


def completion(**facts):
    data = {"required_skills": [], "preferred_skills": [], "role_family": None, **facts}
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(data)}}],
            "usage": {"prompt_tokens": 300, "completion_tokens": 85},
        },
    )


async def test_saved_jobs_break_required_ties_by_preferred_then_preferences(test_env):
    factory, alice, _, settings = test_env
    async with _make_client_for_user(factory, alice, settings) as client, respx.mock() as router:
        await client.put("/api/profile", json={"preferences": {"desired_seniority": ["senior"]}})
        claim = await client.post(
            "/api/claims",
            json={
                "claim_text": "Python SQL",
                "category": "skill",
                "employer_or_context": "Tools",
                "verified_by_user": True,
            },
        )
        assert claim.is_success
        router.post(f"{settings.llm_base_url}/chat/completions").mock(
            side_effect=[
                completion(required_skills=["Python"], preferred_skills=[skill], seniority=level)
                for skill, level in [("Go", "senior"), ("SQL", "junior"), ("SQL", "senior")]
            ]
            + [completion(preferred_skills=["SQL"])]
        )
        for title in ["A", "B", "C", "D"]:
            response = await client.post(POST, json=dict(BASE, title=title))
            assert response.status_code == 201, response.text
        jobs = (await client.get("/api/jobs")).json()
        assert [job["title"] for job in jobs] == ["C", "B", "A", "D"]
        assert [job["score"]["final_score"] for job in jobs] == [100, 100, 100, None]


async def test_ontario_rankings(test_env):
    factory, alice, bob, settings = test_env
    async with (
        _make_client_for_user(factory, alice, settings) as client,
        _make_client_for_user(factory, bob, settings) as other,
        respx.mock() as router,
    ):
        endpoint = router.post(f"{settings.llm_base_url}/chat/completions").mock(
            side_effect=[
                completion(
                    location="Waterloo, ON",
                    required_skills=["Java", "Rust"],
                    role_family="Embedded Engineer",
                ),
                completion(
                    location="Ottawa, Ontario",
                    required_skills=["Python", "Go"],
                    role_family="Backend Software Engineer",
                    work_mode="hybrid",
                ),
                completion(
                    location="Toronto, ON",
                    required_skills=["Python", "PostgreSQL", "PG"],
                    preferred_skills=["React"],
                    role_family="Full Stack Developer",
                    seniority="intermediate",
                    work_mode="hybrid",
                    canada_eligible=True,
                    salary_max=130000,
                    salary_currency="CAD",
                    salary_period="year",
                ),
            ]
        )
        await client.get("/api/profile")
        result = await client.put(
            "/api/profile",
            json={
                "preferences": {
                    "target_roles": ["Full-Stack Developer"],
                    "target_locations": ["Ontario"],
                    "max_seniority": "senior",
                    "min_salary_cad": 110000,
                    "notes": "private-notes",
                },
                "expanded_roles": {"adjacent": ["Backend Developer"]},
                "skill_aliases": {"Postgres": ["PostgreSQL", "PG"]},
            },
        )
        assert result.json()["version"] == 2
        for who, text, verified in [
            (other, "Java", True),
            (client, "Rust", False),
            (client, "Python Postgres React JavaScript private-claim", True),
        ]:
            claim = await who.post(
                "/api/claims",
                json={
                    "claim_text": text,
                    "category": "skill",
                    "employer_or_context": "local",
                    "verified_by_user": verified,
                },
            )
        evidence = claim.json()["id"]
        jobs = []
        for city, role, text in [
            ("Waterloo", "Embedded", "Java and Rust"),
            ("Ottawa", "Backend", "Hybrid Python and Go"),
            (
                "Toronto",
                "Full-Stack",
                "Intermediate hybrid Python and PostgreSQL, React preferred. "
                "Open across Canada. Up to CAD 130000.",
            ),
        ]:
            body = dict(
                BASE,
                title=f"<b>{role}</b>",
                url=f"https://board.example/{city}?utm_medium=x",
                description=f"<p>{city}, ON</p><script>hidden()</script>{text}",
            )
            result = await client.post(POST, json=body)
            assert result.status_code == 201, result.text
            jobs.append(result.json())
        weak, adjacent, strong = jobs
        assert weak["score"]["breakdown_json"]["required"]["gaps"] == ["Java", "Rust"]
        assert adjacent["score"]["breakdown_json"]["role"] == "adjacent"
        assert "canada_eligible" in adjacent["score"]["breakdown_json"]["unknowns"]
        assert strong["score"]["profile_version"] == 2
        assert strong["score"]["final_score"] == 100
        parts = strong["score"]["breakdown_json"]
        assert parts["points"] == {
            "alignment": 20,
            "required": 46.67,
            "preferred": 20,
            "practical": 13.33,
        }
        assert parts["required"]["matches"] == {"Python": [evidence], "PostgreSQL": [evidence]}
        assert strong["title"] == "Full-Stack" and "<" not in strong["description_plain"]
        assert weak["score"]["final_score"] < adjacent["score"]["final_score"] < 100
        repeated = await client.post(
            POST, json=dict(body, url="https://board.example/Toronto/#more")
        )
        assert repeated.status_code == 200 and repeated.json()["id"] == strong["id"]
        ranked = (await client.get("/api/jobs")).json()
        assert [j["id"] for j in ranked] == [j["id"] for j in reversed(jobs)]
        assert "description_plain" not in ranked[0]
        path = "/api/jobs/" + strong["id"]
        assert (await client.get(path)).json()["score"]["final_score"] == 100
        assert (await other.get(path)).status_code == 404
        assert (await other.get("/api/jobs")).json() == []
        assert endpoint.call_count == 3
        for call in endpoint.calls:
            payload = json.loads(call.request.content)
            assert payload["model"] == settings.llm_fast_model
            messages = payload["messages"]
            assert "<job>" in messages[1]["content"]
            for private in (
                "private-notes",
                "private-claim",
                "board.example",
                "hidden()",
                "alice@",
            ):
                assert private not in str(messages)
        async with factory() as db:
            runs = (await db.scalars(select(LlmRun))).all()
            assert len(runs) == 3
            assert all(r.prompt_hash == load_prompt("extract_jd", "v4").prompt_hash for r in runs)


async def test_filters_duplicates_and_unknowns(test_env):
    factory, user, _, settings = test_env
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        await client.put(
            "/api/profile",
            json={
                "preferences": {
                    "blocked_companies": ["Lake Labs"],
                    "dealbreakers": ["unpaid overtime"],
                }
            },
        )
        for change in [
            {"description": "<script>only</script>"},
            {"url": "javascript:foo()"},
            {"company": "  "},
            {"url": "https://user:pw@example.test"},
        ]:
            assert (await client.post(POST, json=BASE | change)).status_code == 422
        blocked = await client.post(POST, json=dict(BASE, description="Requires unpaid overtime"))
        score = blocked.json()["score"]
        assert score["breakdown_json"]["filter_reasons"] == ["blocked_company", "blocked_term"]
        assert score["final_score"] is None
        assert not router.calls
        endpoint = router.post(f"{settings.llm_base_url}/chat/completions").mock(
            side_effect=[completion(canada_eligible=False), completion()]
        )
        rejected = await client.post(POST, json=dict(BASE, company="US only"))
        assert rejected.json()["score"]["filter_reason"] == "canada_ineligible"
        results = await asyncio.gather(
            *(client.post(POST, json=dict(BASE, company="New")) for _ in range(2))
        )
        assert sorted(r.status_code for r in results) == [200, 201]
        assert results[0].json()["id"] == results[1].json()["id"]
        assert endpoint.call_count == 2
        ranked = (await client.get("/api/jobs")).json()
        assert len(ranked) == 3 and ranked[0]["company"] == "New"
        assert ranked[0]["score"]["passed_hard_rules"]


async def test_invalid_extraction_and_budget_leave_no_partial_jobs(test_env):
    factory, user, _, settings = test_env
    settings.max_daily_requests = 2
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        endpoint = router.post(f"{settings.llm_base_url}/chat/completions").mock(
            return_value=completion(final_score=100)
        )
        assert (await client.post(POST, json=BASE)).status_code == 502
        assert (await client.post(POST, json=BASE)).status_code == 429
        assert endpoint.call_count == 2
        assert (await client.get("/api/jobs")).json() == []


@pytest.mark.parametrize(
    "values,reason",
    [
        ({}, None),
        ({"seniority": "junior"}, "below_min_seniority"),
        ({"seniority": "lead"}, "above_max_seniority"),
        ({"location": "Vancouver, BC", "work_mode": "hybrid"}, "location_conflict"),
        ({"location": "Ontario", "work_mode": "hybrid"}, None),
        ({"location": "Vancouver, BC", "work_mode": "remote", "canada_eligible": True}, None),
        ({"work_mode": "onsite"}, "work_mode_conflict"),
        ({"posted_at": date.today() - timedelta(days=31)}, "stale"),
        ({"posted_at": date.today() - timedelta(days=30)}, None),
    ],
)
def test_gate(values, reason):
    prefs = ProfilePreferencesSchema(
        target_locations=["Toronto, ON"], min_seniority="intermediate", max_seniority="senior"
    )
    assert hard_rules(ManualJob(**BASE), Facts(**values), prefs, date.today()) == (
        [reason] if reason else []
    )


def test_skill_boundaries():
    assert not contains("JavaScript", "Java")
    assert not contains("C++", "C")
    assert contains("C#, .NET, C++", "C++")


async def test_reference_scope_and_manual_preflight(test_env):
    factory, alice, bob, settings = test_env
    body = dict(
        BASE,
        url="https://example.test/jobs?id=17",
        canada_eligible=False,
        description="&lt;script&gt;ignored&lt;/script&gt;<p>Build APIs</p>",
    )
    async with (
        _make_client_for_user(factory, alice, settings) as client,
        _make_client_for_user(factory, bob, settings) as other,
        respx.mock() as router,
    ):
        invalid = await client.put(
            "/api/profile",
            json={"preferences": {"min_seniority": "lead", "max_seniority": "junior"}},
        )
        assert invalid.status_code == 422
        first = (await client.post(POST, json=body)).json()
        second = (await other.post(POST, json=body)).json()
        assert first["description_plain"] == "Build APIs"
        assert first["id"] != second["id"]
        assert first["score"]["filter_reason"] == "canada_ineligible"
        distinct = await client.post(POST, json=dict(body, url="https://example.test/jobs?id=18"))
        assert distinct.status_code == 201
        assert not router.calls


async def test_manual_confirmation_and_new_extracted_conflict(test_env):
    from app.jobs.criteria import SOFTWARE

    factory, alice, bob, settings = test_env
    async with (
        _make_client_for_user(factory, alice, settings) as client,
        _make_client_for_user(factory, bob, settings) as other,
        respx.mock() as router,
    ):
        endpoint = router.post(f"{settings.llm_base_url}/chat/completions").mock(
            return_value=completion(canada_eligible=False, required_skills=["C#"])
        )
        prefs = {"preferences": {"criteria": SOFTWARE.model_dump()}}
        for account in (client, other):
            assert (await account.put("/api/profile", json=prefs)).is_success
        posting = dict(BASE, title="Senior Developer", location="Toronto", description="C#")
        first = (await client.post(POST, json=posting)).json()
        assert first["stage"] == "preflight"
        assert "level_excluded" in first["warnings"]
        accepted = dict(posting, confirmation=first["confirmation"])
        assert (await other.post(POST, json=accepted)).status_code == 409
        assert (await client.post(POST, json=dict(accepted, description="SQL"))).status_code == 409
        assert (await client.put("/api/profile", json=prefs)).is_success
        assert (await client.post(POST, json=accepted)).status_code == 409
        assert not endpoint.called
        assert not (await client.get("/api/jobs")).json()
        accepted["confirmation"] = (await client.post(POST, json=posting)).json()["confirmation"]
        second = (await client.post(POST, json=accepted)).json()
        assert second["stage"] == "extracted"
        assert "canada_ineligible" in second["warnings"]
        assert not (await client.get("/api/jobs")).json()
        saved = await client.post(POST, json=dict(posting, confirmation=second["confirmation"]))
        assert saved.status_code == 201
        score = saved.json()["score"]
        assert score["passed_hard_rules"] and score["final_score"] is not None
        assert score["breakdown_json"]["preflight"] == {
            "original_reasons": second["warnings"],
            "acknowledged": second["warnings"],
            "outcome": "overridden",
        }
        assert (await client.post(POST, json=posting)).json() == saved.json()
        assert endpoint.call_count == 1


async def test_application_archive_and_reversible_feedback(test_env):
    from app.db.models import Listing
    from app.jobs.discovery import store_board
    from app.jobs.ranking import rank
    from app.jobs.sources import CATALOG

    factory, alice, bob, settings = test_env
    async with (
        _make_client_for_user(factory, alice, settings) as client,
        _make_client_for_user(factory, bob, settings) as other,
        respx.mock() as router,
    ):
        probe = router.post(f"{settings.llm_base_url}/chat/completions").mock(
            return_value=completion()
        )
        result = (await client.post(POST, json=BASE)).json()
        assert result["application_state"] == "in_progress"
        path = "/api/jobs/" + result["id"]
        update = path + "/application"
        assert (await other.put(update, json={"state": "completed"})).status_code == 404
        assert (await client.put(update, json={"state": "invalid"})).status_code == 422
        assert (await client.put(update, json={"state": "completed"})).is_success
        assert (await client.get("/api/jobs")).json()[0]["application_state"] == "completed"

        async with factory.begin() as db:
            await store_board(
                db,
                alice.id,
                CATALOG[0],
                {
                    "1": ManualJob(**(BASE | {"company": "Elsewhere"})),
                    "2": ManualJob(**(BASE | {"company": "Another", "title": "Analyst"})),
                },
            )

        async def estimates():
            await rank(factory, alice.id)
            async with factory() as db:
                return {r.external_id: r for r in await db.scalars(select(Listing))}

        before = await estimates()
        feedback = {"note": "private explanation", "lower": "title"}
        assert (
            await client.put(update, json={"state": "dismissed", "dismissal": feedback})
        ).is_success
        dismissed = (await client.get(path)).json()
        assert dismissed["dismissal"] == feedback and dismissed["score"] == result["score"]
        lowered = await estimates()
        assert lowered["1"].fit == before["1"].fit - 10
        assert lowered["2"].fit == before["2"].fit
        assert "private explanation" not in str(lowered["1"].fit_detail)
        reopened = await client.put(update, json={"state": "in_progress"})
        assert reopened.json()["dismissal"] is None
        assert (await estimates())["1"].fit == before["1"].fit
        review = "/api/sources/listings/" + str(before["2"].id) + "/review"
        assert (
            await client.put(review, json={"state": "dismissed", "dismissal": feedback})
        ).is_success
        assert (await client.get("/api/sources/listings?view=dismissed")).json()["items"][0][
            "dismissal"
        ] == feedback
        assert (await other.get("/api/sources/listings?view=dismissed")).json()["total"] == 0
        assert probe.call_count == 1


async def test_optional_duties_are_grounded_in_one_call_without_changing_score(test_env):
    factory, user, _, settings = test_env
    good = [
        {"quote": "Build data services", "priority": "required"},
        {"quote": "Review indexes", "priority": "required"},
    ]
    bad = [
        {"quote": "Invented private text", "priority": "required"},
        {"quote": "Review indexes", "priority": "unknown"},
        {"quote": "Build data services", "priority": "required", "claim": "irrelevant"},
        {"quote": "x" * 241, "priority": "required"},
        None,
    ]
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        route = router.post(f"{settings.llm_base_url}/chat/completions").mock(
            side_effect=[
                completion(required_skills=["SQL"], duties=bad + good),
                completion(required_skills=["SQL"]),
                completion(required_skills=["SQL"], duties="bad shape"),
            ]
        )
        results = []
        for title in ["Analyst A", "Analyst B", "Analyst C"]:
            body = dict(BASE, title=title, description="Build data services Review indexes. SQL.")
            response = await client.post(POST, json=body)
            assert response.status_code == 201, response.text
            results.append(response.json())
        assert route.call_count == 3
        assert [r["extracted_json"]["duties"] for r in results] == [good, [], []]
        assert all(
            r["score"]["breakdown_json"] == results[0]["score"]["breakdown_json"] for r in results
        )
        payload = json.loads(route.calls[0].request.content)
        assert "duties" in payload["messages"][0]["content"]
        assert "Build data services" in payload["messages"][1]["content"]
