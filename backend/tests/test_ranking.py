import json

import httpx
import respx
from sqlalchemy import select

from app.db.models import (
    DiscoveryExtraction,
    DiscoveryRun,
    Job,
    Listing,
    LlmRun,
    ProfileClaim,
)
from app.jobs import ranking
from app.jobs.discovery import check_sources, store_board
from app.jobs.schemas import ExtractedJob, ManualJob
from app.jobs.sources import CATALOG
from tests.conftest import _make_client_for_user

URL = "/api/sources/matching"


def test_legacy_embedding_preferences_never_enable_fast():
    for mode in ("off", "local", "cloud"):
        config = ranking.extraction.preferences(
            {"mode": mode, "model": "legacy", "consent": True, "dimensions": 64}
        )
        assert config.mode == "off"
        assert config.daily_requests == 50


async def seed(factory, owner):
    async with factory.begin() as db:
        for confirmed, text in [
            (True, "Inventory scheduling and dispatch. person@example.com"),
            (False, "draft secret plumbing"),
        ]:
            db.add(
                ProfileClaim(
                    user_id=owner.id,
                    category="skill",
                    claim_text=text,
                    employer_or_context="private header",
                    verified_by_user=confirmed,
                )
            )
        jobs = {}
        for i, title in enumerate(
            [
                "Shipping Clerk",
                "Warehouse Supervisor",
                "Senior Warehouse Supervisor",
                "Logistics Coordinator",
            ]
        ):
            jobs[str(i)] = ManualJob(
                title=title,
                company="Example",
                location="Toronto",
                work_mode="hybrid",
                url=CATALOG[0].url + f"/jobs/{i}",
                description="plumbing" if i == 0 else "Inventory dispatch. hire@example.org",
            )
        await store_board(db, owner.id, CATALOG[0], jobs)


async def profile(client):
    result = await client.put(
        "/api/profile",
        json={
            "preferences": {
                "target_roles": ["Warehouse Supervisor"],
                "max_seniority": "intermediate",
            },
            "expanded_roles": {"adjacent": ["Logistics Coordinator"]},
        },
    )
    assert result.is_success


async def test_rules_and_rank_only(test_env, monkeypatch):
    factory, owner, other, settings = test_env
    await seed(factory, owner)
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        await profile(client)
        uid = (await client.post("/api/sources/rank")).json()["id"]
        await check_sources({"factory": factory}, uid)
        rows = (await client.get("/api/sources/listings")).json()["items"]
        assert [r["posting"]["title"] for r in rows[:2]] == [
            "Warehouse Supervisor",
            "Logistics Coordinator",
        ]
        assert rows[-1]["fit"] == -1
        assert rows[-1]["fit_detail"]["filters"] == ["above_max_seniority"]
        assert not rows[2]["fit_detail"]["matched"]
        assert not mock.calls
        assert (await ranking.rank(factory, other.id))["count"] == 0


async def test_fast_rechecks_unknowns_without_sending_excluded_roles(test_env, monkeypatch):
    factory, owner, _, settings = test_env
    base = ManualJob(
        title="Warehouse Supervisor",
        company="Example",
        description="Manage a team",
        work_mode="remote",
    )
    async with factory.begin() as db:
        await store_board(
            db,
            owner.id,
            CATALOG[0],
            {
                "unrelated": base.model_copy(update={"title": "Plumber"}),
                "vp": base.model_copy(update={"title": "VP, Logistics"}),
                "unclear": base,
                "resolved": base.model_copy(update={"description": "Canada permitted"}),
                "excluded": base.model_copy(update={"description": "Not eligible"}),
            },
        )
    calls = []

    async def extract(job, *args, **kwargs):
        calls.append(job.description)
        assert job.title == base.title
        return ExtractedJob(
            required_skills=["Inventory"],
            preferred_skills=[],
            role_family=None,
            canada_eligible={"Canada permitted": True, "Not eligible": False}.get(job.description),
        )

    monkeypatch.setattr(ranking.extraction, "extract", extract)
    async with _make_client_for_user(factory, owner, settings) as client:
        await profile(client)
        await client.put(URL, json={"mode": "fast", "include_watch": False})
        deferred = await ranking.rank(factory, owner.id, settings)
        assert deferred["deferred"] == 3 and not calls
        assert (await client.get("/api/sources/listings?fit=deferred")).json()["total"] == 3
        await client.put(URL, json={"mode": "fast"})
        report = await ranking.rank(factory, owner.id, settings)
        assert report["filtered"] == 3 and report["clarification"] == 1
        assert report["pending"] == 0 and report["computed"] == 3
        assert (await client.get("/api/sources/listings?fit=pending")).json()["total"] == 0
        held = (await client.get("/api/sources/listings?decision=watch")).json()["items"]
        assert len(held) == 1 and held[0]["fit_detail"]["mode"] == "fast"
        assert held[0]["fit_detail"]["clarification"] == ["confirm_remote_eligibility"]
        assert held[0]["fit"] is not None
        await client.put(URL, json={"mode": "fast", "include_watch": False})
        cached = await ranking.rank(factory, owner.id, settings)
        assert len(calls) == cached["cached"] == 3 and cached["clarification"] == 1
        async with factory() as db:
            rows = {r.external_id: r for r in await db.scalars(select(Listing))}
            assert rows["resolved"].decision is None and rows["resolved"].fit is not None
            assert not rows["resolved"].fit_detail["clarification"]
            assert rows["excluded"].fit == -1 and not rows["excluded"].fit_detail["clarification"]


async def test_decisions_precede_fast_and_survive_failure(test_env, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.jobs.criteria import SOFTWARE
    from app.llm.errors import BudgetExceededError

    factory, owner, _, settings = test_env
    job = ManualJob(
        title="Software Developer",
        company="Example",
        location="Toronto",
        description="C++, C# or Java",
        url=CATALOG[0].url + "/jobs/1",
    )
    old = datetime.now(UTC).date() - timedelta(days=31)
    async with factory.begin() as db:
        await store_board(
            db,
            owner.id,
            CATALOG[0],
            {
                "1": job,
                "2": job.model_copy(update={"posted_at": old, "url": None}),
                "3": job.model_copy(update={"description": "Java", "url": None}),
            },
        )
        await db.flush()
        await store_board(db, owner.id, CATALOG[1], {"copy": job})

    async def rows():
        async with factory() as db:
            return {r.external_id: r for r in await db.scalars(select(Listing))}

    async def unavailable(*args, **kwargs):
        current = await rows()
        assert current["1"].decision == current["copy"].decision == "watch"
        assert current["1"].decision_detail["stack_score"] == 9
        assert current["1"].fit is None
        assert current["2"].decision_detail["reason"] == "stale"
        assert current["3"].decision == "watch"
        assert current["3"].decision_detail["reason"] == "no_core_overlap"
        raise BudgetExceededError("daily", "limit")

    monkeypatch.setattr(ranking.extraction, "extract", unavailable)
    async with _make_client_for_user(factory, owner, settings) as client:
        prefs = dict(criteria=SOFTWARE.model_dump(), target_roles=["Developer"])
        assert (await client.put("/api/profile", json={"preferences": prefs})).is_success
        assert (await client.put(URL, json={"mode": "fast"})).is_success
        assert (await ranking.rank(factory, owner.id, settings))["fallback"] == "budget"
        first = (await rows())["1"]
        assert first.decision == "watch"
        assert (await ranking.rank(factory, owner.id, settings))["fallback"] == "budget"
        assert (await rows())["1"].evaluated_at == first.evaluated_at
        listings = (await client.get("/api/sources/listings")).json()["items"]
        assert {row["decision_detail"]["reason"] for row in listings[:2]} == {
            "thin_stack_signal",
            "no_core_overlap",
        }

        async with factory.begin() as db:
            db.add(
                ProfileClaim(
                    user_id=owner.id,
                    category="skill",
                    claim_text="Java",
                    employer_or_context="test",
                    verified_by_user=True,
                )
            )
        await ranking.rank(factory, owner.id, settings)
        assert (await rows())["1"].decision_hash != first.decision_hash
        await client.put("/api/profile", json={"preferences": {"criteria": None}})
        await client.put(URL, json={"mode": "off"})
        await ranking.rank(factory, owner.id, settings)
        assert all(
            r.decision is None and r.decision_detail is None for r in (await rows()).values()
        )


async def test_profile_change_during_fast_discards_score(test_env, monkeypatch):

    from app.jobs.criteria import SOFTWARE

    factory, owner, _, settings = test_env
    posting = ManualJob(
        title="Intermediate to Senior Developer",
        company="Lake",
        location="Toronto",
        description="C# ASP.NET Core React TypeScript Azure SQL Server REST API",
    )
    async with factory.begin() as db:
        await store_board(db, owner.id, CATALOG[0], {"1": posting})
    async with _make_client_for_user(factory, owner, settings) as client:
        prefs = dict(criteria=SOFTWARE.model_dump(), target_roles=["Developer"])
        await client.put("/api/profile", json={"preferences": prefs})
        await client.put(URL, json={"mode": "fast"})

        async def change_profile(*args, **kwargs):
            prefs["blocked_companies"] = ["Lake"]
            await client.put("/api/profile", json={"preferences": prefs})
            return ExtractedJob(required_skills=[], preferred_skills=[], role_family=None)

        monkeypatch.setattr(ranking.extraction, "extract", change_profile)
        assert (await ranking.rank(factory, owner.id, settings))["fallback"] == "profile_changed"
        async with factory() as db:
            row = await db.scalar(select(Listing))
            assert row.decision == "match"
            assert row.fit is None
        await ranking.rank(factory, owner.id, settings)
        async with factory() as db:
            row = await db.scalar(select(Listing))
            assert row.decision == "reject" and row.fit == -1
            assert row.decision_detail["reason"] == "blocked_company"


def completion():
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "role_family": "Warehouse Supervisor",
                                "required_skills": ["Inventory", "Java", "Kafka"],
                                "preferred_skills": ["Dispatch"],
                            }
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 200, "completion_tokens": 30},
        },
    )


async def test_fast_cache_matches_manual_and_stays_out_of_applications(test_env):
    factory, owner, other, settings = test_env
    await seed(factory, owner)
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        await profile(client)
        assert (await client.put(URL, json={"mode": "cloud"})).status_code == 422
        assert (await client.put(URL, json={"mode": "fast"})).is_success
        route = mock.post(settings.llm_base_url + "/chat/completions").mock(
            side_effect=lambda request: completion()
        )
        report = await ranking.rank(factory, owner.id, settings)
        assert report["computed"] == 3 and report["pending"] == 0, report
        assert len(route.calls) == 3
        for call in route.calls:
            prompt = call.request.content.decode()
            assert "person@example.com" not in prompt and "draft secret" not in prompt
            assert "Senior Warehouse" not in prompt
        assert (await client.get("/api/jobs")).json() == []
        async with factory() as db:
            assert await db.scalar(select(Job)) is None
            assert len(list(await db.scalars(select(DiscoveryExtraction)))) == 3
            assert (await db.scalar(select(LlmRun))).task_type == "discovery_jd"
        again = await ranking.rank(factory, owner.id, settings)
        assert again["cached"] == 3 and again["computed"] == 0

        async def listing():
            rows = (await client.get("/api/sources/listings")).json()["items"]
            return next(r for r in rows if r["posting"]["title"] == "Warehouse Supervisor")

        item = await listing()
        assert item["fit_detail"]["assessment"]["required"]["gaps"] == ["Java", "Kafka"]
        async with factory.begin() as db:
            db.add(
                ProfileClaim(
                    user_id=owner.id,
                    category="skill",
                    claim_text="Java",
                    verified_by_user=True,
                    employer_or_context="private",
                )
            )
        await ranking.rank(factory, owner.id, settings)
        updated = await listing()
        assert updated["fit"] > item["fit"]
        saved = await client.post("/api/jobs/manual", json=updated["posting"])
        assert saved.status_code == 201, saved.text
        assert saved.json()["score"]["final_score"] == updated["fit_detail"]["assessment"]["score"]
        assert len(route.calls) == 3
        assert (await client.get("/api/sources/listings")).json()["total"] == 3
        async with _make_client_for_user(factory, other, settings) as outsider:
            assert (await outsider.post("/api/jobs/manual", json=item["posting"])).is_success
            assert len(route.calls) == 4


async def test_failures_skip_job_across_worker_slices(test_env, monkeypatch):
    from uuid import UUID

    from app.llm.errors import LLMRequestError, StructuredOutputError

    factory, owner, _, settings = test_env
    await seed(factory, owner)
    calls = []
    timeouts = []

    async def extract(job, *args, **kwargs):
        calls.append(job.title)
        timeouts.append(kwargs.get("timeout"))
        if len(calls) == 1:
            raise LLMRequestError("Timed out", error_code="timeout")
        if len(calls) == 2:
            raise StructuredOutputError("Bad JSON", error_code="invalid_json")
        return ExtractedJob(required_skills=[], preferred_skills=[], role_family=None)

    monkeypatch.setattr(ranking.extraction, "extract", extract)
    monkeypatch.setattr(ranking, "FAST_BATCH", 1)
    async with _make_client_for_user(factory, owner, settings) as client:
        await profile(client)
        assert (await client.put(URL, json={"mode": "fast"})).is_success
        uid = (await client.post("/api/sources/rank?unranked_only=true")).json()["id"]
        for _ in range(3):
            await check_sources({"factory": factory, "settings": settings}, uid)
        async with factory() as db:
            run = await db.get(DiscoveryRun, UUID(uid))
            assert run.status == "partial", run.report
            result = run.report["ranking"]
            assert result["fallback"] == "skipped_jobs"
            assert result["computed"] == 1
            assert result["pending"] == 2
        assert len(set(calls)) == 3
        assert timeouts == [ranking.FAST_TIMEOUT] * 3

        async def unauthorized(*args, **kwargs):
            raise LLMRequestError("Unauthorized", status_code=401, error_code="http_401")

        monkeypatch.setattr(ranking.extraction, "extract", unauthorized)
        fatal = await ranking.rank(factory, owner.id, settings, unranked_only=True)
        assert fatal["fallback"] == "fast_unavailable"
        assert fatal["computed"] == 0


async def test_daily_discovery_limit_and_resumption(test_env, monkeypatch):
    from uuid import UUID

    factory, owner, _, settings = test_env
    await seed(factory, owner)
    monkeypatch.setattr(ranking, "FAST_BATCH", 1)
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        await profile(client)
        assert (await client.put(URL, json={"mode": "fast", "daily_requests": 2})).is_success
        route = mock.post(settings.llm_base_url + "/chat/completions").mock(
            side_effect=lambda request: completion()
        )
        uid = (await client.post("/api/sources/rank")).json()["id"]
        for n in range(3):
            await check_sources({"factory": factory, "settings": settings}, uid)
            async with factory() as db:
                run = await db.get(DiscoveryRun, UUID(uid))
                assert run.status == ("queued" if n < 2 else "partial"), run.report
        assert run.report["ranking"]["fallback"] == "budget"
        assert run.report["ranking"]["computed"] == 2
        assert len(route.calls) == 2
        pending = (await client.get("/api/sources/listings?fit=pending")).json()
        assert pending["total"] == 1
        assert pending["items"][0]["fit_detail"]["mode"] == "pending"
        assert (await client.put(URL, json={"mode": "fast", "daily_requests": 3})).is_success
        retry = (await client.post("/api/sources/rank?unranked_only=true")).json()["id"]
        await check_sources({"factory": factory, "settings": settings}, retry)
        async with factory() as db:
            run = await db.get(DiscoveryRun, UUID(retry))
            assert run.status == "completed", run.report
            assert run.report["ranking"]["count"] == 1
            assert run.report["ranking"]["computed"] == 1
        assert (await client.get("/api/sources/listings?fit=pending")).json()["total"] == 0
        assert (
            await client.post("/api/jobs/manual", json=pending["items"][0]["posting"])
        ).is_success
        assert len(route.calls) == 3


async def test_related_skills_batched_cached_dismissible_and_scoped(test_env):
    factory, owner, other, settings = test_env
    await seed(factory, owner)
    text = "Provisioned networks in Google Cloud"
    async with factory.begin() as db:
        source = ProfileClaim(
            user_id=owner.id,
            category="project",
            claim_text=text,
            employer_or_context="private employer",
            verified_by_user=True,
        )
        db.add(source)
    prompts = []

    def complete(request):
        messages = json.loads(request.content)["messages"]
        if "<job>" in messages[1]["content"]:
            result = dict(
                role_family=None,
                preferred_skills=[],
                required_skills=[
                    "Cloud infrastructure concepts, preferably Azure",
                    "CPA",
                    "Security code reviews",
                    "Technical writing",
                ],
            )
        else:
            payload = json.loads(messages[1]["content"])
            prompts.append(payload)
            assert payload["claims"] == {"0": text}
            assert payload["requirements"] == {
                "0": "azure",
                "1": "cloud infrastructure concepts",
                "2": "technical writing",
            }
            result = dict(
                decisions=[
                    dict(requirement=0, claim=-1, level="none", quote="", reason=""),
                    dict(
                        requirement=1,
                        claim=0,
                        level="covered",
                        quote="Provisioned networks",
                        reason="Provisioning networks demonstrates cloud infrastructure skills.",
                    ),
                    dict(
                        requirement=2, claim=0, level="covered", quote="Invented", reason="Invalid"
                    ),
                ]
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(result)}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 30},
            },
        )

    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        await profile(client)
        route = mock.post(settings.llm_base_url + "/chat/completions").mock(side_effect=complete)
        await client.put(URL, json={"mode": "fast", "related_experience": True})
        await ranking.rank(factory, owner.id, settings)
        assert len(route.calls) == 4 and len(prompts) == 1
        async with factory() as db:
            row = await db.scalar(select(Listing).where(Listing.fit >= 0))
            assert await db.scalar(select(LlmRun).where(LlmRun.task_type == "discovery_skills"))
        assessment = row.fit_detail["assessment"]
        assert row.fit == assessment["qualification"] == 25
        assert assessment["preferred"]["gaps"] == ["Azure"]
        assert assessment["required"]["gaps"] == [
            "CPA",
            "Security code reviews",
            "Technical writing",
        ]
        match = assessment["required"]["related"]["Cloud infrastructure concepts"]
        assert match["claim_id"] == source.id
        path = f"/api/jobs/related/{match['key']}/dismiss"
        async with _make_client_for_user(factory, other, settings) as outsider:
            assert (await outsider.post(path)).status_code == 404

        # Cached Watch jobs retain prior evidence but cannot spend on the
        # uncached technical writing gap while automatic Watch review is off.
        await client.put(
            "/api/profile",
            json={"preferences": {"max_seniority": "intermediate", "require_salary": True}},
        )
        await client.put(URL, json=dict(mode="fast", related_experience=True, include_watch=False))
        cached = await ranking.rank(factory, owner.id, settings)
        assert cached["cached"] == 3 and len(route.calls) == 4
        async with factory() as db:
            watch = await db.get(Listing, row.id)
            assert watch.decision == "watch" and watch.fit == 25
        await profile(client)
        await client.put(URL, json={"mode": "fast", "related_experience": True})

        # Invalid provider citations are discarded and retried independently.
        def retry(request):
            payload = json.loads(json.loads(request.content)["messages"][1]["content"])
            assert payload["requirements"] == {"0": "technical writing"}
            result = dict(
                decisions=[dict(requirement=0, claim=-1, level="none", quote="", reason="")]
            )
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(result)}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                },
            )

        route.mock(side_effect=retry)
        saved = await client.post("/api/jobs/manual", json=row.posting)
        assert saved.status_code == 201, saved.text
        assert saved.json()["score"]["final_score"] == 25
        assert len(route.calls) == 5
        await ranking.rank(factory, owner.id, settings)
        assert (await client.post(path)).is_success
        await ranking.rank(factory, owner.id, settings)
        async with factory() as db:
            assert (
                await db.scalar(select(Listing.fit).where(Listing.fit >= 0, Listing.id != row.id))
                == 0
            )
        assert len(route.calls) == 5


async def test_related_budget_fallback_and_revocation(test_env):
    factory, owner, _, settings = test_env
    await seed(factory, owner)
    async with factory.begin() as db:
        source = ProfileClaim(
            user_id=owner.id,
            category="project",
            claim_text="Built APIs",
            employer_or_context="Example",
            verified_by_user=True,
        )
        db.add(source)
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        await profile(client)
        route = mock.post(settings.llm_base_url + "/chat/completions").mock(
            side_effect=lambda request: completion()
        )
        config = dict(mode="fast", related_experience=True, daily_requests=3)
        assert (await client.put(URL, json=config)).is_success
        await ranking.rank(factory, owner.id, settings)
        assert len(route.calls) == 3
        async with factory() as db:
            assert await db.scalar(select(Listing.fit).where(Listing.fit >= 0)) == 33

        async def revoke(request):
            data = json.loads(json.loads(request.content)["messages"][1]["content"])
            assert data["claims"] == {"0": "Built APIs"}
            async with factory.begin() as db:
                claim = await db.get(ProfileClaim, source.id)
                claim.verified_by_user = False
            result = dict(
                decisions=[
                    dict(
                        requirement=0,
                        claim=0,
                        level="covered",
                        quote="Built APIs",
                        reason="Invalidated while checking.",
                    )
                ]
            )
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(result)}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                },
            )

        route.mock(side_effect=revoke)
        await client.put(URL, json=dict(config, daily_requests=10))
        result = await ranking.rank(factory, owner.id, settings)
        assert result["fallback"] == "profile_changed"
        await ranking.rank(factory, owner.id, settings)
        assert len(route.calls) == 4
        async with factory() as db:
            assert await db.scalar(select(Listing.fit).where(Listing.fit >= 0)) == 33


async def test_fast_v3_cache_survives_optional_duties_upgrade(test_env):
    factory, owner, _, settings = test_env
    await seed(factory, owner)
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        await profile(client)
        assert (await client.put(URL, json={"mode": "fast"})).is_success
        async with factory.begin() as db:
            postings = list(
                await db.scalars(select(Listing.posting).where(Listing.user_id == owner.id))
            )
            for posting in postings:
                key = ranking.extraction.input_hash(posting, settings.llm_fast_model, version="v3")
                db.add(
                    DiscoveryExtraction(
                        user_id=owner.id,
                        input_hash=key,
                        facts=ExtractedJob(
                            required_skills=["Java"],
                            preferred_skills=[],
                            role_family="Warehouse Supervisor",
                        ).model_dump(exclude={"duties"}),
                    )
                )
        report = await ranking.rank(factory, owner.id, settings)
        assert report["cached"] == 3 and report["computed"] == 0
        async with factory() as db:
            body = ManualJob.model_validate(postings[0])
            cached = await ranking.extraction.cached(db, owner.id, body, settings.llm_fast_model)
            assert cached.required_skills == ["Java"] and not cached.duties
            assert await ranking.extraction.cached(db, owner.id, body, "another-model") is None
        assert not mock.calls
