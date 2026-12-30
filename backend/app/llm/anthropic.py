"""Claude Messages API adapter for the shared structured completion gateway."""

from app.config import Settings

BASE_URL = "https://api.anthropic.com/v1"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
FINISH_REASONS = {
    "end_turn": "stop",
    "max_tokens": "max_tokens",
    "model_context_window_exceeded": "context_too_large",
    "refusal": "content_filter",
}


def headers(cfg: Settings) -> dict[str, str]:
    if cfg.llm_keyless_local:
        return {}
    custom = {
        k: v
        for k, v in cfg.llm_custom_headers.items()
        if k.lower() not in {"authorization", "x-api-key", "anthropic-version"}
    }
    return {**custom, "x-api-key": cfg.llm_api_key, "anthropic-version": "2023-06-01"}


def _prepare_schema(node: dict) -> None:
    """Move unsupported bounds into descriptions. Pydantic enforces the original schema."""
    if node.get("type") == "object":
        node["additionalProperties"] = False
    bounds = []
    for name in (
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minLength",
        "maxLength",
        "maxItems",
        "minItems",
    ):
        if name == "minItems" and node.get(name) in (0, 1):
            continue
        if name in node:
            bounds.append(f"{name}={node.pop(name)}")
    if bounds:
        node["description"] = " ".join([node.get("description", ""), *bounds]).strip()
    for key in ("properties", "$defs"):
        for child in node.get(key, {}).values():
            _prepare_schema(child)
    for child in node.get("anyOf", []):
        _prepare_schema(child)
    if "items" in node:
        _prepare_schema(node["items"])


def request_body(model, messages, schema, mode, limit):
    wire_schema = schema.model_json_schema()
    _prepare_schema(wire_schema)
    output: dict = {"format": {"type": "json_schema", "schema": wire_schema}}
    if mode in EFFORTS:
        output["effort"] = mode
    payload = {
        "model": model,
        "max_tokens": limit,
        "messages": [m for m in messages if m["role"] != "system"],
        "output_config": output,
    }
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    if system:
        payload["system"] = system
    return payload


def _usage(usage) -> dict:
    if not isinstance(usage, dict):
        return {}
    # Anthropic reports cached input separately. Use base rates for the estimate.
    inputs = (
        usage.get("input_tokens"),
        usage.get("cache_creation_input_tokens", 0),
        usage.get("cache_read_input_tokens", 0),
    )
    total = sum(inputs) if all(type(n) is int and n >= 0 for n in inputs) else None
    return {"input_tokens": total, "output_tokens": usage.get("output_tokens")}


def completion(body: dict) -> dict:
    """Normalize only final text and usage. Never replay thinking blocks during repair."""
    reason = body.get("stop_reason")
    blocks = body.get("content")
    text = ""
    if reason == "end_turn" and isinstance(blocks, list):
        text = "".join(
            part["text"]
            for part in blocks
            if isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("text"), str)
        )
    finish = FINISH_REASONS.get(reason) if isinstance(reason, str) else None
    return {
        "choices": [{"message": {"content": text or None}, "finish_reason": finish}],
        "usage": _usage(body.get("usage")),
    }
