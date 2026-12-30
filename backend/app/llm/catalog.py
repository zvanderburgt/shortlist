"""Read-only chat model discovery. Public enrichment never uses provider credentials."""

import asyncio
import json
import re
import time
from decimal import Decimal, DecimalException

import httpx

from app.config import DEFAULT_CLAIM_RESERVATION, Settings
from app.llm import anthropic
from app.llm.pricing import BUILTIN_MODEL_PRICING_USD_PER_1M, GO_URL

PROVIDERS = {
    anthropic.BASE_URL: "anthropic",
    "https://opencode.ai/inference/openai/v1": "opencode",
    GO_URL: "opencode-go",
    "https://api.openai.com/v1": "openai",
    "https://openrouter.ai/api/v1": "openrouter",
}
MODEL_LISTS = {
    "anthropic": anthropic.BASE_URL + "/models?limit=1000",
    "opencode": "https://opencode.ai/inference/v1/models",
    "opencode-go": "https://opencode.ai/inference/go/v1/models",
}
PUBLIC_URL = "https://models.dev/api.json"
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_public_lock = asyncio.Lock()
_public: dict = {}
_expires = 0.0


def base(url: str) -> str:
    return url.rstrip("/").removesuffix("/chat/completions").rstrip("/")


def is_go_deepseek_flash(url: str, model: str) -> bool:
    return provider(url) == "opencode-go" and model == "deepseek-v4.1-flash"


def high_claim_limits(cfg: Settings) -> tuple[int, float] | None:
    """Go Flash shares the output allowance between thinking and the claims JSON."""
    cfg = cfg.for_slot("deep")
    if (
        cfg.plan_slot
        or cfg.llm_deep_thinking not in {"high", "max"}
        or not is_go_deepseek_flash(cfg.llm_base_url, cfg.llm_deep_model)
    ):
        return None
    # Existing Compose installations often have the original defaults in .env.
    # Keep custom values unless a dedicated high-effort override is provided.
    tokens = cfg.llm_extract_claims_tokens
    seconds = cfg.claim_extraction_timeout_seconds
    return (
        cfg.llm_go_high_claims_tokens or (32768 if tokens == DEFAULT_CLAIM_RESERVATION else tokens),
        cfg.go_high_claims_timeout_seconds or (420 if seconds == 240 else seconds),
    )


def provider(url: str) -> str:
    if url.rstrip("/") == anthropic.BASE_URL + "/messages":
        return "anthropic"
    return PROVIDERS.get(base(url), "custom")


def obj(value) -> dict:
    return value if isinstance(value, dict) else {}


def rate(a, b, scale=1) -> dict | None:
    try:
        values = []
        for raw in (a, b):
            if len(str(raw)) > 40:
                return None
            value = Decimal(str(raw))
            if not value.is_finite() or value < 0 or abs(value.as_tuple().exponent) > 24:
                return None
            value *= scale
            if value > 1_000_000:
                return None
            values.append(format(value.normalize(), "f"))
        return dict(zip(("input_per_1m", "output_per_1m"), values, strict=True))
    except DecimalException:
        return None


def price(row: dict, vendor: str) -> dict | None:
    cost = obj(row.get("cost"))
    text = obj(cost.get("text"))
    if text:
        return rate(obj(text.get("input")).get("price"), obj(text.get("output")).get("price"))
    if vendor == "openrouter":
        pricing = obj(row.get("pricing"))
        return rate(pricing.get("prompt"), pricing.get("completion"), 1_000_000)
    explicit = obj(row.get("pricing"))
    return rate(explicit.get("input_per_1m"), explicit.get("output_per_1m"))


def modes(row: dict, fallback: dict, vendor: str) -> list[str]:
    caps = obj(row.get("capabilities"))
    if vendor == "anthropic":
        effort = obj(caps.get("effort"))
        if effort.get("supported") is False:
            return []
        return [v for v in anthropic.EFFORTS if obj(effort.get(v)).get("supported") is True]
    supported = caps.get("reasoning", row.get("reasoning"))
    reasoning = obj(supported)
    params = row.get("supported_parameters")
    if supported is False or reasoning.get("supported") is False:
        return []
    if isinstance(params, list) and not ("reasoning" in params or "reasoning_effort" in params):
        return []
    levels = reasoning.get("effort", reasoning.get("supported_efforts"))
    if vendor == "openrouter" and isinstance(supported, dict):
        if "supported_efforts" not in reasoning:
            return []
        if reasoning["supported_efforts"] is None:
            levels = list(EFFORTS)
    mandatory = reasoning.get("mandatory") is True or reasoning.get("required") is True
    toggle = reasoning.get("toggle") is True
    if levels is None:
        options = fallback.get("reasoning_options", [])
        for option in options if isinstance(options, list) else []:
            if obj(option).get("type") == "effort":
                levels = option.get("values")
            if obj(option).get("type") == "toggle":
                toggle = True
    choices = [v for v in EFFORTS if isinstance(levels, list) and v in levels]
    if mandatory and "none" in choices:
        choices.remove("none")
    # Only translate a toggle when the wire format is known.
    if toggle and vendor.startswith("opencode") and row["id"].startswith("deepseek-"):
        choices = ["enabled", *choices] if mandatory else ["disabled", "enabled", *choices]
    return choices


def chat(row: dict, vendor: str) -> bool:
    if vendor == "anthropic":
        structured = obj(row.get("capabilities")).get("structured_outputs")
        return (
            row.get("type", "model") == "model"
            and row.get("lifecycle") != "retired"
            and structured is not False
            and obj(structured).get("supported") is not False
        )
    if row.get("type", "chat") != "chat":
        return False
    protocols = obj(row.get("api"))
    # Console translates text models from their advertised native protocol.
    if not vendor.startswith("opencode") and protocols and "chat-completions" not in protocols:
        return False
    if obj(row.get("capabilities")).get("structured_output") is False:
        return False
    output = obj(row.get("architecture")).get(
        "output_modalities", obj(row.get("modalities")).get("output")
    )
    if isinstance(output, list) and "text" not in output:
        return False
    if vendor == "openai":
        return not re.search(
            r"embedding|moderation|audio|realtime|transcribe|tts|whisper|dall-e|image|"
            r"codex|deep-research|^sora|^computer-use|-pro(?:-|$)",
            row["id"],
        )
    return True


async def read_json(url: str, headers: dict, limit: int) -> dict:
    # Separate clients also isolate cookies and connection state from public enrichment.
    async with (
        asyncio.timeout(10),
        httpx.AsyncClient(timeout=6, follow_redirects=False, trust_env=False) as client,
    ):
        async with client.stream(
            "GET",
            url,
            headers={
                "User-Agent": "Shortlist/0.1",
                "Accept": "application/json",
                **headers,
                "Accept-Encoding": "identity",
            },
        ) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity") != "identity":
                raise ValueError("Unexpected compression")
            buf = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                if len(buf) + len(chunk) > limit:
                    raise ValueError("Catalog too large")
                buf.extend(chunk)
            return obj(json.loads(buf))


async def reference(vendor: str) -> dict:
    global _expires, _public
    async with _public_lock:
        if time.monotonic() >= _expires:
            try:
                data = await read_json(PUBLIC_URL, {}, 12_000_000)
                result = {}
                for name in PROVIDERS.values():
                    models = obj(obj(data.get(name)).get("models"))
                    result[name] = {
                        mid: {k: entry.get(k) for k in ("cost", "reasoning_options")}
                        for mid, entry in models.items()
                        if isinstance(entry, dict) and entry.get("id", mid) == mid
                    }
                _public = result
                _expires = time.monotonic() + 3600
            except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
                _expires = time.monotonic() + 60
        return _public.get(vendor, {})


async def discover(cfg: Settings) -> list[dict]:
    vendor = provider(cfg.llm_base_url)
    url = MODEL_LISTS.get(vendor, base(cfg.llm_base_url) + "/models")
    headers = {}
    if vendor == "anthropic":
        headers = anthropic.headers(cfg)
    elif not cfg.llm_keyless_local:
        headers = {**cfg.llm_custom_headers, "Authorization": "Bearer " + cfg.llm_api_key}
    data = await read_json(url, headers, 4_000_000)
    rows = data.get("data")
    if not isinstance(rows, list):
        raise ValueError("Missing data")
    entries = {}
    secrets = [v for v in [cfg.llm_api_key, *headers.values()] if v]
    for row in rows[:3000]:
        mid = obj(row).get("id")
        if not isinstance(mid, str) or not re.fullmatch(r"[!-~]{1,128}", mid):
            continue
        if any(secret in mid for secret in secrets) or not chat(row, vendor):
            continue
        entries.setdefault(mid, row)
        if len(entries) == 1000:
            break
    if not entries:
        raise ValueError("No compatible models")
    if vendor == "opencode-go":
        return [
            {"id": mid, "rate": None, "source": "OpenCode Go", "modes": modes(row, {}, vendor)}
            for mid, row in entries.items()
        ]
    enrich = vendor in {"openai", "openrouter"} or any(
        price(row, vendor) is None for row in entries.values()
    )
    catalog = await reference(vendor) if vendor != "custom" and enrich else {}
    result = []
    for mid, row in entries.items():
        extra = catalog.get(mid, {})
        rates = price(row, vendor)
        source = "Provider"
        if rates is None:
            cost = obj(extra.get("cost"))
            rates = rate(cost.get("input"), cost.get("output"))
            source = "models.dev"
        if rates is None and vendor == "openai" and mid in BUILTIN_MODEL_PRICING_USD_PER_1M:
            rates = rate(*BUILTIN_MODEL_PRICING_USD_PER_1M[mid])
            source = "OpenAI reference"
        result.append(
            {
                "id": mid,
                "rate": rates,
                "source": source if rates else None,
                "modes": modes(row, extra, vendor),
            }
        )
    return result
