"""Exercise master reuse, withdrawal and the actual worker with mocked Deep requests."""

import json
from datetime import UTC, datetime, timedelta

from app.api.master import refresh_due
from app.db.models import ResumeMaster
from tests.test_drafting import outline
from tests.test_variants import ORIGINAL
from tests.test_variants import setup as setup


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
    assert ORIGINAL in data["markdown"] and "Used Rust" in data["markdown"]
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
