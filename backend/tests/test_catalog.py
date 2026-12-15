"""Synthetic provider and public catalog contracts."""

import json

import httpx
import pytest
import respx

from app.api.connection import Probe
from app.llm import catalog
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient


@pytest.mark.parametrize("vendor", ["openai", "openrouter"])
async def test_exact_public_enrichment_and_units(test_env, monkeypatch, vendor):
    _, _, _, cfg = test_env
    monkeypatch.setattr(catalog, "_expires", 0)
    monkeypatch.setattr(catalog, "_public", {})
    cfg.llm_base_url = next(u for u, k in catalog.PROVIDERS.items() if k == vendor)
    cfg.llm_custom_headers_json = '{"X-Custom":"private-header"}'
    private = "private/never-send"
    data = [
        {"id": "shared", "reasoning": True},
        {"id": private},
        {
            "id": "other",
            "pricing": {"prompt": "0.00000025", "completion": "0.0000015"},
            "reasoning": {"supported_efforts": ["low", "high", "bogus"]},
        },
        {"id": "free", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "unknown", "pricing": {"prompt": "-1", "completion": "NaN"}},
    ]
    extra = {
        "cost": {"input": 2.5, "output": 10},
        "reasoning_options": [{"type": "effort", "values": ["high"]}],
    }
    public = {
        vendor: {"models": {"shared": extra, "wrong": {"id": "wrong2", **extra}}},
        "opencode": {"models": {private: extra}},
    }
    with respx.mock() as router:
        models = router.get(cfg.llm_base_url + "/models").respond(json={"data": data})
        ref = router.get(catalog.PUBLIC_URL).respond(json=public)
        rows = await catalog.discover(cfg)
        assert rows == await catalog.discover(cfg)
        assert ref.call_count == 1 and models.call_count == 2
        req = ref.calls[0].request
        assert "authorization" not in req.headers and "x-custom" not in req.headers
        assert not req.url.query and not req.content and private not in str(req.headers)
        assert models.calls[0].request.headers["X-Custom"] == "private-header"
        assert rows[0]["rate"] == {"input_per_1m": "2.5", "output_per_1m": "10"}
        assert rows[0]["source"] == "models.dev" and rows[0]["modes"] == ["high"]
        assert rows[1]["rate"] is None and rows[1]["modes"] == []
        assert rows[2]["modes"] == ["low", "high"]
        if vendor == "openrouter":
            assert rows[2]["rate"] == {"input_per_1m": "0.25", "output_per_1m": "1.5"}
            assert rows[3]["rate"] == {"input_per_1m": "0", "output_per_1m": "0"}
        else:
            assert rows[2]["rate"] is None
        assert rows[4]["rate"] is None


@pytest.mark.parametrize(
    "vendor,mode,expected",
    [
        ("openrouter", "high", {"reasoning": {"effort": "high"}}),
        ("opencode", "disabled", {"thinking": {"type": "disabled"}}),
        ("openai", "low", {"reasoning_effort": "low"}),
        ("custom", "default", {}),
    ],
)
async def test_same_model_retry_and_repair(test_env, vendor, mode, expected):
    factory, user, _, cfg = test_env
    if vendor != "custom":
        cfg.llm_base_url = next(u for u, k in catalog.PROVIDERS.items() if k == vendor)
    cfg.llm_fast_model = cfg.llm_deep_model = "deepseek-v4.1-flash"
    cfg.llm_fast_thinking = "medium"
    cfg.llm_deep_thinking = mode
    cfg.llm_max_retries = 1

    async def pause(_):
        pass

    def completion(content):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}}],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 52,
                    "completion_tokens_details": {"reasoning_tokens": 50},
                },
            },
        )

    with respx.mock() as router:
        post = router.post(cfg.llm_base_url + "/chat/completions").mock(
            side_effect=[httpx.Response(503), completion("malformed"), completion('{"ok":true}')]
        )
        gateway = OpenAICompatClient(cfg, LlmBudgetLedger(factory, cfg), sleep_fn=pause)
        result = await gateway.complete_structured(
            user_id=user.id,
            task_type="tailor_resume",
            messages=[{"role": "user", "content": "test"}],
            response_schema=Probe,
            slot="deep",
        )
        assert result.repair_used and result.attempts == 3 and result.output_tokens == 104
        for call in post.calls:
            payload = json.loads(call.request.content)
            fields = {"reasoning", "reasoning_effort", "thinking", "temperature"}
            assert {k: v for k, v in payload.items() if k in fields} == expected


def test_openrouter_mandatory_and_missing_efforts():
    fallback = {"reasoning_options": [{"type": "effort", "values": ["none", "medium"]}]}
    assert not catalog.modes({"reasoning": {"mandatory": True}}, fallback, "openrouter")
    modes = catalog.modes(
        {"reasoning": {"mandatory": True, "supported_efforts": None}}, fallback, "openrouter"
    )
    assert "none" not in modes and "high" in modes
    assert not catalog.modes({"reasoning": False}, fallback, "openrouter")


async def test_missing_public_catalog_preserves_openai_reference_only(test_env, monkeypatch):
    _, _, _, cfg = test_env
    monkeypatch.setattr(catalog, "_expires", 0)
    monkeypatch.setattr(catalog, "_public", {})
    cfg.llm_base_url = "https://api.openai.com/v1"
    with respx.mock() as router:
        router.get(cfg.llm_base_url + "/models").respond(
            json={"data": [{"id": "gpt-4o-mini"}, {"id": "embedding-1"}, {"id": "private-model"}]}
        )
        router.get(catalog.PUBLIC_URL).respond(503)
        rows = await catalog.discover(cfg)
        assert rows[0]["rate"]["input_per_1m"] == "0.15"
        assert rows[0]["source"] == "OpenAI reference"
        assert rows[1]["id"] == "private-model" and rows[1]["rate"] is None
