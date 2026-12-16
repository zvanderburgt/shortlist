"""Per-model token pricing and conservative pre-flight token estimation."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from app.config import Settings

USD_QUANT = Decimal("0.000001")
ONE_MILLION = Decimal("1000000")

# Reference rates (USD per 1M tokens) when not overridden by LLM_MODEL_PRICING_JSON.
BUILTIN_MODEL_PRICING_USD_PER_1M: dict[str, tuple[Decimal, Decimal]] = {
    "gpt-4o-mini": (Decimal("0.15"), Decimal("0.60")),
    "gpt-4o": (Decimal("2.50"), Decimal("10.00")),
    "gpt-4.1-mini": (Decimal("0.40"), Decimal("1.60")),
    "gpt-4.1-nano": (Decimal("0.10"), Decimal("0.40")),
    "gpt-4.1": (Decimal("2.00"), Decimal("8.00")),
}


GO_URL = "https://opencode.ai/inference/go/openai/v1"


def is_go(url: str) -> bool:
    return url.rstrip("/").removesuffix("/chat/completions").rstrip("/") == GO_URL


def resolve_model_rates(model_id: str, settings: Settings) -> tuple[Decimal, Decimal]:
    """Resolve (input_usd_per_1m, output_usd_per_1m) from settings override or built-in table."""
    if settings.plan_slot or is_go(settings.llm_base_url):
        return Decimal(0), Decimal(0)
    user_pricing = settings.llm_model_pricing
    if model_id in user_pricing:
        return user_pricing[model_id]
    if model_id in BUILTIN_MODEL_PRICING_USD_PER_1M:
        return BUILTIN_MODEL_PRICING_USD_PER_1M[model_id]
    return (
        settings.llm_default_input_usd_per_1m,
        settings.llm_default_output_usd_per_1m,
    )


def compute_cost_usd(
    model_id: str,
    input_tokens: int,
    output_tokens: int,
    settings: Settings,
) -> Decimal:
    """Compute exact USD cost quantized to 6 decimal places."""
    in_rate, out_rate = resolve_model_rates(model_id, settings)
    raw = (
        (Decimal(max(0, input_tokens)) * in_rate) + (Decimal(max(0, output_tokens)) * out_rate)
    ) / ONE_MILLION
    return raw.quantize(USD_QUANT, rounding=ROUND_HALF_UP)


def estimate_input_tokens(messages: list[dict[str, str]]) -> int:
    """Conservative deterministic token estimate used for pre-flight budget reservations."""
    total_chars = sum(len(m.get("content", "")) for m in messages)
    overhead = 16 * max(1, len(messages))
    return max(1, (total_chars // 4) + overhead)
