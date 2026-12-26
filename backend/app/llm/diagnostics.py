"""Extract only allowlisted counters. Never retain provider text or reasoning."""

import json
import time

from app.llm.catalog import obj


class IncompleteStream(Exception):
    """Preserve any reported counters even when the stream cannot be used."""

    def __init__(self, usage=None):
        self.usage = usage


def counters(body: dict, output: int | None, first_text_ms: int | None) -> dict:
    usage = obj(body.get("usage"))
    details = obj(usage.get("completion_tokens_details") or usage.get("output_tokens_details"))
    reasoning = details.get("reasoning_tokens", usage.get("reasoning_tokens"))
    choices = body.get("choices")
    choice = obj(choices[0]) if isinstance(choices, list) and choices else {}
    finish = choice.get("finish_reason")
    result = {}
    if finish in ("stop", "length", "max_tokens", "content_filter", "tool_calls", "completed"):
        result["finish_reason"] = finish
    if output is not None and type(reasoning) is int and 0 <= reasoning <= output:
        result.update(reasoning_tokens=reasoning, visible_tokens=output - reasoning)
    if first_text_ms is not None:
        result["first_text_ms"] = first_text_ms
    return result


async def read_completion(response, started):
    """Collect Go's one text choice, ignoring reasoning deltas. Require final usage."""
    text = []
    first = finish = usage = None
    size = 0
    async for line in response.aiter_lines():
        size += len(line)
        if size > 8_000_000:
            raise ValueError
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        event = obj(json.loads(data))
        if event.get("error"):
            raise ValueError
        if event.get("usage"):
            usage = obj(event["usage"])
        choices = event.get("choices")
        if not isinstance(choices, list) or not choices:
            continue
        choice = obj(choices[0])
        delta = obj(choice.get("delta")).get("content")
        if isinstance(delta, str) and delta:
            if first is None:
                first = int((time.monotonic() - started) * 1000)
            text.append(delta)
        finish = choice.get("finish_reason") or finish
    if (
        not finish
        or not usage
        or not all(
            type(usage.get(k)) is int and usage[k] >= 0
            for k in ("prompt_tokens", "completion_tokens")
        )
    ):
        raise IncompleteStream(usage)
    return {
        "choices": [{"message": {"content": "".join(text)}, "finish_reason": finish}],
        "usage": usage,
    }, first
