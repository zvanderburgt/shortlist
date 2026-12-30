"""Offline contracts for the Anthropic catalog and Claude Messages API."""

import json
from decimal import Decimal

import httpx
import pytest
import respx
from sqlalchemy import select

from app.db.models import LlmRun
from app.llm import catalog
from app.llm.errors import StructuredOutputError
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient
from app.resume.schemas import ExtractedClaimsPayload

URL = "https://api.anthropic.com/v1"
MODEL = "claude-sonnet-test"
KEY = "private-anthropic-key"


def message(text, reason="end_turn", **usage):
    return httpx.Response(
        200,
        json={
            "stop_reason": reason,
            "content": [
                {"type": "thinking", "thinking": "hidden reasoning"},
                {"type": "text", "text": text},
            ],
            "usage": {"input_tokens": 100, "output_tokens": 20, **usage},
        },
    )


async def test_claude_discovery_and_mixed_provider_setup(workspace, monkeypatch):
    new, _ = workspace
    monkeypatch.setattr(catalog, "_expires", 0)
    monkeypatch.setattr(catalog, "_public", {})
    caps = {
        "effort": {"supported": True, "high": {"supported": True}, "max": {"supported": False}},
        "structured_outputs": {"supported": True},
    }
    rows = [
        {"id": MODEL, "type": "model", "capabilities": caps},
        {"id": "legacy", "capabilities": {"structured_outputs": {"supported": False}}},
        {"id": "retired", "lifecycle": "retired"},
        {"id": KEY},
    ]
    claude = {"llm_base_url": URL, "api_key": KEY}
    console = "https://opencode.ai/inference/openai/v1"
    async with new() as client, respx.mock() as router:
        models = router.get(URL + "/models?limit=1000").respond(json={"data": rows})
        reference = router.get(catalog.PUBLIC_URL).respond(
            json={"anthropic": {"models": {MODEL: {"cost": {"input": 3, "output": 15}}}}}
        )
        result = await client.post("/api/connection/models", json=claude)
        rate = {"input_per_1m": "3", "output_per_1m": "15"}
        assert result.json()["models"] == [
            {"id": MODEL, "source": "models.dev", "modes": ["high"], "rate": rate}
        ]
        assert "x-api-key" not in reference.calls.last.request.headers
        assert "authorization" not in reference.calls.last.request.headers
        body = {
            "providers": {"p1": {"llm_base_url": console, "api_key": "console-key"}, "p2": claude},
            "fast_id": "p1",
            "deep_id": "p2",
            "llm_fast_model": MODEL,
            "llm_deep_model": MODEL,
            "llm_deep_thinking": "max",
            "fast_rate": {"input_per_1m": "1", "output_per_1m": "2"},
            "deep_rate": rate,
            "max_daily_tokens": 10000,
            "max_daily_requests": 5,
            "daily_usd_cap": 1,
            "monthly_usd_cap": 10,
            "consent": True,
        }
        assert (await client.post("/api/connection", json=body)).status_code == 422
        fast = router.post(console + "/chat/completions").respond(
            json={
                "choices": [{"message": {"content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            }
        )
        deep = router.post(URL + "/messages").mock(return_value=message('{"ok":true}'))
        body["llm_deep_thinking"] = "high"
        saved = await client.post("/api/connection", json=body)
        assert saved.status_code == 200, saved.text
        assert KEY not in saved.text
        assert fast.calls.last.request.headers["authorization"] == "Bearer console-key"
        assert "x-api-key" not in fast.calls.last.request.headers
        for route in (models, deep):
            headers = route.calls.last.request.headers
            assert headers["x-api-key"] == KEY and headers["anthropic-version"] == "2023-06-01"
            assert "authorization" not in headers
        probe = json.loads(deep.calls.last.request.content)
        assert probe["model"] == MODEL and probe["output_config"]["effort"] == "high"
        assert probe["max_tokens"] == 2048 and "system" not in probe
        assert probe["output_config"]["format"]["schema"]["additionalProperties"] is False
        async with new() as reopened:
            status = await reopened.get("/api/connection")
            assert KEY not in status.text and status.json()["deep_rate"] == rate
            assert status.json()["providers"]["p2"]["has_key"]
            usage = (await reopened.get("/api/ops/llm-usage")).json()
            assert usage["daily_requests"] == 2
            assert Decimal(usage["daily_cost_usd"]) == Decimal("0.00074")


async def test_claude_fast_job_extraction(workspace):
    new, cfg = workspace
    cfg.llm_base_url = URL
    cfg.llm_api_key = KEY
    cfg.llm_fast_model = MODEL
    cfg.max_daily_requests = 5
    async with new() as client, respx.mock() as router:
        post = router.post(URL + "/messages").mock(
            return_value=message(
                '{"role_family":"Engineering","required_skills":["Python"],"preferred_skills":[]}',
                cache_read_input_tokens=70,
                cache_creation_input_tokens=10,
            )
        )
        result = await client.post(
            "/api/jobs/manual",
            json={"title": "Developer", "company": "A", "description": "Build Python APIs"},
        )
        assert result.status_code == 201, result.text
        payload = json.loads(post.calls.last.request.content)
        assert payload["max_tokens"] == cfg.llm_extract_jd_tokens
        schema = payload["output_config"]["format"]["schema"]
        salary = schema["properties"]["salary_min"]["anyOf"][0]
        assert "minimum" not in salary and "minimum=0" in salary["description"]
        usage = (await client.get("/api/ops/llm-usage")).json()
        assert usage["daily_tokens"] == 200


async def test_claude_claims_schema_retry_and_repair(test_env):
    factory, user, _, cfg = test_env
    cfg.llm_base_url = URL + "/"
    cfg.llm_deep_model = MODEL
    cfg.llm_max_retries = 1

    async def pause(_):
        pass

    gateway = OpenAICompatClient(cfg, LlmBudgetLedger(factory, cfg), sleep_fn=pause)
    with respx.mock() as router:
        post = router.post(URL + "/messages").mock(
            side_effect=[httpx.Response(529), message('{"claims":[{}]}'), message('{"claims":[]}')]
        )
        result = await gateway.complete_structured(
            user_id=user.id,
            task_type="extract_claims",
            slot="deep",
            messages=[
                {"role": "system", "content": "Extract claims."},
                {"role": "user", "content": "Example"},
            ],
            response_schema=ExtractedClaimsPayload,
        )
    assert result.repair_used and result.attempts == 3
    assert (result.input_tokens, result.output_tokens) == (200, 40)
    payload = json.loads(post.calls.last.request.content)
    assert payload["system"] == "Extract claims."
    assert [m["role"] for m in payload["messages"]] == ["user", "assistant", "user"]
    assert "hidden reasoning" not in str(payload)
    assert payload["max_tokens"] == cfg.llm_extract_claims_tokens
    assert "effort" not in payload["output_config"] and "response_format" not in payload
    fmt = payload["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["schema"]["$defs"]["ExtractedClaimItem"]["additionalProperties"] is False
    assert "maxItems" not in fmt["schema"]["properties"]["claims"]
    assert "maxItems=200" in fmt["schema"]["properties"]["claims"]["description"]
    async with factory() as db:
        run = await db.get(LlmRun, result.run_id)
        assert run.diagnostics["reservation_only"] is False
        assert run.diagnostics["finish_reason"] == "stop"


@pytest.mark.parametrize(
    "reason,code",
    [
        ("max_tokens", "output_limit"),
        ("refusal", "content_filter"),
        ("model_context_window_exceeded", "context_too_large"),
    ],
)
async def test_claude_incomplete_response_is_metered_without_repair(test_env, reason, code):
    factory, user, _, cfg = test_env
    cfg.llm_base_url = URL
    cfg.llm_fast_model = MODEL
    gateway = OpenAICompatClient(cfg, LlmBudgetLedger(factory, cfg))
    with respx.mock() as router:
        post = router.post(URL + "/messages").mock(return_value=message('{"claims":[]}', reason))
        with pytest.raises(StructuredOutputError) as exc:
            await gateway.complete_structured(
                user_id=user.id,
                task_type="extract_claims",
                messages=[{"role": "user", "content": "Example"}],
                response_schema=ExtractedClaimsPayload,
            )
        assert post.call_count == 1
        assert exc.value.error_code == code
    async with factory() as db:
        run = await db.scalar(select(LlmRun))
        assert run.status == "validation_error" and run.output_tokens == 20
