"""Offline first-run gating, real dependency injection and provider probes."""

import json

import httpx
import pytest
import respx
from sqlalchemy import select

from app.api.deps import get_db_session_factory
from app.config import get_settings
from app.db.models import User
from app.db.session import get_db
from app.main import create_app

URL = "https://opencode.example/inference/go/openai/v1"
RATE = {"input_per_1m": "1.5", "output_per_1m": "2"}
KEY = "synthetic-private-value"
BODY = {
    "llm_base_url": URL,
    "api_key": KEY,
    "llm_fast_model": "fast",
    "llm_deep_model": "deep",
    "fast_rate": RATE,
    "deep_rate": RATE,
    "max_daily_tokens": 9000,
    "max_daily_requests": 10,
    "daily_usd_cap": "1.25",
    "monthly_usd_cap": "9.50",
    "consent": True,
}


def response(data):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(data)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10},
        },
    )


@pytest.fixture
def workspace(test_env, tmp_path):
    factory, user, _, cfg = test_env
    cfg.default_user_email = user.email
    cfg.llm_api_key = ""
    cfg.max_daily_requests = 0
    cfg.provider_key_dir = tmp_path
    cfg.app_master_key = ""

    async def db():
        async with factory() as session:
            yield session

    def new():
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: cfg
        app.dependency_overrides[get_db_session_factory] = lambda: factory
        app.dependency_overrides[get_db] = db
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    return new, cfg


async def test_setup(workspace, test_env, caplog):
    new, cfg = workspace
    async with new() as client, respx.mock(assert_all_called=False) as router:
        for path in ("me", "healthz", "connection"):
            assert (await client.get("/api/" + path)).status_code == 200
        for path in ("profile", "claims", "jobs", "ops/llm-usage"):
            assert (await client.get("/api/" + path)).status_code == 428
        for change in [
            {"consent": False},
            {"api_key": "replace-with-your-api-key"},
            {"max_daily_requests": 0},
            {"max_daily_tokens": 0},
            {"monthly_usd_cap": 0},
            {"llm_base_url": "https://user:secret@example.test"},
            {"deep_rate": {}},
        ]:
            invalid = await client.post("/api/connection", json=BODY | change)
            assert invalid.status_code == 422
            assert KEY not in invalid.text
        assert not router.calls
        route = router.post(URL + "/chat/completions").mock(return_value=response({"ok": True}))
        result = await client.post("/api/connection", json=BODY)
        assert result.status_code == 200, result.text
        assert result.json()["ready"] and KEY not in result.text
        assert [json.loads(c.request.content)["model"] for c in route.calls] == ["fast", "deep"]
        assert all(c.request.headers["Authorization"] == "Bearer " + KEY for c in route.calls)
        assert KEY not in caplog.text
    factory, user, _, _ = test_env
    async with factory() as session:
        token = await session.scalar(select(User.provider_ciphertext).where(User.id == user.id))
        assert token and KEY not in token
    assert (cfg.provider_key_dir / "provider.key").stat().st_mode & 0o777 == 0o600
    async with new() as client, respx.mock() as router:
        saved = await client.get("/api/connection")
        assert saved.json()["ready"] and KEY not in saved.text
        assert (await client.get("/api/profile")).status_code == 200
        route = router.post(URL + "/chat/completions").mock(
            return_value=response(
                {"role_family": None, "required_skills": [], "preferred_skills": []}
            )
        )
        job = await client.post(
            "/api/jobs/manual",
            json={"title": "Developer", "company": "A", "description": "Build APIs"},
        )
        assert job.status_code == 201, job.text
        assert json.loads(route.calls[0].request.content)["model"] == "fast"
        ops = (await client.get("/api/ops/llm-usage")).json()
        assert ops["daily_requests"] == 3 and ops["max_daily_requests"] == 10
        assert float(ops["daily_cost_usd"]) == pytest.approx(0.00051)
        assert KEY not in str(ops)
        changed = BODY | {"llm_base_url": URL + "/different", "api_key": ""}
        assert (await client.post("/api/connection", json=changed)).status_code == 422
        assert len(router.calls) == 1
    cfg.provider_key_dir = cfg.provider_key_dir / "missing"
    async with new() as client:
        assert not (await client.get("/api/connection")).json()["ready"]
        assert (await client.get("/api/profile")).status_code == 428


async def test_keyless_and_failure_atomicity(workspace):
    new, cfg = workspace
    cfg.llm_api_key = "previous-key"
    cfg.llm_custom_headers_json = '{"X-Test":"previous-header"}'
    cfg.max_daily_requests = 3
    local = BODY | {
        "llm_keyless_local": True,
        "llm_base_url": "http://ollama:11434/v1",
        "llm_fast_model": "deep",
        "api_key": "",
    }
    async with new() as client, respx.mock() as router:
        info = await client.get("/api/connection")
        assert info.json()["ready"] and "previous" not in info.text and not router.calls
        assert (
            await client.post("/api/connection", json=local | {"llm_base_url": URL})
        ).status_code == 422
        route = router.post(local["llm_base_url"] + "/chat/completions").mock(
            side_effect=[httpx.Response(401, text="private-response"), response({"ok": True})]
        )
        bad = await client.post("/api/connection", json=local)
        assert bad.status_code == 502 and "private-response" not in bad.text
        assert (await client.get("/api/connection")).json()["llm_base_url"] == URL
        assert (await client.post("/api/connection", json=local)).status_code == 200
        assert len(route.calls) == 2
        for call in route.calls:
            assert "Authorization" not in call.request.headers
            assert "X-Test" not in call.request.headers


async def test_connection_requires_app_auth_and_counts_each_test(workspace):
    new, cfg = workspace
    cfg.auth_mode = "passcode"
    cfg.app_passcode = "synthetic"
    async with new() as client, respx.mock() as router:
        assert (await client.get("/api/connection")).status_code == 401
        assert (await client.post("/api/connection", json=BODY)).status_code == 401
        client.headers["X-Shortlist-Passcode"] = "synthetic"
        route = router.post(URL + "/chat/completions").mock(return_value=response({"ok": True}))
        assert (
            await client.post("/api/connection", json=BODY | {"max_daily_requests": 1})
        ).status_code == 429
        assert route.call_count == 1
        assert not (await client.get("/api/connection")).json()["ready"]


async def test_provider_rejection_requires_reconnect(workspace):
    new, cfg = workspace
    cfg.llm_api_key = KEY
    cfg.max_daily_requests = 10
    async with new() as client, respx.mock() as router:
        router.post(URL + "/chat/completions").mock(
            side_effect=[httpx.Response(401), response({"ok": True}), response({"ok": True})]
        )
        job = await client.post(
            "/api/jobs/manual",
            json={"title": "Developer", "company": "A", "description": "Build APIs"},
        )
        assert job.status_code == 428
        assert not (await client.get("/api/connection")).json()["ready"]
        assert (await client.get("/api/profile")).status_code == 428
        assert (await client.post("/api/connection", json=BODY)).status_code == 200
        assert (await client.get("/api/profile")).status_code == 200
