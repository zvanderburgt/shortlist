"""ChatGPT plan traffic stays on the official public API, without API-key headers."""

import json
import re
import time

import httpx
from fastapi import HTTPException

from app.llm.catalog import EFFORTS, obj, read_json
from app.llm.siwc import RESOURCE, Grant


class PlanError(HTTPException):
    """Only sanitized errors cross the API boundary. Preserve reported token usage."""

    def __init__(self, status, message, usage=None):
        super().__init__(status, message)
        self.usage = obj(usage)


def context_limit(error):
    return obj(error).get("code") in (
        "context_length_exceeded",
        "context_window_exceeded",
        "context_too_large",
    )


async def oversized(response):
    """Inspect bounded error codes only. Provider bodies may echo private inputs."""
    if response.status_code == 413:
        return True
    if response.status_code not in (400, 422):
        return False
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > 16384:
            return False
        data.extend(chunk)
    try:
        body = obj(json.loads(data))
    except (ValueError, RecursionError):
        return False
    return context_limit(body.get("error", body))


def failure(status: int, error=None, usage=None):
    code = obj(error).get("code")
    if context_limit(error):
        status = 413
    elif code == "subscription_sharing_usage_limit_exceeded":
        status = 429
    elif code == "subscription_sharing_user_not_eligible":
        status = 403
    elif code in (
        "subscription_sharing_usage_unavailable",
        "subscription_sharing_user_unavailable",
    ):
        status = 503
    hints = {
        400: "Check the selected model and thinking capability.",
        413: "Input exceeds the context window. Reduce the input or choose a larger model.",
        401: "Check the account and reconnect ChatGPT.",
        403: "This account, workspace or policy does not permit this request.",
        429: "Plan or app limit reached. Review usage in ChatGPT settings.",
        503: "Plan service unavailable. Try later.",
        504: "The model timed out. Try a lower thinking level or another model.",
    }
    return PlanError(
        428 if status == 401 else status if status in hints else 502,
        f"ChatGPT ({status}). " + hints.get(status, "Request failed. Check model access."),
        usage,
    )


async def models(grant: Grant):
    token = await grant.token()
    try:
        data = await read_json(
            RESOURCE + "/models", {"Authorization": "Bearer " + token}, 4_000_000
        )
    except httpx.HTTPStatusError as exc:
        raise failure(exc.response.status_code) from None
    rows = data.get("models")
    result = []
    for row in rows if isinstance(rows, list) else []:
        slug = obj(row).get("slug")
        name = obj(row).get("display_name")
        if (
            not isinstance(slug, str)
            or not re.fullmatch(r"[!-~]{1,128}", slug)
            or not isinstance(name, str)
            or not name.strip()
            or row.get("visibility") != "list"
            or token in slug
            or token in name
        ):
            continue
        if len(result) == 1000:
            break
        levels = row.get("supported_reasoning_levels")
        modes = [obj(v).get("effort", v) for v in levels] if isinstance(levels, list) else []
        result.append(
            dict(
                id=slug,
                display_name=name,
                modes=[v for v in modes if v in EFFORTS],
                rate=None,
                source="ChatGPT plan",
            )
        )
    if not result:
        raise HTTPException(502, "No visible ChatGPT models. Check plan access and refresh.")
    return result


def request_body(model, messages, schema, mode):
    payload = {
        "model": model,
        "store": False,
        "stream": True,
        "input": [
            {**m, "role": "developer" if m["role"] == "system" else m["role"]} for m in messages
        ],
        "instructions": "Return only JSON matching this schema: "
        + json.dumps(schema.model_json_schema()),
    }
    if mode != "default":
        payload["reasoning"] = {"effort": mode}
    return payload


async def events(response):
    lines = []
    size = 0
    async for line in response.aiter_lines():
        size += len(line)
        if size > 8_000_000:
            raise ValueError
        if line.startswith("data:"):
            lines.append(line[5:].lstrip())
        elif not line and lines:
            yield obj(json.loads("\n".join(lines)))
            lines = []


async def stream(client, token, payload, started=None):
    first = None
    headers = {"Authorization": "Bearer " + token, "Accept": "text/event-stream"}
    async with client.stream(
        "POST", RESOURCE + "/responses", headers=headers, json=payload, follow_redirects=False
    ) as response:
        if response.status_code != 200:
            raise failure(413 if await oversized(response) else response.status_code)
        chunks = []
        usage = None
        try:
            async for event in events(response):
                kind = event.get("type")
                result = obj(event.get("response"))
                if kind == "response.output_text.delta":
                    if first is None and event["delta"] and started is not None:
                        first = int((time.monotonic() - started) * 1000)
                    chunks.append(event["delta"])
                elif kind in ("response.failed", "response.incomplete", "error"):
                    raise failure(
                        502, result.get("error") or event.get("error") or event, result.get("usage")
                    )
                elif kind == "response.completed":
                    usage = obj(result.get("usage"))
                    if result.get("status", "completed") != "completed":
                        break
                    text = "".join(chunks)
                    if not text:
                        text = "".join(
                            part["text"]
                            for item in result.get("output", [])
                            for part in obj(item).get("content", [])
                            if obj(part).get("type") == "output_text"
                        )
                    if not text:
                        raise PlanError(502, "ChatGPT returned no text. Check model access.", usage)
                    if all(
                        type(usage.get(field)) is int and usage[field] >= 0
                        for field in ("input_tokens", "output_tokens")
                    ):
                        return {
                            "usage": result["usage"],
                            "first_text_ms": first,
                            "choices": [
                                {"message": {"content": text}, "finish_reason": "completed"}
                            ],
                        }
                    break
        except (TypeError, KeyError, ValueError, RecursionError):
            pass
        raise PlanError(502, "ChatGPT stream ended without a complete result and usage.", usage)
