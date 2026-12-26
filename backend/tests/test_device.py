"""Fake the private Unix socket, including App Server's asynchronous JSON-RPC events."""

import asyncio
import json
import tomllib
from pathlib import Path

import pytest
import respx

from app.api import device
from app.api.connection import Probe
from app.llm import codex
from app.llm.connection import Connection, candidate
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient
from app.llm.plan import PlanError
from tests.conftest import _make_client_for_user
from tests.test_connection import BODY, KEY, URL, response
from tests.test_experience_sessions import RUN, review, source, status

PATH = "/api/connection/device/deep"
CODE = "ABCD-9999"
SPLIT = BODY | {
    "deep_provider": {"codex_device": True},
    "llm_deep_model": "fast",
    "llm_deep_thinking": "high",
    "max_daily_tokens": 100000,
}
POLICY = tomllib.loads((Path(__file__).parents[2] / "codex/policy.toml").read_text())


class Runtime:
    def __init__(self):
        self.calls = []
        self.accounts = set()
        self.reject_login = False
        self.version = codex.VERSION
        self.outcomes = []
        self.pending = None
        self.config = {**POLICY, "plugins": {}, "mcp_servers": {}}

    def complete(self, success=True):
        name, writer = self.pending
        if success:
            self.accounts.add(name)
        self.send(
            writer, method="account/login/completed", params=dict(loginId="local", success=success)
        )

    def send(self, writer, **msg):
        writer.write(json.dumps(msg).encode() + b"\n")

    async def handle(self, reader, writer):
        try:
            name = (await reader.readexactly(36)).decode()
            while line := await reader.readline():
                msg = json.loads(line)
                method = msg["method"]
                p = msg.get("params", {})
                self.calls.append((name, method, p))
                if method == "initialized":
                    continue
                result = {}
                if method == "initialize":
                    result = {"userAgent": "shortlist/" + self.version + " (test)"}
                elif method == "config/read":
                    result = dict(
                        config=self.config, layers=[dict(name=dict(type="user"), config=POLICY)]
                    )
                elif method == "account/login/start":
                    if self.reject_login:
                        self.send(writer, id=msg["id"], error={"message": CODE})
                        continue
                    self.pending = name, writer
                    result = dict(
                        type="chatgptDeviceCode",
                        verificationUrl=device.VERIFY,
                        userCode=CODE,
                        loginId="local",
                    )
                elif method == "account/login/cancel":
                    result = {"status": "canceled"}
                elif method == "account/logout":
                    self.accounts.discard(name)
                elif method == "account/read":
                    result = {
                        "account": {"type": "chatgpt", "email": "private@local"}
                        if name in self.accounts
                        else None
                    }
                elif method == "model/list":
                    row = dict(
                        model="fast",
                        hidden=False,
                        displayName="Astra",
                        supportedReasoningEfforts=[{"reasoningEffort": "high"}],
                    )
                    result = {"data": [row, row | {"hidden": True, "model": "hidden"}]}
                elif method == "thread/start":
                    result = dict(
                        model=p["model"],
                        modelProvider="openai",
                        approvalPolicy="never",
                        sandbox={"type": "readOnly", "networkAccess": False},
                        instructionSources=[],
                        thread={"id": "t", "ephemeral": True},
                    )
                elif method == "turn/start":
                    result = {"turn": {"id": "turn"}}
                else:
                    raise AssertionError(method)
                self.send(writer, id=msg["id"], result=result)
                if method == "turn/start":
                    outcome = self.outcomes.pop(0) if self.outcomes else "ok"
                    if outcome == "approval":
                        self.send(
                            writer, id=77, method="item/commandExecution/requestApproval", params={}
                        )
                        continue
                    event = dict(threadId="t", turnId="turn")
                    self.send(
                        writer,
                        method="item/completed",
                        params={
                            **event,
                            "item": dict(
                                type="commandExecution" if outcome == "tool" else "agentMessage",
                                text=outcome
                                if outcome.startswith("{")
                                else ("bad" if outcome == "repair" else '{"ok":true}'),
                            ),
                        },
                    )
                    if outcome != "missing":
                        total = {"inputTokens": 111, "outputTokens": 22}
                        if outcome == "partial":
                            del total["outputTokens"]
                        self.send(
                            writer,
                            method="thread/tokenUsage/updated",
                            params={
                                **event,
                                "tokenUsage": {"total": total},
                            },
                        )
                    turn = dict(id="turn", status="completed")
                    if outcome in ("usageLimitExceeded", "serverOverloaded"):
                        turn.update(
                            status="failed", error={"codexErrorInfo": outcome, "message": CODE}
                        )
                    self.send(writer, method="turn/completed", params=dict(threadId="t", turn=turn))
        finally:
            writer.close()


@pytest.fixture
async def runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(codex, "SOCKET", tmp_path / "rpc")
    fake = Runtime()
    async with await asyncio.start_unix_server(fake.handle, path=codex.SOCKET):
        yield fake


async def test_device_signin_mixed_provider_restart_and_logout(
    workspace, test_env, runtime, caplog
):
    new, cfg = workspace
    _, user, _, _ = test_env
    async with new() as client, respx.mock() as router:
        start = await client.post(PATH + "/start", json={})
        assert "no-store" in start.headers["cache-control"]
        assert start.json() == {
            "code": CODE,
            "verification_url": device.VERIFY,
            "expires_in": device.TTL,
        }
        assert runtime.calls[-1] == (
            user.id.hex + "deep",
            "account/login/start",
            {"type": "chatgptDeviceCode"},
        )
        assert (await client.post(PATH + "/start", json={})).status_code == 409
        pending = await client.get(PATH)
        assert pending.json()["pending"] and CODE not in pending.text
        runtime.complete()
        for _ in range(12):
            status = await client.get(PATH)
            if status.json()["connected"]:
                break
        assert status.json() == {"connected": True}
        assert not (await client.get(PATH.replace("deep", "fast"))).json()["connected"]
        models = await client.post("/api/connection/models?slot=deep", json={"codex_device": True})
        assert [m["id"] for m in models.json()["models"]] == ["fast"]
        assert (
            await client.post("/api/connection", json=SPLIT | {"llm_deep_thinking": "low"})
        ).status_code == 422
        fast = router.post(URL + "/chat/completions").mock(return_value=response({"ok": True}))
        saved = await client.post("/api/connection", json=SPLIT)
        assert saved.status_code == 200, saved.text
        assert fast.call_count == 1
        assert not saved.json()["deep_provider"]["chatgpt"]
        assert KEY not in str(runtime.calls)
        assert CODE not in saved.text + caplog.text + str(runtime.calls)
        assert all(
            CODE.encode() not in p.read_bytes()
            for p in cfg.provider_key_dir.iterdir()
            if p.is_file()
        )
    async with new() as client:
        saved = (await client.get("/api/connection")).json()
        assert saved["ready"] and saved["deep_provider"]["codex_device"]
        ops = (await client.get("/api/ops/llm-usage")).json()
        assert ops["daily_requests"] == 2 and ops["daily_tokens"] == 243
        assert ops["recent_runs"][0]["codex_device"]
        assert float(ops["daily_cost_usd"]) == pytest.approx(0.00017)
        assert (await client.post(PATH + "/disconnect", json={})).status_code == 200
        assert not runtime.accounts and not (await client.get("/api/connection")).json()["ready"]


@pytest.mark.parametrize("expire", [True, False])
async def test_cancel_and_expiry(workspace, runtime, expire, monkeypatch):
    new, _ = workspace
    monkeypatch.setattr(device, "TTL", 0.01 if expire else 600)
    async with new() as client:
        assert (await client.post(PATH + "/start", json={})).status_code == 200
        if expire:
            await asyncio.sleep(0.05)
        else:
            await client.post(PATH + "/cancel", json={})
        status = await client.get(PATH)
        assert not status.json()["connected"]
        assert ("expired" if expire else "canceled") in status.json()["message"]
        assert runtime.calls[-1][1:] == ("account/login/cancel", {"loginId": "local"})


async def test_codex_import_waits_past_both_deadlines(workspace, test_env, runtime, monkeypatch):
    _, cfg = workspace
    factory, user, _, _ = test_env
    runtime.accounts.add(user.id.hex + "deep")
    codex.marker(cfg, user.id, "deep").touch()
    settings = candidate(cfg, Connection.model_validate(SPLIT))
    settings.llm_timeout_seconds = 0.05
    runtime.outcomes = ['{"blocks":[]}']
    settings.claim_extraction_timeout_seconds = 0.05
    turn = codex.run_turn

    async def slow_turn(*args, **kwargs):
        await asyncio.sleep(0.1)
        return await turn(*args, **kwargs)

    monkeypatch.setattr(codex, "run_turn", slow_turn)
    async with _make_client_for_user(factory, user, settings) as client:
        body, preview = await review(client, dict(destination="multiple", **await source(client)))
        (await client.post(RUN, json=body)).raise_for_status()
        assert (await status(client))["state"] == "completed"
        assert "Combined timeouts" not in str(preview["warnings"])
        assert not runtime.outcomes
        assert settings.llm_timeout_seconds == 0.05


async def test_codex_limit_preserves_uploaded_resume(workspace, test_env, runtime):
    _, cfg = workspace
    factory, user, _, _ = test_env
    runtime.accounts.add(user.id.hex + "deep")
    codex.marker(cfg, user.id, "deep").touch()
    settings = candidate(cfg, Connection.model_validate(SPLIT))
    runtime.outcomes = ["usageLimitExceeded", '{"blocks":[]}']
    async with _make_client_for_user(factory, user, settings) as client:
        body, _ = await review(client, dict(destination="multiple", **await source(client)))
        created = (await client.post(RUN, json=body)).raise_for_status().json()
        info = await status(client)
        assert info["stage"] == "extract 1/1"
        assert "Codex usage limit reached" in info["error"] and info["can_resume"]
        assert CODE not in str(info) and "Resume" in info["error"]
        usage = (await client.get("/api/ops/llm-usage")).raise_for_status().json()
        assert usage["recent_runs"][0]["error_code"] == "chatgpt_429"
        (await client.post(f"{RUN}/{created['id']}/resume")).raise_for_status()
        assert (await status(client))["state"] == "completed"
        assert not runtime.outcomes


async def test_codex_disconnect_before_dispatch_keeps_draft(
    workspace, test_env, runtime, monkeypatch
):
    _, cfg = workspace
    factory, user, _, _ = test_env
    marker = codex.marker(cfg, user.id, "deep")
    marker.touch()
    settings = candidate(cfg, Connection.model_validate(SPLIT))
    reserve = LlmBudgetLedger.reserve_attempt

    async def disconnect(*args, **kwargs):
        reservation = await reserve(*args, **kwargs)
        marker.unlink()
        return reservation

    monkeypatch.setattr(LlmBudgetLedger, "reserve_attempt", disconnect)
    async with _make_client_for_user(factory, user, settings) as client:
        body, _ = await review(client, dict(destination="multiple", **await source(client)))
        (await client.post(RUN, json=body)).raise_for_status()
        info = await status(client)
        assert "connection" in info["error"] and info["can_resume"]
        marker.touch()
        usage = (await client.get("/api/ops/llm-usage")).raise_for_status().json()
        assert not usage["recent_runs"] and not runtime.calls


async def test_device_turn_retries_and_repair(workspace, test_env, runtime):
    _, cfg = workspace
    factory, user, _, _ = test_env
    runtime.accounts.add(user.id.hex + "deep")
    codex.marker(cfg, user.id, "deep").touch()
    settings = candidate(cfg, Connection.model_validate(SPLIT))
    settings.llm_max_retries = 1
    ledger = LlmBudgetLedger(factory, settings)
    client = OpenAICompatClient(settings, ledger, sleep_fn=lambda _: asyncio.sleep(0))
    runtime.outcomes = ["serverOverloaded", "repair", "ok"]
    result = await client.complete_structured(
        user_id=user.id,
        slot="deep",
        task_type="tailor",
        response_schema=Probe,
        messages=[{"role": "user", "content": "untrusted job"}],
    )
    assert result.attempts == 3 and result.repair_used and result.parsed.ok
    assert (await ledger.get_usage_snapshot(user.id)).daily_tokens == 399
    for name, method, p in runtime.calls:
        assert name == user.id.hex + "deep"
        if method == "thread/start":
            assert p["ephemeral"] and not p["allowProviderModelFallback"]
            assert p["dynamicTools"] == p["environments"] == [] and p["approvalPolicy"] == "never"
            assert p["sandbox"] == "read-only" and "untrusted job" not in p["baseInstructions"]
        if method == "turn/start":
            assert p["effort"] == "high" and p["environments"] == []
            assert p["outputSchema"]["additionalProperties"] is False
            assert "untrusted job" in p["input"][0]["text"]


@pytest.mark.parametrize(
    "error", ["tool", "approval", "missing", "usageLimitExceeded", "policy", "version"]
)
async def test_device_rejects_unsafe_or_failed_turn(workspace, test_env, runtime, error):
    _, cfg = workspace
    _, user, _, _ = test_env
    runtime.accounts.add(user.id.hex + "deep")
    codex.marker(cfg, user.id, "deep").touch()
    cfg.plan_slot = "deep"
    runtime.outcomes = [error]
    if error == "policy":
        runtime.config["mcp_servers"] = {"untrusted": {}}
    if error == "version":
        runtime.version = "0.1"
    with pytest.raises(PlanError) as exc:
        await codex.complete(cfg, user.id, "fast", "default", [], Probe)
    assert exc.value.status_code == (429 if error == "usageLimitExceeded" else 502)
    assert CODE not in exc.value.detail
    if error in ("policy", "version"):
        assert not any(m == "turn/start" for _, m, _ in runtime.calls)


async def test_api_only_without_codex(workspace, monkeypatch):
    new, cfg = workspace
    monkeypatch.setattr(codex, "SOCKET", cfg.provider_key_dir / "missing.sock")
    async with new() as client, respx.mock() as router:
        unavailable = await client.get(PATH)
        assert unavailable.json() == {"connected": False, "message": codex.UNAVAILABLE}
        assert "profile" not in unavailable.text.lower()
        api = router.post(URL + "/chat/completions").mock(return_value=response({"ok": True}))
        saved = await client.post("/api/connection", json=BODY)
        assert saved.json()["ready"] and api.call_count == 2
        assert (await client.get("/api/connection")).json()["ready"]


async def test_device_error_is_actionable_and_private(workspace, runtime, caplog):
    new, _ = workspace
    runtime.reject_login = True
    async with new() as client:
        result = await client.post(PATH + "/start", json={})
        assert result.status_code == 502 and result.headers["cache-control"] == "no-store"
        assert "outbound HTTPS" in result.text
        status = await client.get(PATH)
        assert "outbound HTTPS" in status.text
        assert CODE not in result.text + status.text + caplog.text


async def test_codex_rechecks_consent_before_sending_turn(workspace, test_env, runtime):
    _, cfg = workspace
    _, user, _, _ = test_env
    codex.marker(cfg, user.id, "fast").touch()
    cfg.plan_slot = "fast"
    runtime.accounts.add(user.id.hex + "fast")

    async def revoked():
        raise RuntimeError("revoked")

    with pytest.raises(RuntimeError, match="revoked"):
        await codex.complete(cfg, user.id, "fast", "default", [], Probe, check_consent=revoked)
    methods = [method for _, method, _ in runtime.calls]
    assert "thread/start" in methods and "turn/start" not in methods


async def test_slow_codex_turn_is_a_timeout_not_a_service_failure(
    workspace, test_env, runtime, monkeypatch
):
    _, cfg = workspace
    _, user, _, _ = test_env
    codex.marker(cfg, user.id, "fast").touch()
    cfg.plan_slot = "fast"
    cfg.llm_timeout_seconds = 0.1
    started = asyncio.Event()

    async def wait_for_model(*args, **kwargs):
        started.set()
        await asyncio.sleep(3)

    monkeypatch.setattr(codex, "run_turn", wait_for_model)
    with pytest.raises(TimeoutError):
        await codex.complete(cfg, user.id, "fast", "default", [], Probe)
    assert started.is_set()


@pytest.mark.parametrize("outcome", ["policy", "missing", "partial"])
async def test_device_reserve_only_after_turn_start(workspace, test_env, runtime, outcome):
    _, cfg = workspace
    factory, user, _, _ = test_env
    runtime.accounts.add(user.id.hex + "deep")
    codex.marker(cfg, user.id, "deep").touch()
    settings = candidate(cfg, Connection.model_validate(SPLIT))
    ledger = LlmBudgetLedger(factory, settings)
    client = OpenAICompatClient(settings, ledger)
    runtime.outcomes = [outcome]
    if outcome == "policy":
        runtime.config["mcp_servers"] = {"untrusted": {}}
    with pytest.raises(PlanError):
        await client.complete_structured(
            user_id=user.id,
            slot="deep",
            task_type="extract_jd",
            response_schema=Probe,
            messages=[{"role": "user", "content": "test"}],
        )
    snapshot = await ledger.get_usage_snapshot(user.id)
    (run,) = snapshot.recent_runs
    assert snapshot.daily_cost_usd == 0
    if outcome == "policy":
        assert snapshot.daily_tokens == 0 and not run.diagnostics.get("usage_estimated")
    else:
        assert run.diagnostics["usage_estimated"]
        assert run.output_tokens == settings.output_limit("extract_jd") and run.input_tokens > 0
        if outcome == "partial":
            assert run.input_tokens == 111
