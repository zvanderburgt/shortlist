"""Offline first-run gating, real dependency injection and provider probes."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import select

from app.api.master import refresh_due
from app.db.models import ProfileClaim, ResumeMaster, User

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


async def test_setup(workspace, test_env, caplog):
    new, cfg = workspace
    async with new() as client, respx.mock(assert_all_called=False) as router:
        for path in ("me", "healthz", "connection", "claims", "profile", "experience/workspace"):
            assert (await client.get("/api/" + path)).status_code == 200
        assert (await client.get("/api/jobs")).json() == []
        assert (await client.get("/api/ops/llm-usage")).status_code == 428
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
        assert (await client.get("/api/profile")).status_code == 200
        assert (await client.get("/api/jobs")).status_code == 200


async def test_unlimited_caps_persist_and_count_usage(workspace):
    new, _ = workspace
    caps = dict(
        max_daily_requests=None, max_daily_tokens=None, daily_usd_cap=None, monthly_usd_cap=None
    )
    async with new() as client, respx.mock() as router:
        router.post(URL + "/chat/completions").mock(return_value=response({"ok": True}))
        assert (await client.post("/api/connection", json=BODY | caps)).is_success
    async with new() as client:
        saved = (await client.get("/api/connection")).json()
        ops = (await client.get("/api/ops/llm-usage")).json()
        assert saved["ready"] and ops["daily_requests"] == 2
        assert all(saved[key] is None and ops[key] is None for key in caps)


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
        assert (await client.get("/api/profile")).status_code == 200
        assert (await client.get("/api/jobs")).status_code == 200
        assert (await client.post("/api/connection", json=BODY)).status_code == 200
        assert (await client.get("/api/profile")).status_code == 200


CONSOLE = "https://opencode.ai/inference/openai/v1"
LIST = "https://opencode.ai/inference/v1/models"
DISCOVER = "/api/connection/models"
ASTRA = "gpt-6.3-astra"
FLASH = "deepseek-v4.1-flash"


def console_model(mid, inputs, outputs, *, deepseek=False):
    return {
        "id": mid,
        "type": "chat",
        "api": {"chat-completions" if deepseek else "responses": {}},
        "capabilities": {
            "temperature": False,
            "reasoning": {
                "supported": True,
                "toggle": deepseek,
                "effort": ["low", "high", "max"]
                if deepseek
                else ["low", "medium", "high", "xhigh", "max"],
            },
        },
        "cost": {
            "text": {
                "input": {"price": inputs, "overrides": [{"price": 99}]},
                "output": {"price": outputs},
            }
        },
    }


GO_ROOT = "https://opencode.ai/inference/go/"
USAGE = {"usage": {k: {"status": "ok", "percent": 12} for k in ("rolling", "weekly", "monthly")}}


async def test_go_access_and_probe(workspace):
    new, _ = workspace
    base = GO_ROOT + "openai/v1"
    body = BODY | {"llm_base_url": base, "llm_fast_model": FLASH, "llm_deep_model": FLASH}
    async with new() as client, respx.mock() as router:
        usage = router.get(GO_ROOT + "v1/usage").respond(403)
        denied = await client.post("/api/connection", json=body)
        assert denied.status_code == 502 and "subscription" in denied.text
        assert usage.calls.last.request.headers["authorization"] == "Bearer " + KEY
        limited = {"percent": 100, "status": "rate-limited"}
        usage.respond(json={"usage": USAGE["usage"] | {"weekly": limited}})
        blocked = await client.post("/api/connection", json=body)
        assert blocked.status_code == 429 and "weekly" in blocked.text
        usage.respond(json=USAGE)
        router.get(GO_ROOT + "v1/models").respond(
            json={"data": [console_model(FLASH, 1, 2, deepseek=True)]}
        )
        bad = await client.post("/api/connection", json=body | {"llm_fast_model": "absent"})
        assert bad.status_code == 422
        probe = router.post(base + "/chat/completions").mock(return_value=response({"ok": True}))
        saved = await client.post("/api/connection", json=body)
        assert saved.status_code == 200, saved.text
        assert probe.call_count == 1
        headers = probe.calls.last.request.headers
        assert headers["user-agent"].startswith("Shortlist/") and headers["x-opencode-session"]
        assert (await client.get("/api/connection")).json()["fast_source"] == "OpenCode Go"
        ops = (await client.get("/api/ops/llm-usage")).json()
        assert float(ops["daily_cost_usd"]) == 0 and ops["recent_runs"][0]["opencode_go"]


@pytest.mark.parametrize("prefix", ["", "go/"])
async def test_console_translates_text_models_and_discovery_is_read_only(workspace, prefix, caplog):
    new, cfg = workspace
    base = f"https://opencode.ai/inference/{prefix}openai/v1"
    cfg.llm_base_url = base
    cfg.llm_api_key = KEY
    cfg.llm_custom_headers_json = '{"X-Private":"private-header"}'
    data = [
        console_model(ASTRA, 8, 40),
        console_model("gpt-6.2-sol", 2, 10),
        console_model(FLASH, 0.12, 0.48, deepseek=True),
        {"type": "image", "id": "image"},
        {"id": KEY},
        {"id": "private-header"},
        {"id": "bad\nvalue"},
    ]
    async with new() as client, respx.mock() as router:
        if prefix:
            router.get(GO_ROOT + "v1/usage").respond(json=USAGE)
        route = router.get(f"https://opencode.ai/inference/{prefix}v1/models").respond(
            json={"data": data}
        )
        result = await client.post(DISCOVER, json={"llm_base_url": base})
        assert result.status_code == 200, result.text
        rows = result.json()["models"]
        assert [m["id"] for m in rows] == [ASTRA, "gpt-6.2-sol", FLASH]
        assert rows[0]["modes"] == rows[1]["modes"] == ["low", "medium", "high", "xhigh", "max"]
        assert rows[2]["modes"] == ["disabled", "enabled", "low", "high", "max"]
        if prefix:
            assert result.json()["go_usage"]["weekly"] == 12
            assert all(m["rate"] is None for m in rows)
        else:
            assert rows[2]["rate"] == {"input_per_1m": "0.12", "output_per_1m": "0.48"}
            assert rows[0]["rate"]["input_per_1m"] == "8"
            assert rows[0]["source"] == "Provider"
        assert route.calls[0].request.headers["Authorization"] == "Bearer " + KEY
        assert route.calls[0].request.headers["X-Private"] == "private-header"
        assert not (await client.get("/api/connection")).json()["ready"]
        assert len(router.calls) == (2 if prefix else 1)
        assert KEY not in result.text + caplog.text
        assert "private-header" not in result.text + caplog.text


async def test_slot_modes_save_reopen_and_job(workspace):
    new, _ = workspace
    body = BODY | {
        "llm_base_url": CONSOLE,
        "llm_fast_model": ASTRA,
        "llm_deep_model": ASTRA,
        "llm_fast_thinking": "low",
        "llm_deep_thinking": "max",
        "max_daily_tokens": 50000,
    }
    async with new() as client, respx.mock() as router:
        router.get(LIST).respond(json={"data": [console_model(ASTRA, 8, 40)]})
        post = router.post(CONSOLE + "/chat/completions").mock(
            side_effect=[
                response({"ok": True}),
                response({"ok": True}),
                response({"role_family": None, "required_skills": [], "preferred_skills": []}),
            ]
        )
        for invalid in [{"consent": False}, {"llm_fast_thinking": "none"}]:
            assert (await client.post("/api/connection", json=body | invalid)).status_code == 422
        assert not post.called
        saved = await client.post("/api/connection", json=body)
        assert saved.status_code == 200, saved.text
        async with new() as reopened:
            current = (await reopened.get("/api/connection")).json()
            assert current["llm_fast_thinking"] == "low" and current["llm_deep_thinking"] == "max"
            result = await reopened.post(DISCOVER, json={"llm_base_url": CONSOLE})
            assert result.status_code == 200
            job = await reopened.post(
                "/api/jobs/manual",
                json={"title": "Developer", "company": "A", "description": "Build APIs"},
            )
            assert job.status_code == 201, job.text
        requests = [json.loads(c.request.content) for c in post.calls]
        assert [r["reasoning_effort"] for r in requests] == ["low", "max", "low"]
        assert all("temperature" not in r and "max_tokens" not in r for r in requests)
        assert requests[0]["max_completion_tokens"] >= 1024
        assert requests[2]["max_completion_tokens"] >= requests[0]["max_completion_tokens"]


async def test_discovery_auth_endpoint_isolation_local_and_limits(workspace):
    new, cfg = workspace
    cfg.auth_mode = "passcode"
    cfg.app_passcode = "synthetic"
    cfg.llm_api_key = KEY
    cfg.llm_custom_headers_json = '{"X-Special":"private-header"}'
    url = "http://ollama:11434/v1"
    body = {"llm_base_url": url}
    async with new() as client, respx.mock() as router:
        assert (await client.post(DISCOVER, json=body)).status_code == 401
        client.headers["X-Shortlist-Passcode"] = "synthetic"
        assert (await client.post(DISCOVER, json=body)).status_code == 422
        assert not router.calls
        local = body | {"llm_keyless_local": True}
        route = router.get(url + "/models").mock(
            side_effect=[
                httpx.Response(200, json={"data": [{"id": "gpt-4o"}, {"id": "gpt-4o"}]}),
                httpx.Response(401, text=KEY),
                httpx.Response(302, headers={"location": "https://elsewhere.example/"}),
                httpx.Response(200, content=b" " * 4_000_001),
            ]
        )
        result = await client.post(DISCOVER, json=local)
        assert result.json()["models"] == [
            {"id": "gpt-4o", "source": None, "rate": None, "modes": []}
        ]
        assert "Authorization" not in route.calls[0].request.headers
        assert "X-Special" not in route.calls[0].request.headers
        for _ in range(3):
            failure = await client.post(DISCOVER, json=body | {"api_key": "new-synthetic"})
            assert failure.status_code == 502 and KEY not in failure.text
        assert route.calls[1].request.headers["Authorization"] == "Bearer new-synthetic"
        assert "X-Special" not in route.calls[1].request.headers
        assert len(router.calls) == 4


async def test_legacy_encrypted_override_defaults_to_provider_thinking(workspace, test_env):
    from app.llm.connection import cipher

    new, cfg = workspace
    factory, user, _, _ = test_env
    legacy = {
        "owner": str(user.id),
        "llm_api_key": KEY,
        "llm_base_url": URL,
        "llm_keyless_local": False,
        "llm_fast_model": "private-fast",
        "llm_deep_model": "private-deep",
        "llm_model_pricing_json": json.dumps({"private-fast": RATE, "private-deep": RATE}),
        "llm_custom_headers_json": "{}",
        "max_daily_requests": 7,
        "max_daily_tokens": 4500,
        "daily_usd_cap": "1",
        "monthly_usd_cap": "3",
    }
    async with factory.begin() as session:
        record = await session.get(User, user.id)
        record.provider_ciphertext = (
            cipher(cfg, create=True).encrypt(json.dumps(legacy).encode()).decode()
        )
    async with new() as client, respx.mock() as router:
        saved = (await client.get("/api/connection")).json()
        assert saved["ready"] and saved["max_daily_requests"] == 7
        assert saved["llm_fast_thinking"] == saved["llm_deep_thinking"] == "default"
        assert saved["fast_rate"] == RATE and KEY not in str(saved)
        assert not router.calls
        route = router.get(URL + "/models").respond(json={"data": [{"id": "private-fast"}]})
        assert (await client.post(DISCOVER, json={"llm_base_url": URL})).status_code == 200
        assert route.calls[0].request.headers["Authorization"] == "Bearer " + KEY


async def test_probe_reserves_reasoning_before_inference(workspace):
    new, _ = workspace
    body = BODY | {
        "llm_base_url": CONSOLE,
        "llm_fast_model": ASTRA,
        "llm_fast_thinking": "high",
        "max_daily_tokens": 1000,
    }
    async with new() as client, respx.mock() as router:
        router.get(LIST).respond(json={"data": [console_model(ASTRA, 8, 40)]})
        result = await client.post("/api/connection", json=body)
        assert result.status_code == 429
        assert len(router.calls) == 1 and router.calls[0].request.method == "GET"


async def test_split_credentials_equal_ids(workspace):
    new, cfg = workspace
    cfg.llm_custom_headers_json = '{"X-Fast":"private-header"}'
    second = "separate-secret"
    split = BODY | {
        "llm_deep_model": "fast",
        "deep_provider": {"llm_base_url": URL, "api_key": second},
        "deep_rate": {"input_per_1m": "7", "output_per_1m": "10"},
    }
    async with new() as client, respx.mock() as router:
        check = router.post(URL + "/chat/completions").mock(
            side_effect=[response({"ok": True}), response({"ok": True})]
        )
        saved = await client.post("/api/connection", json=split)
        assert saved.status_code == 200, saved.text
        assert check.call_count == 2
        assert check.calls[0].request.headers["X-Fast"] == "private-header"
        assert "X-Fast" not in check.calls[1].request.headers
        assert check.calls[1].request.headers["Authorization"] == "Bearer " + second
        status = await client.get("/api/connection")
        assert status.json()["deep_provider"]["has_key"]
        assert status.json()["deep_rate"] == split["deep_rate"]
        assert all(s not in status.text for s in [KEY, second, "private-header"])
        usage = (await client.get("/api/ops/llm-usage")).json()
        assert float(usage["daily_cost_usd"]) == pytest.approx(0.00097)
        listing = router.get(URL + "/models").respond(200, json={"data": [{"id": "fast"}]})
        for suffix, secret in [("", KEY), ("?slot=deep", second)]:
            result = await client.post(
                "/api/connection/models" + suffix, json={"llm_base_url": URL}
            )
            assert result.status_code == 200
            assert listing.calls.last.request.headers["Authorization"] == "Bearer " + secret
        changed = {"llm_base_url": "https://changed.example/v1"}
        assert (
            await client.post("/api/connection/models?slot=deep", json=changed)
        ).status_code == 422


async def test_independent_deep_reservation_uses_its_own_price(workspace):
    new, _ = workspace
    split = BODY | {
        "llm_deep_model": "fast",
        "deep_provider": {"llm_base_url": URL, "api_key": "other"},
        "deep_rate": {"input_per_1m": "10", "output_per_1m": "100"},
        "daily_usd_cap": "0.01",
    }
    async with new() as client, respx.mock() as router:
        route = router.post(URL + "/chat/completions").mock(return_value=response({"ok": True}))
        result = await client.post("/api/connection", json=split)
        assert result.status_code == 429
        assert (
            route.call_count == 1
            and route.calls.last.request.headers["Authorization"] == "Bearer " + KEY
        )
        assert not (await client.get("/api/connection")).json()["ready"]


async def test_migrate_split_credentials_keep_unused_and_isolate_saved_keys(workspace):
    new, cfg = workspace
    cfg.llm_custom_headers_json = '{"X-Private":"fast-header"}'
    second = "second-secret"
    third = "extra-secret"
    async with new() as client, respx.mock() as router:
        probe = router.post(URL + "/chat/completions").mock(
            side_effect=[response({"ok": True}) for _ in range(4)]
        )
        legacy = BODY | {"deep_provider": {"llm_base_url": URL, "api_key": second}}
        assert (await client.post("/api/connection", json=legacy)).status_code == 200
        status = (await client.get("/api/connection")).json()
        assert status["fast_id"] == "p1" and status["deep_id"] == "p2"
        sources = {k: {"llm_base_url": URL, "saved_id": k} for k in status["providers"]}
        sources["p3"] = {"llm_base_url": URL, "api_key": third}
        body = {k: v for k, v in BODY.items() if k not in ("llm_base_url", "api_key")}
        body.update(providers=sources, fast_id="p2", deep_id="p1")
        saved = await client.post("/api/connection", json=body)
        assert saved.status_code == 200, saved.text
        assert [c.request.headers["authorization"] for c in probe.calls] == [
            "Bearer " + k for k in (KEY, second)
        ]
        assert "x-private" not in probe.calls[1].request.headers
        assert probe.calls[0].request.headers["x-private"] == "fast-header"
        assert saved.json()["tested_ids"] == ["p1", "p2"]
        untested = body | {"fast_id": "p3", "consent": False}
        assert (await client.post("/api/connection", json=untested)).status_code == 422
        assert len(probe.calls) == 2
        activated = await client.post("/api/connection", json=untested | {"consent": True})
        assert activated.is_success
        assert len(probe.calls) == 3
        assert probe.calls.last.request.headers["authorization"] == "Bearer " + third
        listing = router.get(URL + "/models").respond(json={"data": [{"id": "any"}]})
        result = await client.post(DISCOVER, json={"llm_base_url": URL, "saved_id": "p3"})
        assert result.status_code == 200
        assert listing.calls.last.request.headers["authorization"] == "Bearer " + third
        assert "x-private" not in listing.calls.last.request.headers
        fresh = await client.post(
            DISCOVER + "?slot=deep", json={"llm_base_url": URL, "api_key": third}
        )
        assert fresh.status_code == 200
        assert "x-private" not in listing.calls.last.request.headers
        for fake in [
            {"llm_base_url": "https://other.example/v1", "saved_id": "p1"},
            {"llm_base_url": URL, "saved_id": "p9"},
        ]:
            assert (await client.post(DISCOVER, json=fake)).status_code == 422
        assert (
            await client.post("/api/connection", json=body | {"deep_id": "p4"})
        ).status_code == 422
        status = await client.get("/api/connection")
        assert all(v not in status.text for v in (KEY, second, third, "fast-header"))
        assert status.json()["deep_id"] == "p1"


async def test_discovery_reads_during_model_setup_require_auth(workspace, test_env):
    from app.jobs.discovery import store_board
    from app.jobs.schemas import ManualJob
    from app.jobs.sources import CATALOG

    new, cfg = workspace
    factory, owner, other, _ = test_env
    cfg.auth_mode = "passcode"
    cfg.app_passcode = "local-test"
    async with factory.begin() as db:
        for account in (owner, other):
            await store_board(
                db,
                account.id,
                CATALOG[0],
                {
                    "1": ManualJob(
                        title="Developer",
                        company=account.email,
                        description="React",
                        url=CATALOG[0].url + "/jobs/1",
                    )
                },
            )
    paths = ["/api/sources/listings", "/api/sources/gaps", "/api/digests", "/api/digests/history"]
    async with new() as client, respx.mock() as router:
        for path in paths:
            assert (await client.get(path)).status_code == 401
        client.headers["X-Shortlist-Passcode"] = cfg.app_passcode
        for path in paths:
            response = await client.get(path)
            assert response.is_success and other.email not in response.text
        row = (await client.get(paths[0])).json()["items"][0]
        assert row["posting"]["company"] == owner.email
        for path in (
            "/api/sources",
            "/api/sources/matching",
            "/api/sources/handled",
            "/api/digests/settings",
        ):
            assert (await client.get(path)).status_code == 428
        for path in (
            "/api/jobs/manual",
            "/api/sources/runs",
            "/api/sources/rank",
            "/api/digests/test",
        ):
            assert (await client.post(path, json={})).status_code == 428
        assert (
            await client.put(f"{paths[0]}/{row['id']}/review", json={"state": "saved"})
        ).status_code == 428
        assert not router.calls


async def test_saved_provider_changes_skip_probes_until_credentials_change(workspace):
    new, _ = workspace
    async with new() as client, respx.mock() as router:
        probe = router.post(URL + "/chat/completions").mock(return_value=response({"ok": True}))
        path = "/api/connection"
        assert (await client.post(path, json=BODY)).is_success
        changed = BODY | {
            "api_key": "",
            "consent": False,
            "llm_fast_model": "other",
            "max_daily_tokens": 12345,
        }
        result = await client.post(path, json=changed)
        assert result.is_success
        assert result.json()["max_daily_tokens"] == 12345
        assert result.json()["llm_fast_model"] == "other"
        assert (
            await client.post(path, json=changed | {"api_key": "another-key"})
        ).status_code == 422
        assert len(router.calls) == probe.call_count == 2


@pytest.mark.parametrize("automatic", [True, False])
async def test_only_deep_changes_cancel_and_schedule_master(workspace, test_env, automatic):
    new, cfg = workspace
    factory, user, *_ = test_env
    async with factory.begin() as db:
        db.add(
            ProfileClaim(
                id="fact",
                user_id=user.id,
                category="project",
                provenance="owner",
                claim_text="Wrote tests.",
                employer_or_context="Studio",
                verified_by_user=True,
            )
        )
    body = BODY | {"max_daily_tokens": 200000, "max_daily_requests": 30}
    fast = body | {"llm_fast_model": "new-fast", "deep_rate": RATE | {"input_per_1m": "2"}}
    deep = fast | {"llm_deep_model": "new-deep"}
    path = "/api/connection"
    ctx = {"factory": factory, "settings": cfg}
    async with new() as client, respx.mock() as router:
        route = router.post(URL + "/chat/completions").mock(return_value=response({"ok": True}))
        (await client.post(path, json=body)).raise_for_status()
        (await client.put("/api/master", json={"enabled": automatic})).raise_for_status()
        route.reset()
        outline = {"stories": [{"focus": "quality", "source_ids": ["fact"]}]}

        async def change_during_request(request):
            async with factory() as db:
                active = await db.get(ResumeMaster, user.id)
                assert active.ticket and active.build_revision
            (await client.post(path, json=fast)).raise_for_status()
            async with factory() as db:
                unchanged = await db.get(ResumeMaster, user.id)
                assert unchanged.ticket == active.ticket
                assert unchanged.build_revision == active.build_revision
            (await client.post(path, json=deep)).raise_for_status()
            async with factory() as db:
                invalidated = await db.get(ResumeMaster, user.id)
                assert invalidated.ticket is invalidated.build_revision is None
                assert invalidated.state == ("pending" if automatic else "stale")
                assert bool(invalidated.due_at) == automatic
            return response(outline)

        route.mock(side_effect=change_during_request)
        assert (await client.post("/api/master")).status_code == 409
        assert "markdown" not in (await client.get("/api/master")).json()
        await refresh_due(ctx)
        assert route.call_count == 1

        async def fast_only(request):
            (
                await client.post(path, json=deep | {"llm_fast_model": "changed-fast"})
            ).raise_for_status()
            return response(outline)

        route.mock(side_effect=fast_only)
        if automatic:
            async with factory.begin() as db:
                pending = await db.get(ResumeMaster, user.id)
                pending.due_at = datetime.now(UTC) - timedelta(seconds=1)
            await refresh_due(ctx)
            await refresh_due(ctx)
        ready = (await client.post("/api/master")).raise_for_status().json()
        assert ready["state"] == "ready" and ready["unclassified"] == 0
        assert json.loads(route.calls.last.request.content)["model"] == "new-deep"
        assert route.call_count == 2
        (await client.post(path, json=deep | {"llm_fast_model": "other"})).raise_for_status()
        assert (await client.post("/api/master")).json() == ready
        assert route.call_count == 2
        (await client.post(path, json=deep | {"llm_deep_thinking": "high"})).raise_for_status()
        assert "markdown" not in (await client.get("/api/master")).json()
        route.mock(side_effect=None, return_value=response({"ok": True}))
        (await client.post(path, json=deep | {"api_key": "changed-key"})).raise_for_status()
        assert "markdown" not in (await client.get("/api/master")).json()


async def test_save_cannot_overwrite_a_connection_changed_during_probes(workspace):
    new, _ = workspace
    async with new() as client, respx.mock() as router:
        saved = False

        async def probe(request):
            nonlocal saved
            if not saved:
                saved = True
                newer = BODY | {"llm_deep_model": "winner"}
                (await client.post("/api/connection", json=newer)).raise_for_status()
            return response({"ok": True})

        router.post(URL + "/chat/completions").mock(side_effect=probe)
        assert (await client.post("/api/connection", json=BODY)).status_code == 409
        assert (await client.get("/api/connection")).json()["llm_deep_model"] == "winner"
