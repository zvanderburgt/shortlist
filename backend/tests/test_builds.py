import asyncio
import uuid

from sqlalchemy import select

from app.api import builds
from app.db.models import Job, Listing, ResumeBuild, ResumeVariant
from app.jobs.discovery import store_board
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG
from tests.test_drafting import bullet
from tests.test_variants import (
    ORIGINAL,
    completion,
    setup,  # noqa: F401
)

ASYNC = {"Prefer": "respond-async"}


async def test_local_readiness_review_and_preview(setup, test_env):  # noqa: F811
    client, other, job, route, _ = setup
    route.mock(return_value=completion(lines=[bullet(ORIGINAL)]))
    factory, _, _, settings = test_env
    assert (await other.get(job + "/readiness")).status_code == 404
    report = (await client.get(job + "/readiness")).raise_for_status().json()
    assert report["estimate"]["tokens"] > 0 and float(report["estimate"]["usd"]) > 0
    assert report["fit"]["required"]["matched"] == ["PostgreSQL"]
    assert report["fit"]["required"]["missing"] == ["Terraform"]
    assert any(item["available"] == "missing" for item in report["items"])
    assert not route.calls
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    before = len(route.calls)
    settings.llm_api_key = ""
    settings.max_daily_requests = 0
    path = "/api/variants/" + draft["id"]
    assert (await client.get(job + "/variants")).json()[0]["id"] == draft["id"]
    assert (await client.get(path)).json()["evidence_status"] == "current"
    assert (await client.get(job + "/readiness")).json()["estimate"] is None
    assert (await client.post(job + "/tailor")).status_code == 428
    body = {"selected_claim_ids": ["real"]}
    assert (await other.post(path + "/preview", json=body)).status_code == 404
    preview = (await client.post(path + "/preview", json=body)).raise_for_status().json()
    assert set(preview) == {"responsibilities", "check_print_fit"}
    assert len((await client.get(job + "/variants")).json()) == 1
    revision = (await client.post(path + "/render", json=body)).raise_for_status().json()
    assert all(revision["validation_report_json"][k] == v for k, v in preview.items())
    assert (
        await client.put(
            job + "/outcomes", json={"original": {}, "outcomes": {"applied": "2025-01-01"}}
        )
    ).is_success
    assert (await other.get(path)).status_code == 404
    async with factory.begin() as db:
        row = await db.get(Job, uuid.UUID(job.split("/")[-1]))
        row.extracted_json = {}
    assert (await client.get(job + "/readiness")).json()["fit"] is None
    assert len(route.calls) == before


async def test_background_build_publishes_once_and_is_owner_scoped(setup):  # noqa: F811
    client, other, job, route, _ = setup
    route.mock(return_value=completion(lines=[bullet(ORIGINAL)]))
    started = await client.post(job + "/tailor", headers=ASYNC)
    assert started.status_code == 202, started.text
    key = started.json()["id"]
    path = job + "/builds/latest"
    result = (await client.get(path)).json()["build"]
    assert result["id"] == key and result["status"] == "completed", result
    assert result["variant_id"] == (await client.get(job + "/variants")).json()[0]["id"]
    assert (await other.get(path)).json() == {"build": None}
    cancel = job + "/builds/" + key + "/cancel"
    assert (await other.post(cancel)).status_code == 404
    assert (await client.post(cancel)).json()["status"] == "completed"
    assert len(route.calls) == 1


async def test_deduplicate_cancel_and_restart_without_replay(setup, test_env, monkeypatch):  # noqa: F811
    client, _, job, route, _ = setup
    factory, _, _, _ = test_env
    started, finish = asyncio.Event(), asyncio.Event()
    original = builds.run

    async def pause(*args):
        started.set()
        await finish.wait()
        await original(*args)

    monkeypatch.setattr(builds, "run", pause)
    task = asyncio.create_task(client.post(job + "/tailor", headers=ASYNC))
    try:
        await asyncio.wait_for(started.wait(), 4)
        latest = (await client.get(job + "/builds/latest")).json()["build"]
        assert latest["stage"] == "writer"
        duplicate = await client.post(job + "/tailor", headers=ASYNC)
        assert latest["id"] == duplicate.json()["id"]
        cancelled = await client.post(job + "/builds/" + latest["id"] + "/cancel")
        assert cancelled.json()["status"] == "cancelled"
    finally:
        finish.set()
        await task
    async with factory.begin() as db:
        assert not await db.scalar(select(ResumeVariant))
        build = await db.scalar(select(ResumeBuild))
        assert build.status == "cancelled"
        build.instance = uuid.uuid4()
        build.status = "running"
    assert (await client.get(job + "/builds/latest")).json()["build"]["status"] == "interrupted"
    assert not route.calls


async def test_edited_evidence_stops_background_build_before_review(setup):  # noqa: F811
    client, _, job, route, _ = setup

    async def change_evidence(request):
        (await client.patch("/api/claims/real", json={"claim_text": "Changed"})).raise_for_status()
        return completion(lines=[bullet()])

    route.mock(side_effect=change_evidence)
    response = await client.post(job + "/tailor", headers=ASYNC)
    assert response.status_code == 202
    build = (await client.get(job + "/builds/latest")).raise_for_status().json()["build"]
    assert build["status"] == "failed" and build["variant_id"] is None
    assert route.call_count == 1
    assert (await client.get(job + "/variants")).json() == []


async def test_fit_uses_current_facts_and_preserves_intake(setup):  # noqa: F811
    client, _, job, route, _ = setup
    initial = (await client.get(job)).raise_for_status().json()["score"]
    before = (await client.get(job + "/readiness")).raise_for_status().json()
    assert before["fit"]["required"]["matched"] == ["PostgreSQL"]
    (
        await client.patch("/api/claims/real", json={"claim_text": "Used Terraform."})
    ).raise_for_status()
    pending = (await client.get(job + "/readiness")).raise_for_status().json()
    assert pending["fit"]["required"]["matched"] == []
    (await client.post("/api/claims/real/verify", json={"verified": True})).raise_for_status()
    after = (await client.get(job + "/readiness")).raise_for_status().json()
    assert after["fit"]["required"]["matched"] == ["Terraform"]
    assert after["fit"]["required"]["missing"] == ["PostgreSQL"]
    assert (await client.get(job)).raise_for_status().json()["score"] == initial
    assert not route.calls


async def test_estimate_before_scoring_listing_is_local_and_owner_scoped(setup, test_env):  # noqa: F811
    client, other, _, route, _ = setup
    factory, owner, _, _ = test_env
    board = CATALOG[0]
    posting = ManualJob(
        title="Platform Developer",
        company="Pine",
        description="Design APIs with PostgreSQL",
        url=board.url + "/jobs/123",
    )
    async with factory.begin() as db:
        await store_board(db, owner.id, board, {"123": posting})
        await db.flush()
        key = await db.scalar(select(Listing.id))
    path = f"/api/jobs/listings/{key}/estimate"
    before = (await client.get("/api/jobs")).raise_for_status().json()
    assert (await other.get(path)).status_code == 404
    cost = (await client.get(path)).raise_for_status().json()["estimate"]
    assert cost["tokens"] > 0 and float(cost["usd"]) > 0
    assert (await client.get("/api/jobs")).raise_for_status().json() == before
    assert not route.calls
