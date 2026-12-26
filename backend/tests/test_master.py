"""Exercise master reuse, withdrawal and the actual worker with mocked Deep requests."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import HTTPException

from app.api.master import refresh_due
from app.db.models import ProfileClaim, ResumeMaster
from app.prompts.loader import load_prompt
from app.resume import master
from app.resume.library import library
from tests.test_drafting import outline
from tests.test_variants import ORIGINAL, completion
from tests.test_variants import setup as setup


async def test_v1_positioning_outline_is_stale_and_v2_rejects_background_citations(
    setup, test_env, monkeypatch
):
    client, _, _, route, _ = setup
    factory, user, _, cfg = test_env
    async with factory.begin() as db:
        bio = await db.get(ProfileClaim, "different")
        bio.employer_or_context = "Professional Summary"
        bio.claim_text = "Backend developer."
        await db.flush()
        rows, *_ = await library(db, user.id)
        with monkeypatch.context() as old:
            old.setattr(master, "MASTER_VERSION", "v1")
            previous = master.revision(rows, cfg)
        db.add(
            ResumeMaster(
                user_id=user.id,
                state="ready",
                revision=previous,
                outline={"stories": [{"focus": "other", "source_ids": ["different"]}]},
            )
        )
    assert (await client.get("/api/master")).json() == {"state": "stale", "automatic": False}
    route.mock(
        side_effect=[
            completion(stories=[dict(focus="other", source_ids=["different"])]),
            completion(
                stories=[dict(focus="delivery", source_ids=["real"])], highlights=["different"]
            ),
            outline("real"),
        ]
    )
    for _ in range(2):
        assert (await client.post("/api/master")).status_code == 502
        assert "markdown" not in (await client.get("/api/master")).json()
    data = (await client.post("/api/master")).raise_for_status().json()
    assert data["count"] == 1 and data["unclassified"] == 0
    prompt = load_prompt("build_master", "v2")
    assert data["usage"]["prompt_version"] == "v2"
    assert data["usage"]["prompt_hash"] == prompt.prompt_hash
    assert prompt.prompt_hash != load_prompt("build_master", "v1").prompt_hash
    messages = json.loads(route.calls.last.request.content)["messages"]
    assert messages[0]["content"] == prompt.system
    for document in (messages[1]["content"], data["markdown"]):
        assert "Backend developer." in document and "different" not in document
        assert "- [real] " in document
    assert (await client.post("/api/master")).json() == data
    assert route.call_count == 3


async def test_positioning_without_experience_stays_local_for_manual_and_worker_refresh(
    setup, test_env
):
    client, _, _, route, _ = setup
    factory, user, _, cfg = test_env
    async with factory.begin() as db:
        for key in ("real", "different"):
            row = await db.get(ProfileClaim, key)
            row.employer_or_context = "Positioning"
    assert (await client.post("/api/master")).json() == {"state": "empty", "automatic": False}
    (await client.put("/api/master", json={"enabled": True})).raise_for_status()
    await refresh_due({"factory": factory, "settings": cfg})
    assert (await client.get("/api/master")).json() == {"state": "empty", "automatic": True}
    assert not route.called


async def test_update_after_confirmation_coalesces_and_respects_opt_out(setup, test_env):
    client, other, _, route, _ = setup
    factory, user, _, cfg = test_env
    ctx = {"factory": factory, "settings": cfg}
    route.mock(return_value=outline("real"))

    async def due():
        async with factory.begin() as db:
            master = await db.get(ResumeMaster, user.id)
            master.due_at = datetime.now(UTC) - timedelta(seconds=1)
        await refresh_due(ctx)

    async def change(key, value):
        (
            await client.post(f"/api/claims/{key}/verify", json={"verified": value})
        ).raise_for_status()

    assert (await client.get("/api/master")).json() == {"state": "empty", "automatic": False}
    await refresh_due(ctx)
    assert not route.called
    state = (await client.put("/api/master", json={"enabled": True})).raise_for_status().json()
    assert state["state"] == "pending"
    await refresh_due(ctx)
    data = (await client.get("/api/master")).json()
    assert data["state"] == "ready" and data["count"] == 2
    assert data["unclassified"] == 1
    assert ORIGINAL in data["markdown"] and data["markdown"].count("Used Rust") == 1
    assert "**Delivery**" in data["markdown"]
    assert (await other.get("/api/master")).json()["state"] == "empty"
    assert (await client.post("/api/master")).json() == data
    assert route.call_count == 1
    request = json.loads(route.calls[0].request.content)
    assert request["model"] == cfg.llm_deep_model
    for private in (
        "Alex Maple",
        "alex@example",
        "private skill",
        "unreviewed skill",
        "Backend Developer",
    ):
        assert private not in str(request)
    async with factory() as db:
        assert ORIGINAL not in str((await db.get(ResumeMaster, user.id)).outline)
    await change("draft", True)
    await change("different", False)
    assert "markdown" not in (await client.get("/api/master")).json()
    await refresh_due(ctx)
    assert route.call_count == 1
    await due()
    data = (await client.get("/api/master")).json()
    assert "unreviewed skill" in data["markdown"] and "Used Rust" not in data["markdown"]
    assert route.call_count == 2
    await change("contact", False)
    await due()
    assert route.call_count == 2
    await client.put("/api/master", json={"enabled": False})
    await change("real", False)
    await due()
    assert route.call_count == 2
    assert (await client.get("/api/master")).json() == {"state": "stale", "automatic": False}


async def test_missing_ids_and_revoked_facts_cannot_publish(setup):
    client, _, _, route, _ = setup
    route.mock(return_value=outline("foreign"))
    assert (await client.post("/api/master")).status_code == 502
    assert (await client.get("/api/master")).json()["state"] == "failed"

    async def withdraw(request):
        (await client.post("/api/claims/real/verify", json={"verified": False})).raise_for_status()
        return outline("real")

    route.mock(side_effect=withdraw)
    assert (await client.post("/api/master")).status_code == 409
    assert "markdown" not in (await client.get("/api/master")).json()


async def test_restrictions_and_selected_sources_bind_even_unchanged_text(setup, test_env):
    client, _, _, route, _ = setup
    factory, user, *_ = test_env
    async with factory.begin() as db:
        # A nonprinting contact anchor still restricts its interview answer.
        row = await db.get(ProfileClaim, "real")
        row.experience = {"anchor": "contact"}
    route.mock(return_value=outline("real"))
    first = (await client.post("/api/master")).raise_for_status().json()
    async with factory.begin() as db:
        parent = await db.get(ProfileClaim, "contact")
        parent.experience = {"excluded": ["private inherited phrase"]}
    assert (await client.get("/api/master")).json()["state"] == "stale"
    second = (await client.post("/api/master")).raise_for_status().json()
    assert first["markdown"] == second["markdown"]
    assert "private inherited phrase" not in route.calls.last.request.content.decode()
    version = (await client.get("/api/profile")).json()["version"]
    (
        await client.put(
            "/api/profile", json={"version": version, "preferences": {"resume_sources": ["manual"]}}
        )
    ).raise_for_status()
    assert (await client.get("/api/master")).json()["state"] == "stale"
    third = (await client.post("/api/master")).raise_for_status().json()
    assert third["markdown"] == second["markdown"] and route.call_count == 3


@pytest.mark.parametrize("success", [True, False])
@pytest.mark.parametrize("test_env", ["concurrent"], indirect=True)
async def test_foreground_joins_worker_without_resubmitting(setup, test_env, monkeypatch, success):
    client, _, _, route, _ = setup
    factory, user, _, cfg = test_env
    started, joined = asyncio.Event(), asyncio.Event()
    original = master.join

    async def joining(db, *args):
        assert not db.in_transaction()
        joined.set()
        return await original(db, *args)

    async def paid(request):
        started.set()
        await joined.wait()
        return outline("real") if success else httpx.Response(500)

    monkeypatch.setattr(master, "join", joining)
    monkeypatch.setattr(master, "POLL_SECONDS", 0.05)
    route.mock(side_effect=paid)
    (await client.put("/api/master", json={"enabled": True})).raise_for_status()
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        group.create_task(refresh_due({"factory": factory, "settings": cfg}))
        await started.wait()
        assert (await client.get("/api/master")).json()["state"] == "building"
        result = await client.post("/api/master")
    assert route.call_count == 1
    if success:
        assert result.raise_for_status().json()["unclassified"] == 1
        async with factory() as db:
            rows, *_ = await library(db, user.id)
            assert await master.unclassified_count(db, user.id, rows, cfg) == 1
    else:
        assert result.status_code == 409
        assert (await client.get("/api/master")).json()["state"] == "failed"


async def test_join_timeout_keeps_owner_and_expired_lease_allows_manual_retry(
    setup, test_env, monkeypatch
):
    client, _, _, route, _ = setup
    factory, user, _, cfg = test_env
    route.mock(return_value=outline("real"))
    (await client.post("/api/master")).raise_for_status()
    cfg.llm_deep_thinking = "medium"
    ticket = uuid.uuid4()
    async with factory.begin() as db:
        record = await db.get(ResumeMaster, user.id)
        rows, *_ = await library(db, user.id)
        record.state = "building"
        record.ticket = ticket
        record.build_revision = master.revision(rows, cfg)
        assert record.build_revision != record.revision
        record.due_at = datetime.now(UTC) + timedelta(seconds=60)
    assert master.JOIN_SECONDS == 20
    monkeypatch.setattr(master, "JOIN_SECONDS", 0.01)
    response = await client.post("/api/master")
    assert response.status_code == 409 and response.headers["retry-after"]
    assert "updating" in response.json()["detail"] and route.call_count == 1
    async with factory.begin() as db:
        record = await db.get(ResumeMaster, user.id)
        assert record.ticket == ticket
        record.due_at = datetime.now(UTC) - timedelta(seconds=1)
    assert (await client.get("/api/master")).json()["state"] == "stale"
    assert (await client.post("/api/master")).raise_for_status().json()["state"] == "ready"
    assert route.call_count == 2


async def test_late_worker_cannot_overwrite_successor(setup, test_env):
    client, _, _, route, _ = setup
    factory, user, _, cfg = test_env
    (await client.put("/api/master", json={"enabled": True})).raise_for_status()
    tickets = []

    async def takeover(request):
        async with factory.begin() as db:
            record = await db.get(ResumeMaster, user.id)
            tickets.append(record.ticket)
            if len(tickets) == 2:
                return outline("different", "real")
            record.due_at = datetime.now(UTC) - timedelta(seconds=1)
        (await client.post("/api/master")).raise_for_status()
        return outline("real")

    route.mock(side_effect=takeover)
    await refresh_due({"factory": factory, "settings": cfg})
    assert len(set(tickets)) == route.call_count == 2
    result = (await client.get("/api/master")).json()
    assert result["state"] == "ready" and result["unclassified"] == 0
    assert result["markdown"].index("Used Rust") < result["markdown"].index(ORIGINAL)


@pytest.mark.parametrize("repair", [True, False])
async def test_each_attempt_renews_timeout_and_rechecks_opt_out(setup, test_env, repair):
    client, _, _, route, _ = setup
    factory, user, _, cfg = test_env
    cfg.llm_max_retries = 1
    cfg.llm_timeout_seconds = 30
    (await client.put("/api/master", json={"enabled": True})).raise_for_status()
    leases = []

    async def attempt(request):
        async with factory.begin() as db:
            record = await db.get(ResumeMaster, user.id)
            leases.append((record.due_at.replace(tzinfo=UTC) - datetime.now(UTC)).total_seconds())
            record.due_at = datetime.now(UTC) + timedelta(seconds=5)
        if len(leases) == 1:
            return completion(invalid=True) if repair else httpx.Response(429)
        (await client.put("/api/master", json={"enabled": False})).raise_for_status()
        return httpx.Response(429) if repair else completion(invalid=True)

    route.mock(side_effect=attempt)
    result = await client.post("/api/master")
    assert result.status_code == 409
    assert len(leases) == route.call_count == 2 and all(45 < seconds <= 55 for seconds in leases)
    async with factory() as db:
        record = await db.get(ResumeMaster, user.id)
        assert not record.automatic and not record.ticket and not record.build_revision
        assert not record.due_at and not record.outline


async def test_empty_master_clears_previous_result_without_spending(setup, test_env):
    client, _, _, route, _ = setup
    factory, user, *_ = test_env
    route.mock(return_value=outline("real"))
    (await client.post("/api/master")).raise_for_status()
    for key in ("real", "different"):
        (
            await client.post(f"/api/claims/{key}/verify", json={"verified": False})
        ).raise_for_status()
    assert (await client.post("/api/master")).json() == {"state": "empty", "automatic": False}
    assert route.call_count == 1
    async with factory() as db:
        record = await db.get(ResumeMaster, user.id)
        assert record.revision is record.outline is record.usage is None


async def test_worker_retires_a_pre_migration_lease_without_spending_after_expiry(setup, test_env):
    client, _, _, route, _ = setup
    factory, user, _, cfg = test_env
    route.mock(return_value=outline("real"))
    async with factory.begin() as db:
        db.add(
            ResumeMaster(
                user_id=user.id,
                automatic=True,
                state="building",
                ticket=uuid.uuid4(),
                due_at=datetime.now(UTC) + timedelta(minutes=5),
            )
        )
    assert (await client.get("/api/master")).json()["state"] == "building"
    assert (await client.post("/api/master")).status_code == 409
    assert not route.called
    async with factory.begin() as db:
        record = await db.get(ResumeMaster, user.id)
        record.due_at = datetime.now(UTC) - timedelta(seconds=1)
    await refresh_due({"factory": factory, "settings": cfg})
    assert (await client.get("/api/master")).json() == {"state": "stale", "automatic": True}
    assert not route.called


async def test_stale_request_cannot_replace_newer_master(setup, test_env):
    client, _, _, route, _ = setup
    factory, user, _, cfg = test_env
    async with factory() as db:
        stale, *_ = await library(db, user.id)
        await db.commit()
        (
            await client.post("/api/claims/different/verify", json={"verified": False})
        ).raise_for_status()
        route.mock(return_value=outline("real"))
        latest = (await client.post("/api/master")).raise_for_status().json()
        with pytest.raises(HTTPException) as exc:
            await master.refresh(db, user, cfg, None, stale)
        assert exc.value.status_code == 409
    assert (await client.get("/api/master")).json() == latest and route.call_count == 1
