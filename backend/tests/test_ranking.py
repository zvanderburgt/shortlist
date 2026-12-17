import json
from unittest.mock import Mock

import httpx
import pytest
import respx
from sqlalchemy import select

from app.db.models import Embedding, LlmRun, ProfileClaim, User
from app.jobs import embeddings, ranking
from app.jobs.discovery import check_sources, store_board
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG
from tests.conftest import _make_client_for_user

URL = "/api/sources/matching"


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
                "Plumber",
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
    encode = Mock(side_effect=AssertionError("no downloads"))
    monkeypatch.setattr(embeddings.local_model, "encode", encode)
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
        assert not mock.calls and not encode.called
        assert (await ranking.rank(factory, other.id))["count"] == 0


async def test_local_cache_and_failure(test_env, monkeypatch):
    factory, owner, _, settings = test_env
    await seed(factory, owner)
    encode = Mock(side_effect=lambda texts: [[1.0] * 64 for text in texts])
    monkeypatch.setattr(embeddings.local_model, "encode", encode)
    async with _make_client_for_user(factory, owner, settings) as client:
        await profile(client)
        assert (await client.put(URL, json={"mode": "local"})).is_success
        assert (await ranking.rank(factory, owner.id))["computed"] == 4
        assert (await ranking.rank(factory, owner.id))["computed"] == 0
        encode.assert_called_once()
        await client.put("/api/profile", json={"preferences": {"target_roles": ["Chef"]}})
        encode.side_effect = OSError("offline")
        result = await ranking.rank(factory, owner.id)
        assert result["fallback"] == "embedding_unavailable"
        for row in (await client.get("/api/sources/listings")).json()["items"]:
            assert row["fit_detail"]["rules"] == row["fit"]


async def test_cloud_consent_privacy_and_accounting(test_env, tmp_path):
    factory, owner, other, settings = test_env
    settings.provider_key_dir = tmp_path
    await seed(factory, owner)
    calls = []

    def respond(req):
        assert req.headers["authorization"] == "Bearer separate"
        texts = json.loads(req.content)["input"]
        calls.append(texts)
        return httpx.Response(
            200,
            json={
                "usage": {"total_tokens": 100},
                "data": [
                    {"index": i, "embedding": [1.0, 2.0]} for i in reversed(range(len(texts)))
                ],
            },
        )

    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        api = mock.post(embeddings.ENDPOINTS["go"]).mock(side_effect=respond)
        await profile(client)
        state = (await client.get(URL)).json()
        body = dict(
            mode="cloud", key="separate", provider="go", price=0.02, approved_hash=state["hash"]
        )
        assert (await client.put(URL, json=body)).status_code == 409
        body["consent"] = True
        assert (await client.put(URL, json=body | {"approved_hash": "stale"})).status_code == 409
        assert not api.called
        saved = await client.put(URL, json=body)
        assert saved.json()["dimensions"] == 2 and "separate" not in saved.text
        assert calls == [["Shortlist connection test"]]
        result = await ranking.rank(factory, owner.id, settings)
        assert result["compared"] == 3 and result["computed"] == 4
        assert state["preview"] in calls[1]
        assert all(
            word not in str(calls)
            for word in ["@example", "draft secret", "private header", "Senior Warehouse"]
        )
        assert (await ranking.rank(factory, owner.id, settings))["computed"] == 0
        async with factory() as db:
            user = await db.get(User, owner.id)
            assert user.embedding_secret and "separate" not in user.embedding_secret
            assert not await db.scalar(select(Embedding).where(Embedding.user_id == other.id))
            logs = list(await db.scalars(select(LlmRun)))
            assert len(logs) == 2 and all(
                row.input_tokens == 100 and row.cost_usd > 0 for row in logs
            )
        await client.put("/api/profile", json={"preferences": {"target_roles": ["Chef"]}})
        assert (await ranking.rank(factory, owner.id, settings))["fallback"] == "review_profile"
        assert len(calls) == 2
        await client.put(URL, json={"mode": "off"})
        async with factory() as db:
            assert not (await db.get(User, owner.id)).embedding_secret


async def test_budget_and_failed_probe(test_env, tmp_path):
    factory, owner, _, settings = test_env
    settings.provider_key_dir = tmp_path
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        await profile(client)
        api = mock.post(embeddings.ENDPOINTS["openai"]).respond(200, json={"data": []})
        body = dict(
            mode="cloud",
            key="test",
            price=1,
            consent=True,
            approved_hash=(await client.get(URL)).json()["hash"],
        )
        settings.max_daily_tokens = 1
        assert (await client.put(URL, json=body)).status_code == 429
        assert not api.called
        settings.max_daily_tokens = 10000
        assert (await client.put(URL, json=body)).status_code == 502
        assert (await client.get(URL)).json()["config"]["mode"] == "off"


@pytest.mark.parametrize("vector", [[0, 0], [1, float("nan")], [1, 2, 3], []])
def test_vector_validation(vector):
    with pytest.raises(ValueError):
        embeddings.unit(vector, 2)


async def test_saved_budget_blocks_worker_before_send(test_env, tmp_path):
    from app.llm.errors import BudgetExceededError
    from app.llm.vault import cipher

    factory, owner, _, settings = test_env
    settings.provider_key_dir = tmp_path
    async with factory.begin() as db:
        user = await db.get(User, owner.id)
        user.provider_ciphertext = (
            cipher(settings, create=True)
            .encrypt(json.dumps({"owner": str(owner.id), "max_daily_tokens": 1}).encode())
            .decode()
        )
    async with respx.mock() as mock:
        with pytest.raises(BudgetExceededError):
            await embeddings.cloud(
                factory,
                settings,
                owner.id,
                dict(provider="go", price=0.02, model="text-embedding-3-small"),
                "test",
                ["hello"],
            )
        assert not mock.calls


async def test_cloud_reuses_saved_go_connection(test_env, tmp_path):
    from app.llm.pricing import GO_URL
    from app.llm.vault import cipher

    factory, owner, _, settings = test_env
    settings.provider_key_dir = tmp_path
    await seed(factory, owner)
    saved_payload = {
        "owner": str(owner.id),
        "llm_base_url": GO_URL,
        "llm_api_key": "go-saved-secret",
        "provider_library": {
            "fast_id": "p1",
            "deep_id": "p1",
            "providers": {
                "p1": {
                    "llm_base_url": GO_URL,
                    "llm_api_key": "go-saved-secret",
                    "llm_keyless_local": False,
                    "llm_custom_headers_json": "{}",
                    "llm_model_pricing_json": "{}",
                    "plan_slot": None,
                },
                "p2": {
                    "llm_base_url": "https://chatgpt.com/backend-api/codex",
                    "plan_slot": "deep",
                    "llm_api_key": "",
                    "llm_keyless_local": False,
                    "llm_custom_headers_json": "{}",
                    "llm_model_pricing_json": "{}",
                },
                "p3": {
                    "llm_base_url": "http://localhost:11434/v1",
                    "llm_api_key": "",
                    "llm_keyless_local": True,
                    "llm_custom_headers_json": "{}",
                    "llm_model_pricing_json": "{}",
                    "plan_slot": None,
                },
            },
        },
    }
    async with factory.begin() as db:
        user = await db.get(User, owner.id)
        user.provider_ciphertext = (
            cipher(settings, create=True).encrypt(json.dumps(saved_payload).encode()).decode()
        )

    calls = []

    def respond(req):
        assert req.headers["authorization"] == "Bearer go-saved-secret"
        texts = json.loads(req.content)["input"]
        calls.append(texts)
        return httpx.Response(
            200,
            json={
                "usage": {"total_tokens": 50},
                "data": [{"index": i, "embedding": [1.0, 2.0]} for i in range(len(texts))],
            },
        )

    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        mock.post(embeddings.ENDPOINTS["go"]).mock(side_effect=respond)
        await profile(client)
        state = (await client.get(URL)).json()
        assert state["connections"] == [{"id": "p1", "provider": "go", "slots": ["fast", "deep"]}]

        # Mismatched provider or passing both saved_id and key is rejected.
        bad_provider = dict(
            mode="cloud",
            provider="openai",
            model="text-embedding-3-small",
            price=0.02,
            saved_id="p1",
            consent=True,
            approved_hash=state["hash"],
        )
        assert (await client.put(URL, json=bad_provider)).status_code == 422
        both = dict(
            mode="cloud",
            provider="go",
            model="text-embedding-3-small",
            price=0.02,
            saved_id="p1",
            key="extra-key",
            consent=True,
            approved_hash=state["hash"],
        )
        assert (await client.put(URL, json=both)).status_code == 422

        body = dict(
            mode="cloud",
            provider="go",
            model="text-embedding-3-small",
            price=0.02,
            saved_id="p1",
            consent=True,
            approved_hash=state["hash"],
        )
        saved = await client.put(URL, json=body)
        assert saved.is_success
        assert saved.json()["saved_id"] == "p1"
        assert "go-saved-secret" not in saved.text
        assert calls == [["Shortlist connection test"]]

        async with factory() as db:
            user = await db.get(User, owner.id)
            assert user.embedding_secret is None

        result = await ranking.rank(factory, owner.id, settings)
        assert result["compared"] == 3 and result["computed"] == 4

        # Removing the saved connection stops future cloud calls cleanly.
        async with factory.begin() as db:
            user = await db.get(User, owner.id)
            user.provider_ciphertext = None
        await client.put(
            "/api/profile", json={"preferences": {"target_roles": ["Warehouse Supervisor"]}}
        )
        # Keep hash matching by adding a new uncached job text: change listing title.
        new_hash = (await client.get(URL)).json()["hash"]
        async with factory.begin() as db:
            user = await db.get(User, owner.id)
            user.matching = {**user.matching, "approved_hash": new_hash}
        fallback = await ranking.rank(factory, owner.id, settings)
        assert fallback["fallback"] == "embedding_unavailable"
        assert len(calls) == 2
