import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
import respx
from sqlalchemy import select

from app.db.models import DiscoveryExtraction, DiscoveryRun, Listing, ListingReview, LlmRun
from app.jobs import discovery, extraction, local_model, ranking
from app.jobs.schemas import ExtractedJob
from app.llm.errors import LLMRequestError
from app.llm.pricing import GO_URL
from benchmark_screening import Item, blind_review, preview, queue, summarize
from tests.conftest import _make_client_for_user
from tests.test_ranking import completion, profile, seed


async def test_preview_queue_is_owner_scoped_and_skips_cached_and_filtered(test_env):
    factory, owner, other, settings = test_env
    await seed(factory, owner)
    await seed(factory, other)
    async with _make_client_for_user(factory, owner, settings) as client:
        await profile(client)
    async with factory.begin() as db:
        row = await db.scalar(
            select(Listing).where(Listing.user_id == owner.id, Listing.external_id == "0")
        )
        key = extraction.input_hash(row.posting, settings.llm_fast_model)
        db.add(DiscoveryExtraction(user_id=owner.id, input_hash=key, facts={}))
        saved = await db.scalar(
            select(Listing.group_id).where(Listing.user_id == owner.id, Listing.external_id == "1")
        )
        db.add(ListingReview(user_id=owner.id, group_id=saved, state="saved"))
    async with factory() as db:
        roles, items, counts, _ = await queue(db, owner.id, settings)
        assert roles == {"Warehouse Supervisor": 1, "Logistics Coordinator": 0.8}
        assert counts == dict(
            active_groups=4, rejected=1, repeated_inputs=0, cached_inputs=1, uncached_inputs=2
        )
        assert [item.title for item in items if item.saved] == ["Warehouse Supervisor"]
        assert not (db.new or db.dirty or db.deleted)
        assert await db.scalar(select(LlmRun)) is None


def test_preview_rescues_ambiguous_title_without_promoting_watch(monkeypatch):
    def encode(texts, download):
        return [[1, 0] if text in {"Developer", "Writes software"} else [0, 1] for text in texts]

    monkeypatch.setattr(local_model, "encode", encode)
    result = preview(
        {"Developer": 1},
        [
            Item("Analyst", "Finance", 60, False, False),
            Item("Analyst", "Writes software", 45, False, True),
            Item("Developer", "", 99, True, False),
        ],
        budget=1,
    )
    assert result["unique_titles"] == 2
    assert result["methods"]["rules"]["saved_recall"] == 0
    assert result["methods"]["title"]["saved_recall"] == 0
    assert result["methods"]["hybrid"]["saved_recall"] == 1
    assert result["changed"] == 1
    assert result["deferred"] == 2


def test_review_hides_groups_and_rejects_incomplete_labels(tmp_path):
    folder = tmp_path / "blind"
    items = [Item(str(i), "Email user@example.com", i, False, True) for i in range(4)]
    blind_review(folder, {"Analyst": 1}, items, {0, 1}, {0, 2})
    path = folder / "review.json"
    review = json.loads(path.read_text())
    assert len(review["jobs"]) == 4
    with pytest.raises(ValueError):
        summarize(folder)
    for job in review["jobs"]:
        assert set(job) == {"id", "title", "excerpt", "label"}
        assert "user@example.com" not in job["excerpt"]
        job["label"] = "strong" if job["title"] == "2" else "uncertain"
    path.write_text(json.dumps(review))
    result = summarize(folder)
    assert result["promoted"]["strong"] == result["displaced"]["uncertain"] == 1
    with pytest.raises(FileExistsError):
        blind_review(folder, {}, items, set(), set())


@pytest.mark.parametrize("skip_first", [False, True])
async def test_worker_preview_and_capped_screening_across_slices(test_env, monkeypatch, skip_first):
    factory, owner, other, settings = test_env
    await seed(factory, owner)
    calls = []
    screenings = []

    def similarities(roles, jobs, **kwargs):
        screenings.append(len(jobs))
        best = {c.title: 0 for c in jobs}
        titles = {c.title: 0 for c in jobs}
        return best, titles, [1 if c.title == "Logistics Coordinator" else 0 for c in jobs], 1

    async def score(job, *args, **kwargs):
        calls.append(job.title)
        if skip_first and len(calls) == 1:
            raise TimeoutError
        return ExtractedJob(required_skills=[], preferred_skills=[], role_family=None)

    monkeypatch.setattr(local_model, "similarities", similarities)
    monkeypatch.setattr(extraction, "extract", score)
    monkeypatch.setattr(ranking, "FAST_BATCH", 1)
    worker = {"factory": factory, "settings": settings}
    async with _make_client_for_user(factory, owner, settings) as client:
        await profile(client)
        config = dict(mode="fast", semantic=True, daily_requests=2, resume_daily=True)
        assert (await client.put("/api/sources/matching", json=config)).is_success
        uid = (await client.post("/api/sources/rank?preview=true")).json()["id"]
        await discovery.check_sources(worker, uid)
        async with factory() as db:
            run = await db.get(DiscoveryRun, UUID(uid))
            assert run.status == "completed", run.report
            assert run.report["ranking"]["top_titles"] == [
                "Logistics Coordinator",
                "Warehouse Supervisor",
            ]
            assert all(row.fit_detail is None for row in await db.scalars(select(Listing)))
            assert not calls
        uid = (await client.post("/api/sources/rank")).json()["id"]
        await discovery.check_sources(worker, uid)
        waiting = (await client.get("/api/sources/listings?fit=queued")).json()
        assert waiting["total"] == 1 and waiting["items"][0]["queued"]
        assert waiting["items"][0]["posting"]["title"] == "Warehouse Supervisor"
        await discovery.check_sources(worker, uid)
        assert (await client.get("/api/sources/listings?fit=queued")).json()["total"] == 0
        assert screenings == [3, 3]
        assert calls == ["Logistics Coordinator", "Warehouse Supervisor"]
        deferred = (await client.get("/api/sources/listings?fit=deferred")).json()
        assert deferred["total"] == 1
        assert deferred["items"][0]["fit_detail"]["deferred_reason"] == "budget"
        retry = (await client.get("/api/sources/listings?fit=retry")).json()
        assert retry["total"] == int(skip_first)
        if skip_first:
            detail = retry["items"][0]["fit_detail"]
            assert (
                detail["description_boost"]
                and detail["closest_title_role"] == "Logistics Coordinator"
            )
        async with factory.begin() as db:
            run = await db.get(DiscoveryRun, UUID(uid))
            assert run.status == ("partial" if skip_first else "completed"), run.report
            assert run.report["ranking"]["deferred"] == 1
            assert run.report["ranking"]["computed"] == (1 if skip_first else 2)
            assert (await db.scalar(select(Listing).where(Listing.external_id == "0"))).fit_detail[
                "deferred"
            ]
            tomorrow = datetime.now(UTC) + timedelta(days=1)
            queued = await discovery.pending(db, tomorrow)
            assert len(queued) == 1
            assert (await db.get(DiscoveryRun, queued[0][0])).report["unranked_only"]
        stop = f"/api/sources/runs/{queued[0][0]}/stop"
        async with _make_client_for_user(factory, other, settings) as outsider:
            assert (await outsider.post(stop)).status_code == 409
        assert (await client.post(stop)).is_success
        await discovery.check_sources(worker, str(queued[0][0]))
        assert len(calls) == 2
        async with factory() as db:
            run = await db.get(DiscoveryRun, queued[0][0])
            assert run.report["ranking"]["fallback"] == "stopped"


async def test_large_request_allowance_keeps_other_limits(test_env):
    factory, owner, _, settings = test_env
    async with _make_client_for_user(factory, owner, settings) as client:
        path = "/api/sources/matching"
        config = dict(mode="fast", daily_requests="2500")
        assert (await client.put(path, json=config)).is_success
        assert (await client.get(path)).json()["config"]["daily_requests"] == 2500
        for invalid in (dict(daily_requests=0), dict(daily_usd=1001)):
            assert (await client.put(path, json=config | invalid)).status_code == 422


async def test_allowance_and_preview_use_same_limits_as_live_screening(test_env, monkeypatch):
    factory, owner, other, settings = test_env
    await seed(factory, owner)
    settings.max_daily_requests = 4  # Three shared slots; two already in use.
    async with factory.begin() as db:
        for user, task, status in [
            (owner, "discovery_jd:repair", "pending"),
            (owner, "extract_claims", "success"),
            (owner, "discovery_jd", "budget_blocked"),
            (other, "discovery_jd", "success"),
        ]:
            db.add(
                LlmRun(
                    user_id=user.id,
                    task_type=task,
                    status=status,
                    model_id="test",
                    input_tokens=100,
                    output_tokens=50,
                    cost_usd="0.10",
                )
            )

    def offline(*args, **kwargs):
        raise OSError("offline")

    async def score(*args, **kwargs):
        return ExtractedJob(required_skills=[], preferred_skills=[], role_family=None)

    monkeypatch.setattr(local_model, "similarities", offline)
    monkeypatch.setattr(extraction, "extract", score)
    async with _make_client_for_user(factory, owner, settings) as client:
        await profile(client)
        config = dict(mode="fast", semantic=True, daily_requests=2500)
        assert (await client.put("/api/sources/matching", json=config)).is_success
        limits = (await client.get("/api/sources/runs")).json()["allowance"]
        assert limits["requests_left"] == limits["workspace_left"] == 1
        assert limits["discovery_left"] == 2499 and limits["tokens_left"] == 79700
        assert float(limits["discovery_usd_left"]) == 0.4
        assert float(limits["daily_usd_left"]) == 1.4
        preview = await ranking.rank(factory, owner.id, settings, preview=True)
        assert preview["today_slots"] == 1 and preview["requests"] == 3
        live = await ranking.rank(factory, owner.id, settings)
        assert live["computed"] == 1
        assert live["deferred_reasons"] == {"watch": 0, "budget": 2, "similarity": 0}


@pytest.mark.parametrize("go, opt_in", [(True, True), (True, False), (False, True)])
async def test_daily_override_for_any_opted_in_discovery_provider(test_env, go, opt_in):
    factory, owner, _, settings = test_env
    await seed(factory, owner)
    if go:
        settings.llm_base_url = GO_URL
    settings.max_daily_requests = 2
    settings.max_daily_tokens = 10
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        respx.mock(assert_all_called=False) as mock,
    ):
        config = dict(mode="fast", semantic=True, daily_requests=1, skip_daily_limits=opt_in)
        assert (await client.put("/api/sources/matching", json=config)).is_success
        route = mock.post(settings.llm_base_url + "/chat/completions").mock(
            side_effect=lambda request: completion()
        )
        allowance = (await client.get("/api/sources/runs")).json()["allowance"]
        preview = await ranking.rank(factory, owner.id, settings, preview=True)
        live = await ranking.rank(factory, owner.id, settings)
        if opt_in:
            assert allowance["skip_daily_limits"] and "today_slots" not in preview
            assert preview["selected"] == live["computed"] == len(route.calls) == 4
            assert live["deferred"] == 0
        else:
            assert allowance["requests_left"] == preview["selected"] == 1
            assert live["cap"] == "max_daily_tokens" and not route.calls


@pytest.mark.parametrize(
    "workspace, local, expected", [(None, 2, 2), (3, None, 2), (None, None, 4)]
)
async def test_unlimited_caps_respect_remaining_limits(test_env, workspace, local, expected):
    factory, owner, _, settings = test_env
    await seed(factory, owner)
    settings.max_daily_requests = workspace
    settings.max_daily_tokens = settings.daily_usd_cap = settings.monthly_usd_cap = None
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        config = dict(mode="fast", semantic=True, daily_requests=local, daily_usd=None)
        assert (await client.put("/api/sources/matching", json=config)).is_success
        route = mock.post(settings.llm_base_url + "/chat/completions").mock(
            side_effect=lambda request: completion()
        )
        preview = await ranking.rank(factory, owner.id, settings, preview=True)
        live = await ranking.rank(factory, owner.id, settings)
        assert preview["selected"] == live["computed"] == len(route.calls) == expected
        allowance = (await client.get("/api/sources/runs")).json()["allowance"]
        assert allowance["requests_left"] == (None if expected == 4 else 0)
        for field in ("tokens_left", "daily_usd_left", "monthly_usd_left", "discovery_usd_left"):
            assert allowance[field] is None


async def test_daily_override_preserves_monthly_and_interactive_limits(test_env):
    factory, owner, _, settings = test_env
    await seed(factory, owner)
    settings.llm_base_url = GO_URL
    async with factory.begin() as db:
        db.add(
            LlmRun(
                user_id=owner.id,
                task_type="extract_claims",
                model_id="test",
                status="success",
                input_tokens=settings.max_daily_tokens,
                output_tokens=0,
                cost_usd=settings.monthly_usd_cap,
            )
        )
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock():
        config = dict(mode="fast", skip_daily_limits=True)
        assert (await client.put("/api/sources/matching", json=config)).is_success
        live = await ranking.rank(factory, owner.id, settings)
        assert live["cap"] == "monthly_usd_cap"
        posting = (await client.get("/api/sources/listings")).json()["items"][0]["posting"]
        result = await client.post("/api/jobs/manual", json=posting)
        assert result.status_code == 429 and "Daily LLM token cap" in result.json()["detail"]


async def test_stop_during_invalid_response_blocks_paid_repair(test_env):
    factory, owner, _, settings = test_env
    await seed(factory, owner)
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        await profile(client)
        assert (await client.put("/api/sources/matching", json={"mode": "fast"})).is_success
        uid = (await client.post("/api/sources/rank")).json()["id"]

        async def invalid(request):
            assert (await client.post(f"/api/sources/runs/{uid}/stop")).is_success
            return httpx.Response(200, json={"choices": [{"message": {"content": "not JSON"}}]})

        route = mock.post(settings.llm_base_url + "/chat/completions").mock(side_effect=invalid)
        await discovery.check_sources({"factory": factory, "settings": settings}, uid)
        assert len(route.calls) == 1
        async with factory() as db:
            run = await db.get(DiscoveryRun, UUID(uid))
            assert run.report["ranking"]["fallback"] == "stopped"
            assert list(await db.scalars(select(LlmRun.task_type))) == ["discovery_jd"]


async def test_resume_rechecks_age_before_fast(test_env):
    factory, owner, _, _ = test_env
    await seed(factory, owner)
    today = datetime.now(UTC).date()
    async with factory.begin() as db:
        job = await db.scalar(select(Listing).where(Listing.external_id == "0"))
        job.posting = job.posting | {"posted_at": (today - timedelta(days=30)).isoformat()}
        job.fit_detail = {"mode": "pending"}
        await db.flush()
        ctx = await ranking.context(db, owner.id)
        batch = await ranking.resume_batch(
            db, owner.id, {"queue": [str(job.id)]}, "fast", ctx, today + timedelta(days=1)
        )
        assert batch == []
        await db.refresh(job)
        assert job.fit == -1 and "stale" in job.fit_detail["filters"]


async def test_model_fallback_and_provider_rate_limit(test_env, monkeypatch):
    factory, owner, _, settings = test_env
    await seed(factory, owner)
    calls = []

    def unavailable(*args, **kwargs):
        raise OSError("offline")

    async def limited(job, *args, **kwargs):
        calls.append(job.title)
        raise LLMRequestError("slow down", status_code=429)

    monkeypatch.setattr(local_model, "similarities", unavailable)
    monkeypatch.setattr(extraction, "extract", limited)
    async with _make_client_for_user(factory, owner, settings) as client:
        await profile(client)
        assert (
            await client.put("/api/sources/matching", json=dict(mode="fast", semantic=True))
        ).is_success
        report = await ranking.rank(factory, owner.id, settings)
        assert report["screening_error"] == "model_unavailable"
        assert report["fallback"] == "rate_limited"
        assert calls == ["Warehouse Supervisor"]
