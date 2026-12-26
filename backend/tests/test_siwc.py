"""Offline authorization, loopback callback, catalog and streaming integration."""

import asyncio
import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from app.api.connection import Probe
from app.llm import plan, siwc
from app.llm.connection import Connection, candidate
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient
from tests.test_connection import BODY, KEY, URL, response

PATH = "/api/connection/chatgpt/deep"
ACCESS = "synthetic-plan-token"
REFRESH = "synthetic-refresh-token"
CLIENT = "oaiapp_test"
MODELS = siwc.RESOURCE + "/models"
RESPONSES = siwc.RESOURCE + "/responses"
SPLIT = BODY | {
    "deep_provider": {"chatgpt": True},
    "llm_deep_model": "fast",
    "max_daily_tokens": 100000,
}


def tokens():
    return dict(scope=siwc.SCOPES, access_token=ACCESS, refresh_token=REFRESH, expires_in=3600)


def sse(content='{"ok":true}', end="response.completed", usage=None):
    events = [
        {"type": "response.output_text.delta", "delta": part} for part in (content[:3], content[3:])
    ]
    if end:
        events.append(
            {"type": end, "response": {"usage": usage or {"input_tokens": 50, "output_tokens": 12}}}
        )
    return httpx.Response(
        200,
        text="".join("data: " + json.dumps(e) + "\n\n" for e in events),
        headers={"content-type": "text/event-stream"},
    )


async def callback(state):
    reader, writer = await asyncio.open_connection("127.0.0.1", 1455)
    writer.write(
        (
            f"GET /auth/callback?state={state}&code=secretcode&client_id={CLIENT} HTTP/1.1\r\n"
            "Host: 127.0.0.1:1455\r\n\r\n"
        ).encode()
    )
    await writer.drain()
    result = await reader.read()
    writer.close()
    return result


@pytest.mark.parametrize(
    "manual",
    [
        None,
        "https://test",
        "http://100.72.33.9:8080",
        "http://[fd7a:115c:a1e0::1]:8080",
        "http://home-server.tail123.ts.net:8080",
        "http://192.168.1.50:8080",
        "http://shortlist.home.arpa",
    ],
)
async def test_loopback_and_split_plan(workspace, test_env, caplog, manual):
    new, cfg = workspace
    if manual in ("http://192.168.1.50:8080", "http://shortlist.home.arpa"):
        cfg.chatgpt_http_origin = manual
    _, user, _, _ = test_env
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    async with new() as client, respx.mock() as router:
        headers = {"Origin": manual, "Host": urlsplit(manual).netloc} if manual else {}
        start = await client.post(PATH + "/start", json={}, headers=headers)
        params = parse_qs(urlsplit(start.json()["authorization_url"]).query)
        assert params["client_id"] == [siwc.DYNAMIC]
        assert params["redirect_uri"] == [siwc.REDIRECT]
        assert params["resource"] == [siwc.RESOURCE]
        assert b"400 Bad Request" in await callback("wrong")
        identity = jwt.encode(
            dict(
                iss=siwc.ISSUER,
                sub="subject",
                aud=CLIENT,
                nonce=params["nonce"][0],
                exp=time.time() + 300,
            ),
            private,
            algorithm="RS256",
            headers={"kid": "mock"},
        )
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
        router.get(siwc.JWKS).respond(200, json={"keys": [jwk | {"kid": "mock"}]})
        exchange = router.post(siwc.TOKEN).respond(200, json=tokens() | {"id_token": identity})
        if manual:
            url = (
                f"{siwc.REDIRECT}?state={params['state'][0]}&code=secretcode&client_id={CLIENT}"
                "&iss=https%3A%2F%2Fauth.openai.com&scope=openid+email"
            )
            body = {"url": url, "proof": start.json()["manual_proof"]}
            path = PATH + "/callback"
            for change in [
                {"proof": "x" * 43},
                {"url": url + "&code=other"},
                {"url": url.replace("auth.openai.com", "invalid.example")},
                {"url": url.replace("state=", "state=x")},
            ]:
                rejected = await client.post(path, json=body | change, headers=headers)
                assert rejected.status_code in (400, 403) and "secretcode" not in rejected.text
            assert (await client.post(path, json=body)).status_code == 403
            changed = {"Origin": "http://100.72.33.9:8081", "Host": "100.72.33.9:8081"}
            assert (await client.post(path, json=body, headers=changed)).status_code == 403
            other = path.replace("/deep/", "/fast/")
            assert (await client.post(other, json=body, headers=headers)).status_code == 403
            assert not exchange.called
            assert (await client.post(path, json=body, headers=headers)).status_code == 200
            assert (await client.post(path, json=body, headers=headers)).status_code == 409
            assert exchange.call_count == 1 and body["proof"] not in caplog.text
        else:
            assert "manual_proof" not in start.json()
            assert b"200 OK" in await callback(params["state"][0])
        form = parse_qs(exchange.calls.last.request.content.decode())
        assert form["client_id"] == [CLIENT] and "client_secret" not in form
        verifier = form["code_verifier"][0]
        digest = hashlib.sha256(verifier.encode()).digest()
        assert params["code_challenge"] == [base64.urlsafe_b64encode(digest).decode().rstrip("=")]
        status = await client.get(PATH)
        assert status.json()["welcome"] and status.json()["connected"]
        assert not (await client.get(PATH)).json().get("welcome")
        grant = siwc.Grant(cfg, user.id, "deep")
        assert grant.path.stat().st_mode & 0o777 == 0o600
        assert ACCESS.encode() not in grant.path.read_bytes()
        with pytest.raises(HTTPException):
            await siwc.verify_id(identity, CLIENT, "bad", None)
        catalog = router.get(MODELS).respond(
            200,
            json={
                "models": [
                    {"visibility": "hide", "slug": "hidden", "display_name": "Hidden"},
                    {
                        "visibility": "list",
                        "slug": "fast",
                        "display_name": "Astra",
                        "supported_reasoning_levels": [{"effort": "high"}],
                    },
                ]
            },
        )
        result = await client.post("/api/connection/models?slot=deep", json={"chatgpt": True})
        assert [row["display_name"] for row in result.json()["models"]] == ["Astra"]
        bad = await client.post("/api/connection", json=SPLIT | {"llm_deep_model": "hidden"})
        assert bad.status_code == 422
        fast = router.post(URL + "/chat/completions").mock(return_value=response({"ok": True}))
        deep = router.post(RESPONSES).mock(return_value=sse())
        saved = await client.post("/api/connection", json=SPLIT | {"llm_deep_thinking": "high"})
        assert saved.status_code == 200, saved.text
        assert saved.json()["deep_source"] == "ChatGPT plan"
        assert fast.calls.last.request.headers["Authorization"] == "Bearer " + KEY
        assert catalog.calls.last.request.headers["Authorization"] == "Bearer " + ACCESS
        assert deep.calls.last.request.headers["Authorization"] == "Bearer " + ACCESS
        body = json.loads(deep.calls.last.request.content)
        assert body["reasoning"] == {"effort": "high"}
        assert body["model"] == "fast" and body["store"] is False and body["stream"] is True
        assert set(body) == {"model", "store", "stream", "input", "instructions", "reasoning"}
        usage = (await client.get("/api/ops/llm-usage")).json()
        assert usage["daily_requests"] == 2 and usage["daily_tokens"] == 172
        assert float(usage["daily_cost_usd"]) == pytest.approx(0.00017)
        assert usage["recent_runs"][0]["task_type"] == "connection_test"
        assert [(r["slot"], r["chatgpt"]) for r in usage["recent_runs"]] == [
            ("deep", True),
            ("fast", False),
        ]
        assert all(
            v not in status.text + saved.text + caplog.text
            for v in (identity, ACCESS, REFRESH, "secretcode", verifier)
        )
        router.get(siwc.METADATA).respond(
            200, json={"issuer": siwc.ISSUER, "revocation_endpoint": siwc.REVOKE}
        )
        router.post(siwc.REVOKE).respond(200)
        assert (await client.post(PATH + "/disconnect", json={})).json()["revoked"]
        assert not (await client.get("/api/connection")).json()["ready"]
        url, _ = siwc.authorization(cfg, grant.read())
        assert parse_qs(urlsplit(url).query)["client_id"] == [CLIENT]
        assert "access_token" not in grant.read()


async def test_rotation_and_repair(workspace, test_env):
    _, cfg = workspace
    factory, user, _, _ = test_env
    grant = siwc.Grant(cfg, user.id, "deep")
    grant.save(
        tokens() | dict(client_id=CLIENT, expires=0, earliest=0, renew_until=time.time() + 90)
    )
    async with respx.mock() as router:
        refresh = router.post(siwc.TOKEN).respond(200, json=tokens() | {"refresh_token": "rotated"})
        assert await asyncio.gather(grant.token(), grant.token()) == [ACCESS, ACCESS]
        assert refresh.call_count == 1 and grant.read()["refresh_token"] == "rotated"
        route = router.post(RESPONSES).mock(
            side_effect=[httpx.Response(503), sse("invalid"), sse()]
        )
        settings = candidate(cfg, Connection.model_validate(SPLIT))
        settings.llm_max_retries = 1
        ledger = LlmBudgetLedger(factory, settings)
        client = OpenAICompatClient(settings, ledger, sleep_fn=lambda _: asyncio.sleep(0))
        result = await client.complete_structured(
            user_id=user.id,
            slot="deep",
            task_type="tailor",
            response_schema=Probe,
            messages=[{"role": "system", "content": "test"}],
        )
        assert result.repair_used and result.attempts == 3 and not result.cost_usd
        assert all(c.request.headers["Authorization"] == "Bearer " + ACCESS for c in route.calls)
        assert json.loads(route.calls.last.request.content)["input"][0]["role"] == "developer"
        grant.save(grant.read() | {"expires": 0})
        refresh.respond(400, json={"error": "invalid_grant"})
        with pytest.raises(HTTPException) as exc:
            await grant.token()
        assert exc.value.status_code == 428 and grant.read()["client_id"] == CLIENT
        assert "refresh_token" not in grant.read()


@pytest.mark.parametrize("end", ["response.failed", "response.incomplete", "error", None])
async def test_stream_requires_completion(end):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: sse(end=end))) as client:
        with pytest.raises(HTTPException) as exc:
            await plan.stream(client, ACCESS, {})
        assert exc.value.status_code == 502


@pytest.mark.parametrize("shared", [True, False])
async def test_both_plan_slots(workspace, test_env, shared):
    new, cfg = workspace
    _, user, _, _ = test_env
    for slot in ("fast", "deep"):
        grant = siwc.Grant(cfg, user.id, slot)
        grant.save(
            tokens()
            | dict(
                client_id=CLIENT + slot,
                access_token=ACCESS + slot,
                expires=time.time() + 3600,
                earliest=0,
                renew_until=time.time() + 9000,
            )
        )
    body = SPLIT | {
        "chatgpt": True,
        "api_key": "",
        "llm_base_url": "",
        "deep_provider": None if shared else {"chatgpt": True},
    }
    async with new() as client, respx.mock() as router:
        listing = router.get(MODELS).respond(
            200, json={"models": [{"slug": "fast", "display_name": "Astra", "visibility": "list"}]}
        )
        route = router.post(RESPONSES).mock(side_effect=[sse(), sse()])
        saved = await client.post("/api/connection", json=body)
        assert saved.status_code == 200, saved.text
        for request in [listing, route]:
            expected = ["fast"] if shared else ["fast", "deep"]
            assert [c.request.headers["Authorization"] for c in request.calls] == [
                "Bearer " + ACCESS + slot for slot in expected
            ]
        assert (await client.get("/api/connection")).json()["ready"]
        assert float((await client.get("/api/ops/llm-usage")).json()["daily_cost_usd"]) == 0


@pytest.mark.parametrize("status", [401, 403, 429])
async def test_plan_rejection_never_falls_back(workspace, test_env, status):
    _, cfg = workspace
    factory, user, _, _ = test_env
    grant = siwc.Grant(cfg, user.id, "deep")
    grant.save(
        tokens()
        | dict(
            client_id=CLIENT, expires=time.time() + 3600, earliest=0, renew_until=time.time() + 9000
        )
    )
    settings = candidate(cfg, Connection.model_validate(SPLIT))
    settings.llm_max_retries = 2
    ledger = LlmBudgetLedger(factory, settings)
    client = OpenAICompatClient(settings, ledger)
    async with respx.mock() as router:
        router.post(RESPONSES).respond(status, json={"detail": ACCESS})
        with pytest.raises(HTTPException) as exc:
            await client.complete_structured(
                user_id=user.id,
                slot="deep",
                task_type="tailor",
                response_schema=Probe,
                messages=[{"role": "user", "content": "test"}],
            )
        assert ACCESS not in exc.value.detail and "ChatGPT" in exc.value.detail
        assert router.calls.call_count == 1
        assert (await ledger.get_usage_snapshot(user.id)).daily_requests == 1


async def test_manual_attempt_binding_denial_and_expiry(workspace, test_env, caplog):
    new, cfg = workspace
    _, user, other, _ = test_env
    path = PATH + "/callback"
    headers = {"Origin": "http://localhost:8080", "Host": "localhost:8080"}
    async with new() as client, respx.mock() as router:

        async def begin():
            start = await client.post(PATH + "/start", headers=headers, json={})
            assert start.headers["cache-control"] == "no-store"
            data = start.json()
            proof = data["manual_proof"]
            assert proof not in data["authorization_url"] + (await client.get(PATH)).text
            state = parse_qs(urlsplit(data["authorization_url"]).query)["state"][0]
            return {"url": f"{siwc.REDIRECT}?state={state}", "proof": proof}

        old = await begin()
        current = await begin()
        assert current["proof"] != old["proof"]
        body = current | {"url": current["url"] + "&error=access_denied&error_description=hidden"}
        stale = body | {"proof": old["proof"]}
        assert (await client.post(path, headers=headers, json=stale)).status_code == 403
        cfg.default_user_email = other.email
        assert (await client.post(path, headers=headers, json=body)).status_code == 403
        cfg.default_user_email = user.email
        for bad in [
            {"Origin": "http://test"},
            {"Origin": "https://test"},
            headers | {"Origin": "https://other.example"},
            headers | {"Sec-Fetch-Site": "cross-site"},
        ]:
            rejected = await client.post(path, headers=bad, json=body)
            assert rejected.status_code == 403 and rejected.headers["cache-control"] == "no-store"
        cfg.auth_mode = "passcode"
        cfg.app_passcode = "synthetic"
        result = await client.post(path, headers=headers, json=body)
        assert result.status_code == 401 and result.headers["cache-control"] == "no-store"
        cfg.auth_mode = "trusted_network"
        denied = await client.post(path, headers=headers, json=body)
        assert denied.json() == {"received": True}
        status = await client.get(PATH)
        assert "declined" in status.text and "hidden" not in status.text + caplog.text
        assert (await client.post(path, headers=headers, json=body)).status_code == 409
        fresh = await begin()
        fresh["url"] += f"&code=private-value&client_id={CLIENT}"
        app = client._transport.app
        app.state.signin.pending[1]["deadline"] = 0
        assert (await client.post(path, headers=headers, json=fresh)).status_code == 409
        assert "expired" in (await client.get(PATH)).text
        assert not router.calls


async def test_manual_rejects_malformed_and_never_echoes(workspace, monkeypatch, caplog):
    new, _ = workspace
    headers = {"Origin": "https://test", "Content-Type": "application/json"}
    path = PATH + "/callback"
    async with new() as client:
        data = (await client.post(PATH + "/start", headers=headers, json={})).json()
        state = parse_qs(urlsplit(data["authorization_url"]).query)["state"][0]
        url = f"{siwc.REDIRECT}?state={state}&code=hidden&client_id={CLIENT}"
        body = {"proof": data["manual_proof"], "url": url}
        for bad in [
            url.replace("http:", "https:"),
            url.replace("127.0.0.1", "localhost"),
            url.replace("127.0.0.1", "hidden@127.0.0.1"),
            url.replace("1455", "1456"),
            url.replace("/auth/", "/../auth/"),
            url.replace("hidden", "hidden%0A"),
            url.replace("hidden", "hidden%ZZ"),
            url + "#hidden",
            url + "&%73tate=hidden",
            url + "&error=hidden",
            url + "&extra=hidden",
            url + "x" * 8200,
            url.split("&client_id")[0],
            url.replace(CLIENT, siwc.DYNAMIC),
        ]:
            result = await client.post(path, headers=headers, json=body | {"url": bad})
            assert result.status_code == 400 and "hidden" not in result.text
        for raw in ['{"url":"hidden","url":"hidden"}', '{"url":"hidden"', "hidden" * 2000]:
            result = await client.post(path, headers=headers, content=raw)
            assert result.status_code in (400, 413) and "hidden" not in result.text
        assert (await client.post(path, content="hidden")).status_code == 415

        async def fail(*args):
            raise HTTPException(400, url)

        monkeypatch.setattr(siwc.Grant, "finish", fail)
        response = await client.post(path, headers=headers, json=body)
        status = await client.get(PATH)
        assert "failed" in status.text and "hidden" not in response.text + status.text + caplog.text
        assert (await client.post(path, headers=headers, json=body)).status_code == 409


@pytest.mark.parametrize(
    "host",
    [
        "100.63.255.255:8080",
        "100.128.0.1",
        "[fd7a:115c:a1e1::1]",
        "192.168.1.10",
        "example.com",
        "server",
        "home.tail.ts.net.example.com",
        "100.75.1.2.example.com",
        "100.72.33.9:99999",
    ],
)
async def test_untrusted_http_gets_no_paste_option(workspace, host):
    new, cfg = workspace
    cfg.chatgpt_http_origin = "http://192.168.1.10:8080"
    async with new() as client:
        headers = {"Host": host, "Origin": "http://" + host, "X-Forwarded-Host": "100.70.0.1"}
        try:
            start = await client.post(PATH + "/start", json={}, headers=headers)
            assert start.status_code == 200 and "manual_proof" not in start.json()
            assert "Tailscale IP" in start.json()["manual_problem"]
            assert start.json()["manual_http_setup"] is True
            mismatch = await client.post(
                PATH + "/start", json={}, headers=headers | {"Host": "proxy.internal"}
            )
            assert "manual_proof" not in mismatch.json()
            assert "proxy" in mismatch.json()["manual_problem"]
            assert "manual_http_setup" not in mismatch.json()
            assert (
                await client.post(PATH + "/callback", json={}, headers=headers)
            ).status_code == 403
        finally:
            client._transport.app.state.signin.close()


async def test_lan_approval_is_saved_for_both_slots_and_revocable(workspace, test_env):
    new, cfg = workspace
    _, user, other, _ = test_env
    host = "192.168.1.50:8080"
    origin = "http://" + host
    headers = {"Host": host, "Origin": origin}
    body = {"origin": origin, "trust": True}
    fast = PATH.replace("/deep", "/fast")
    async with new() as client:
        assert (await client.get(PATH, headers=headers)).json()["lan_trusted"] is False
        result = await client.post(PATH + "/lan", headers=headers, json=body)
        assert result.json() == {"lan_trusted": True}
        assert not cfg.chatgpt_http_origin
        cfg.default_user_email = other.email
        assert (await client.get(PATH, headers=headers)).json()["lan_trusted"] is False
        cfg.default_user_email = user.email

    async with new() as client:
        assert (await client.get(fast, headers=headers)).json()["lan_trusted"] is True
        assert (await client.get(fast, headers={"Host": "192.168.1.50:8081"})).json()[
            "lan_trusted"
        ] is False
        try:
            start = await client.post(fast + "/start", headers=headers, json={})
            assert "manual_proof" in start.json()
            revoked = await client.post(
                PATH + "/lan", headers=headers, json=body | {"trust": False}
            )
            assert revoked.json() == {"lan_trusted": False}
            assert not (await client.get(fast, headers=headers)).json().get("pending")
            assert (
                await client.post(fast + "/callback", headers=headers, json={})
            ).status_code == 403
            start = await client.post(fast + "/start", headers=headers, json={})
            assert "manual_proof" not in start.json()
        finally:
            client._transport.app.state.signin.close()


async def test_lan_approval_checks_browser_and_deployment_policy(workspace):
    new, cfg = workspace
    headers = {"Host": "home.home.arpa", "Origin": "http://home.home.arpa"}
    body = {"origin": headers["Origin"], "trust": True}
    async with new() as client:

        async def save(h, b):
            return (await client.post(PATH + "/lan", headers=h, json=b)).status_code

        for h in [
            {"Host": "home.home.arpa"},
            headers | {"Host": "other.home.arpa"},
            headers | {"Sec-Fetch-Site": "cross-site"},
            {"Host": "example.com", "Origin": "http://example.com"},
            {"Host": "8.8.8.8", "Origin": "http://8.8.8.8"},
        ]:
            assert await save(h, body | {"origin": h.get("Origin")}) == 403
        assert await save(headers, body | {"origin": "http://other.local"}) == 400
        assert await save(headers, body | {"trust": "yes"}) == 400
        cfg.chatgpt_http_origin = "http://pinned.internal"
        assert await save(headers, body) == 403
        assert "lan_trusted" not in (await client.get(PATH, headers=headers)).json()
        cfg.chatgpt_http_origin = ""
        cfg.auth_mode = "passcode"
        cfg.app_passcode = "synthetic"
        assert await save(headers, body) == 401
        assert await save(headers | {"X-Shortlist-Passcode": "synthetic"}, body) == 200


async def test_existing_browser_registration_follows_assignments_without_login(workspace, test_env):
    new, cfg = workspace
    _, user, _, _ = test_env
    grant = siwc.Grant(cfg, user.id, "fast")
    grant.save(
        tokens()
        | dict(
            client_id=CLIENT, expires=time.time() + 3600, earliest=0, renew_until=time.time() + 9000
        )
    )
    path = "/api/connection"
    async with new() as client, respx.mock() as router:
        catalog = router.get(MODELS).respond(
            json={"models": [{"slug": "fast", "display_name": "Astra", "visibility": "list"}]}
        )
        chat = router.post(RESPONSES).mock(side_effect=[sse(), sse(), sse()])
        probe = router.post(URL + "/chat/completions").mock(
            side_effect=[response({"ok": True}), response({"ok": True})]
        )
        # No connection save yet, only a successful browser sign-in.
        status = (await client.get(path)).json()
        (account,) = status["providers"]
        assert status["providers"][account]["registration"] == "fast"
        common = {
            k: v for k, v in SPLIT.items() if k not in ("llm_base_url", "api_key", "deep_provider")
        }
        sources = {
            account: {"chatgpt": True, "registration": "fast"},
            "p7": {"llm_base_url": URL, "api_key": KEY},
        }
        for fast, deep in [("p7", account), (account, account), (account, "p7")]:
            result = await client.post(
                path, json=common | {"providers": sources, "fast_id": fast, "deep_id": deep}
            )
            assert result.status_code == 200, result.text
            sources["p7"] = {"llm_base_url": URL, "saved_id": "p7"}
            check = await client.get(path)
            assert check.json()["ready"]
            assert check.json()["fast_id"] == fast and check.json()["deep_id"] == deep
            assert set(check.json()["providers"]) == set(sources)
            assert KEY not in check.text and ACCESS not in check.text
        assert chat.call_count == 1 and probe.call_count == 1
        for route, secret in [(catalog, ACCESS), (chat, ACCESS), (probe, KEY)]:
            assert all(
                call.request.headers["Authorization"] == "Bearer " + secret for call in route.calls
            )
        assert not siwc.Grant(cfg, user.id, "deep").path.exists()


async def test_plan_partial_usage_preserves_tokens_at_zero_cost(workspace, test_env):
    _, cfg = workspace
    factory, user, _, _ = test_env
    grant = siwc.Grant(cfg, user.id, "deep")
    grant.save(
        tokens()
        | dict(
            client_id=CLIENT, expires=time.time() + 3600, earliest=0, renew_until=time.time() + 9000
        )
    )
    settings = candidate(cfg, Connection.model_validate(SPLIT))
    ledger = LlmBudgetLedger(factory, settings)
    client = OpenAICompatClient(settings, ledger)
    with respx.mock() as router:
        router.post(RESPONSES).mock(return_value=sse(usage={"input_tokens": 50}))
        with pytest.raises(plan.PlanError):
            await client.complete_structured(
                user_id=user.id,
                slot="deep",
                task_type="extract_jd",
                response_schema=Probe,
                messages=[{"role": "user", "content": "test"}],
            )
    snapshot = await ledger.get_usage_snapshot(user.id)
    (run,) = snapshot.recent_runs
    assert run.input_tokens == 50 and run.output_tokens == settings.output_limit("extract_jd")
    assert run.diagnostics["usage_estimated"]
    assert snapshot.daily_tokens == run.input_tokens + run.output_tokens
    assert snapshot.daily_cost_usd == 0
