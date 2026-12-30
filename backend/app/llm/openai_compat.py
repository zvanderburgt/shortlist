"""Structured LLM gateway with retries, repair, and budget ledger."""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal, TypeVar

import httpx
import structlog
from pydantic import BaseModel, ValidationError

from app.config import DEFAULT_CLAIM_RESERVATION, Settings
from app.llm import anthropic, codex, plan
from app.llm.catalog import high_claim_limits, is_go_deepseek_flash, provider
from app.llm.diagnostics import IncompleteStream, counters, read_completion
from app.llm.errors import LLMError, LLMRequestError, StructuredOutputError
from app.llm.ledger import LlmBudgetLedger, opportunity_metadata
from app.llm.pricing import compute_cost_usd, estimate_input_tokens
from app.llm.siwc import Grant

logger = structlog.get_logger(__name__)

T = TypeVar("T", bound=BaseModel)

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)


def build_chat_completions_url(base_url: str) -> str:
    """Join `/chat/completions` cleanly while preserving custom path prefixes (e.g. OpenCode)."""
    stripped = base_url.strip().rstrip("/")
    if not stripped:
        raise ValueError("LLM_BASE_URL must not be empty")
    if stripped.endswith("/chat/completions"):
        return stripped
    return f"{stripped}/chat/completions"


async def _request_chat(client, url, headers, payload, started):
    if not payload.get("stream"):
        response = await client.post(url, headers=headers, json=payload)
        return response, None, None
    async with client.stream("POST", url, headers=headers, json=payload) as response:
        if response.status_code != 200:
            response.extensions["oversized"] = await plan.oversized(response)
            return response, None, None
        if "text/event-stream" not in response.headers.get("content-type", ""):
            await response.aread()
            return response, None, None
        try:
            body, first = await read_completion(response, started)
        except (ValueError, RecursionError):
            raise IncompleteStream from None
        return response, body, first


def _strip_json_code_fence(text: str) -> str:
    match = _CODE_FENCE_RE.match(text.strip())
    return match.group(1).strip() if match else text.strip()


def _extract_usage_tokens(usage: Any) -> tuple[int | None, int | None]:
    """Keep valid counters independently, including explicitly reported zero."""
    if not isinstance(usage, dict):
        return None, None

    def count(*names: str) -> int | None:
        for key in names:
            value = usage.get(key)
            if type(value) is int and 0 <= value <= 2**31 - 1:
                return value
        return None

    return count("prompt_tokens", "input_tokens"), count("completion_tokens", "output_tokens")


def _uncertain_status(status: int) -> bool:
    # Timeouts and upstream failures can follow a billable generation.
    return status >= 500 or status == 408 or 200 <= status < 300


def _extract_message_content(body: dict[str, Any]) -> str:
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise StructuredOutputError("LLM response contained no choices", error_code="empty_choices")
    first = choices[0]
    if not isinstance(first, dict):
        raise StructuredOutputError("Invalid LLM choice payload", error_code="invalid_choice")
    if first.get("finish_reason") in ("length", "max_tokens"):
        raise StructuredOutputError("Model reached output limit", error_code="output_limit")
    if first.get("finish_reason") == "context_too_large":
        raise StructuredOutputError("Model reached context limit", error_code="context_too_large")
    if first.get("finish_reason") == "content_filter":
        raise StructuredOutputError("Provider declined the request", error_code="content_filter")
    message = first.get("message")
    if not isinstance(message, dict):
        raise StructuredOutputError("LLM choice missing message", error_code="missing_message")
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            item.get("text", "")
            for item in content
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        ]
        return "".join(parts)
    raise StructuredOutputError("LLM message content was empty", error_code="empty_content")


def _compute_backoff_seconds(attempt: int, retry_after_header: str | None) -> float:
    if retry_after_header:
        try:
            retry_after = float(retry_after_header.strip())
            if retry_after > 0:
                return min(retry_after, 10.0)
        except ValueError:
            pass
    base = min(0.5 * (2**attempt), 8.0)
    return base + random.uniform(0.0, 0.25)


@dataclass
class AttemptOutcome:
    """Result of one HTTP attempt (already recorded in llm_runs)."""

    raw_content: str
    diagnostics: dict
    at_limit: bool
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    latency_ms: int
    run_id: uuid.UUID


@dataclass
class StructuredCompletionResult[M: BaseModel]:
    """Validated Pydantic model plus aggregate usage metadata across attempts."""

    parsed: M
    model_id: str
    attempts: int
    repair_used: bool
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    latency_ms: int
    run_id: uuid.UUID | None = None


class OpenAICompatClient:
    """Shared client for Chat Completions, Claude Messages and ChatGPT plan routes."""

    def __init__(
        self,
        settings: Settings,
        ledger: LlmBudgetLedger,
        *,
        http_client: httpx.AsyncClient | None = None,
        on_rejection: Callable[[], Awaitable[None]] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._ledger = ledger
        self._http_client = http_client
        self._on_rejection = on_rejection
        self._sleep = sleep_fn
        # Durable imports own cancellation and keep a live session ticket.
        self.no_response_timeout = False
        # Opt in per request to aggregate the exact ledger entries, including failures.
        self.attempt_ids: list[uuid.UUID] | None = None

    def _build_headers(self, cfg) -> dict[str, str]:
        headers: dict[str, str] = {}
        for key, value in cfg.llm_custom_headers.items():
            headers[key] = value
        headers["Content-Type"] = "application/json"
        headers["Accept"] = "application/json"
        if cfg.llm_api_key:
            headers["Authorization"] = f"Bearer {cfg.llm_api_key}"
        return headers

    def _chat_request(
        self, cfg, model_id, messages, response_schema, mode, task_type, reservation_only
    ):
        url = build_chat_completions_url(cfg.llm_base_url)
        headers = self._build_headers(cfg)
        payload = {
            "model": model_id,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": response_schema.__name__,
                    "schema": response_schema.model_json_schema(),
                },
            },
        }
        vendor = provider(cfg.llm_base_url)
        if mode != "default":
            if vendor == "openrouter":
                payload["reasoning"] = {"effort": mode}
            elif mode in {"disabled", "enabled"}:
                payload["thinking"] = {"type": mode}
            else:
                payload["reasoning_effort"] = mode

        # Some reasoning models reject temperature, even at zero. Leave sampling
        # to the provider. Hidden reasoning shares the visible completion budget.
        modern = bool(re.match(r"^(?:gpt-[5-9]|o[134](?:-|$))", model_id))
        estimate_out = cfg.output_limit(task_type, mode)
        estimated_tokens = estimate_input_tokens(messages)
        if task_type == "connection_test":
            estimated_tokens += len(json.dumps(payload["response_format"]))
        if (
            vendor == "opencode-go"
            and task_type.removesuffix(":repair") == "extract_claims"
            and cfg.llm_go_stream_claims
        ):
            payload.update(stream=True, stream_options={"include_usage": True})
        limit = "max_completion_tokens" if vendor == "openai" or modern else "max_tokens"
        if not reservation_only:
            payload[limit] = estimate_out
        return url, headers, payload, estimated_tokens, estimate_out

    async def _post_with_retries(
        self,
        *,
        client: httpx.AsyncClient,
        user_id: uuid.UUID,
        task_type: str,
        model_id: str,
        slot: Literal["fast", "deep"],
        conversation: str,
        cfg: Settings,
        reservation_only: bool,
        timeout_seconds: float | None,
        messages: list[dict[str, str]],
        response_schema: type[BaseModel],
        prompt_version: str | None,
        prompt_hash: str | None,
        discovery_metadata: dict | None,
        still_allowed: Callable[[], Awaitable[bool]] | None = None,
    ) -> tuple[AttemptOutcome, int]:
        if timeout_seconds is not None:
            cfg = cfg.model_copy(update={"llm_timeout_seconds": timeout_seconds})
        mode = cfg.llm_deep_thinking if slot == "deep" else cfg.llm_fast_thinking
        if (
            mode == "default"
            and not cfg.plan_slot
            and is_go_deepseek_flash(cfg.llm_base_url, model_id)
            and task_type.removesuffix(":repair")
            in {"connection_test", "extract_jd", "match_skills", "discovery_opportunity"}
        ):
            mode = "disabled"
        grant = None
        vendor = "plan" if cfg.plan_slot else provider(cfg.llm_base_url)
        if cfg.plan_slot:
            if not cfg.codex_device:
                grant = Grant(cfg, user_id, cfg.plan_slot)
            payload = plan.request_body(model_id, messages, response_schema, mode)
            estimated_tokens = estimate_input_tokens(messages) + len(payload["instructions"])
            estimate_out = cfg.output_limit(task_type, mode)
        elif vendor == "anthropic":
            url = anthropic.BASE_URL + "/messages"
            headers = anthropic.headers(cfg)
            # Messages requires a hard max_tokens even for default claim extraction.
            reservation_only = False
            estimate_out = cfg.output_limit(task_type, mode)
            payload = anthropic.request_body(
                model_id, messages, response_schema, mode, estimate_out
            )
            estimated_tokens = estimate_input_tokens(messages) + len(
                json.dumps(payload["output_config"])
            )
        else:
            url, headers, payload, estimated_tokens, estimate_out = self._chat_request(
                cfg, model_id, messages, response_schema, mode, task_type, reservation_only
            )
            if vendor == "opencode-go":
                headers = {
                    k: v
                    for k, v in headers.items()
                    if k.lower() not in ("user-agent", "x-opencode-session")
                }
                headers.update({"User-Agent": "Shortlist/0.1", "x-opencode-session": conversation})
        diagnostics = dict(
            thinking=mode, output_limit=estimate_out, reservation_only=reservation_only
        )
        if task_type == "discovery_opportunity" and discovery_metadata:
            diagnostics.update(opportunity_metadata(discovery_metadata))
        max_attempts = 1 + self._settings.llm_max_retries
        attempts_made = 0

        dispatched = False
        for attempt in range(max_attempts):
            attempts_made += 1
            token = await grant.token() if grant else None
            run_id = await self._ledger.reserve_attempt(
                user_id=user_id,
                task_type=task_type,
                model_id=model_id,
                prompt_version=prompt_version,
                prompt_hash=prompt_hash,
                estimated_input_tokens=estimated_tokens,
                estimated_output_tokens=estimate_out,
                diagnostics=diagnostics,
                slot=slot,
            )
            if self.attempt_ids is not None:
                self.attempt_ids.append(run_id)
            started = time.monotonic()
            finalized = False
            first_text_ms = None
            streamed = None

            async def check_consent(reservation=run_id, *, dispatch=True):
                nonlocal finalized, dispatched
                try:
                    if still_allowed and not await still_allowed():
                        raise LLMError("Evidence changed", error_code="evidence_changed")
                    dispatched = dispatch
                except (Exception, asyncio.CancelledError):
                    # Consent checks run before dispatch, even when the provider goes offline.
                    await self._ledger.release_unsent(reservation)
                    finalized = True
                    raise

            async def fail(
                status, code, *, uncertain=True, usage=None, reservation=run_id, since=started
            ):
                nonlocal finalized
                if finalized:
                    return
                reported_in, reported_out = _extract_usage_tokens(usage)
                # Keep reservations when a model may have run. Connection setup
                # failures and explicit rejections still count as request attempts.
                estimate = dispatched and (uncertain or bool(usage))
                in_tok = (
                    reported_in if reported_in is not None else estimated_tokens if estimate else 0
                )
                out_tok = (
                    reported_out if reported_out is not None else estimate_out if estimate else 0
                )
                estimated = estimate and (reported_in is None or reported_out is None)
                await self._ledger.finalize_attempt(
                    reservation,
                    status=status,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=compute_cost_usd(model_id, in_tok, out_tok, cfg),
                    latency_ms=int((time.monotonic() - since) * 1000),
                    error_code=code,
                    diagnostics={"usage_estimated": True} if estimated else None,
                )
                finalized = True

            try:
                # Codex checks again immediately before it starts the actual turn.
                await check_consent(dispatch=not (cfg.plan_slot and cfg.codex_device))
                if cfg.plan_slot:
                    try:
                        if cfg.codex_device:
                            body = await codex.complete(
                                cfg,
                                user_id,
                                model_id,
                                mode,
                                messages,
                                response_schema,
                                check_consent=check_consent,
                                no_response_timeout=self.no_response_timeout,
                            )
                        else:
                            async with asyncio.timeout(timeout_seconds):
                                body = await plan.stream(client, token, payload, started)
                                first_text_ms = body.pop("first_text_ms", None)
                    except plan.PlanError as exc:
                        await fail(
                            "error",
                            f"chatgpt_{exc.status_code}",
                            uncertain=_uncertain_status(exc.status_code),
                            usage=exc.usage,
                        )
                        if exc.status_code == 413 and task_type.partition(":")[0] in (
                            "build_master",
                            "tailor_resume",
                            "review_resume",
                            "fit_resume",
                        ):
                            raise LLMRequestError(
                                "Context limit exceeded",
                                status_code=413,
                                error_code="context_too_large",
                            ) from exc
                        if exc.status_code == 503 and attempt + 1 < max_attempts:
                            await self._sleep(_compute_backoff_seconds(attempt, None))
                            continue
                        raise
                    latency_ms = int((time.monotonic() - started) * 1000)
                else:
                    async with asyncio.timeout(timeout_seconds):
                        response, streamed, first_text_ms = await _request_chat(
                            client, url, headers, payload, started
                        )
                    latency_ms = int((time.monotonic() - started) * 1000)

                if cfg.plan_slot or response.status_code == 200:
                    try:
                        if not cfg.plan_slot:
                            body = streamed if streamed is not None else response.json()
                        if not isinstance(body, dict):
                            raise ValueError("Expected object")
                        if vendor == "anthropic":
                            body = anthropic.completion(body)
                    except ValueError as exc:
                        await fail("error", "invalid_http_json")
                        raise LLMRequestError(
                            "Upstream LLM returned non-JSON HTTP 200 payload.",
                            status_code=200,
                            error_code="invalid_http_json",
                        ) from exc

                    reported_in, reported_out = _extract_usage_tokens(body.get("usage"))
                    in_tok = estimated_tokens if reported_in is None else reported_in
                    out_tok = estimate_out if reported_out is None else reported_out
                    cost = compute_cost_usd(model_id, in_tok, out_tok, cfg)
                    metrics = counters(body, reported_out, first_text_ms)
                    if reported_in is None or reported_out is None:
                        metrics["usage_estimated"] = True
                    # An estimate is never evidence of truncation.
                    at_limit = (
                        not reservation_only
                        and estimate_out > 0
                        and reported_out is not None
                        and reported_out >= estimate_out
                    )
                    try:
                        raw_content = _extract_message_content(body)
                    except StructuredOutputError as exc:
                        if at_limit and exc.error_code == "empty_content":
                            exc = StructuredOutputError(
                                "Model reached output limit", error_code="output_limit"
                            )
                        await self._ledger.finalize_attempt(
                            run_id,
                            status="validation_error",
                            diagnostics=metrics,
                            input_tokens=in_tok,
                            output_tokens=out_tok,
                            cost_usd=cost,
                            latency_ms=latency_ms,
                            error_code=exc.error_code,
                        )
                        finalized = True
                        raise exc
                    # Caller finalizes as succeeded or validation_error after Pydantic validation
                    finalized = True
                    return (
                        AttemptOutcome(
                            raw_content=raw_content,
                            at_limit=at_limit,
                            diagnostics=metrics,
                            input_tokens=in_tok,
                            output_tokens=out_tok,
                            cost_usd=cost,
                            latency_ms=latency_ms,
                            run_id=run_id,
                        ),
                        attempts_made,
                    )

                oversized = response.extensions.get("oversized")
                if oversized is None:
                    oversized = await plan.oversized(response)
                error_code = "context_too_large" if oversized else f"http_{response.status_code}"
                await fail(
                    "http_error", error_code, uncertain=_uncertain_status(response.status_code)
                )
                logger.warning(
                    "llm_http_error",
                    user_id=str(user_id),
                    task_type=task_type,
                    model_id=model_id,
                    attempt=attempts_made,
                    status_code=response.status_code,
                )

                if (
                    (
                        response.status_code in _RETRYABLE_STATUS_CODES
                        or (vendor == "anthropic" and response.status_code == 529)
                    )
                    and attempt < max_attempts - 1
                    and not (response.status_code == 504 and timeout_seconds is not None)
                ):
                    delay = _compute_backoff_seconds(attempt, response.headers.get("Retry-After"))
                    await self._sleep(delay)
                    continue

                if response.status_code in {401, 403, 404} and self._on_rejection:
                    await self._on_rejection()
                raise LLMRequestError(
                    f"Upstream LLM returned HTTP {response.status_code}.",
                    status_code=response.status_code,
                    error_code=error_code,
                )

            except IncompleteStream as exc:
                await fail("error", "incomplete_stream", usage=exc.usage)
                raise LLMRequestError(
                    "Incomplete response or missing usage.", error_code="incomplete_stream"
                ) from None
            except (httpx.TimeoutException, TimeoutError) as exc:
                connect_timeout = (
                    isinstance(exc, httpx.ConnectTimeout)
                    and task_type.removesuffix(":repair") == "extract_claims"
                )
                error_code = "connect_timeout" if connect_timeout else "timeout"
                await fail(
                    "timeout",
                    error_code,
                    uncertain=not isinstance(exc, (httpx.ConnectTimeout, httpx.PoolTimeout)),
                )
                logger.warning(
                    "llm_request_timeout",
                    user_id=str(user_id),
                    task_type=task_type,
                    model_id=model_id,
                    attempt=attempts_made,
                )
                # Only connection setup is safe to retry: no resume was sent yet.
                retry_connect = connect_timeout and attempt == 0
                if (timeout_seconds is None or retry_connect) and attempt < max_attempts - 1:
                    await self._sleep(_compute_backoff_seconds(attempt, None))
                    continue
                raise LLMRequestError(
                    "Upstream LLM request timed out.",
                    error_code=error_code,
                ) from exc

            except httpx.TransportError as exc:
                await fail(
                    "error",
                    "transport_error",
                    uncertain=not isinstance(exc, (httpx.ConnectError, httpx.ProxyError)),
                )
                logger.warning(
                    "llm_transport_error",
                    user_id=str(user_id),
                    task_type=task_type,
                    model_id=model_id,
                    attempt=attempts_made,
                )
                if timeout_seconds is None and attempt < max_attempts - 1:
                    await self._sleep(_compute_backoff_seconds(attempt, None))
                    continue
                raise LLMRequestError(
                    "Upstream LLM transport failure.",
                    error_code="transport_error",
                ) from exc

            finally:
                if not finalized:
                    await fail("error", "unexpected_error")

        raise LLMRequestError("Exhausted LLM retry attempts.", error_code="retries_exhausted")

    @staticmethod
    def _validate_structured(
        raw_content: str, response_schema: type[T]
    ) -> tuple[T | None, str | None, str | None]:
        cleaned = _strip_json_code_fence(raw_content)
        try:
            parsed_json = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            msg = f"Invalid JSON syntax at line {exc.lineno}, col {exc.colno}: {exc.msg}"
            return None, "invalid_json", msg

        try:
            validated = response_schema.model_validate(parsed_json)
            return validated, None, None
        except ValidationError as exc:
            compact_errors = [
                {
                    "loc": ".".join(str(part) for part in err.get("loc", ())),
                    "msg": err.get("msg", "validation error"),
                    "type": err.get("type", "value_error"),
                }
                for err in exc.errors()[:10]
            ]
            return None, "schema_validation_error", json.dumps(compact_errors)

    async def complete_structured(
        self,
        *,
        user_id: uuid.UUID,
        task_type: str,
        messages: list[dict[str, str]],
        response_schema: type[T],
        model: str | None = None,
        slot: Literal["fast", "deep"] = "fast",
        prompt_version: str | None = None,
        prompt_hash: str | None = None,
        timeout_seconds: float | None = None,
        discovery_metadata: dict | None = None,
        still_allowed: Callable[[], Awaitable[bool]] | None = None,
    ) -> StructuredCompletionResult[T]:
        """Call the selected provider, validate with Pydantic, and run at most one repair."""
        configured_model = (
            self._settings.llm_deep_model if slot == "deep" else self._settings.llm_fast_model
        )
        model_id = (model or configured_model).strip()
        if not model_id:
            raise ValueError("LLM model ID must not be empty")
        cfg = self._settings.for_slot(slot)
        # Older .env files explicitly set the default claim reservation.
        reservation_only = bool(cfg.plan_slot) or (
            task_type == "extract_claims"
            and cfg.llm_extract_claims_tokens == DEFAULT_CLAIM_RESERVATION
        )
        if (
            task_type == "extract_claims"
            and slot == "deep"
            and model_id == configured_model
            and (limits := high_claim_limits(self._settings))
        ):
            reservation_only = reservation_only and cfg.llm_go_high_claims_tokens is None
            cfg = cfg.model_copy(update={"llm_extract_claims_tokens": limits[0]})
            timeout_seconds = limits[1]

        if self.no_response_timeout:
            timeout_seconds = None
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(
            trust_env=not bool(cfg.plan_slot),
            timeout=httpx.Timeout(
                self._settings.llm_timeout_seconds,
                read=None
                if self.no_response_timeout
                else timeout_seconds or self._settings.llm_timeout_seconds,
            ),
        )

        total_attempts = 0
        total_input_tokens = 0
        total_output_tokens = 0
        total_cost = Decimal("0")
        total_latency_ms = 0
        repair_used = False

        try:
            conversation = uuid.uuid4().hex
            current_messages = list(messages)
            for pass_idx in range(2):  # Pass 0: initial call; Pass 1: at most one targeted repair
                effective_task = task_type if pass_idx == 0 else f"{task_type}:repair"
                outcome, attempts = await self._post_with_retries(
                    client=client,
                    user_id=user_id,
                    task_type=effective_task,
                    model_id=model_id,
                    slot=slot,
                    conversation=conversation,
                    cfg=cfg,
                    reservation_only=reservation_only,
                    timeout_seconds=timeout_seconds,
                    messages=current_messages,
                    response_schema=response_schema,
                    prompt_version=prompt_version,
                    prompt_hash=prompt_hash,
                    discovery_metadata=discovery_metadata,
                    still_allowed=still_allowed,
                )
                total_attempts += attempts
                total_input_tokens += outcome.input_tokens
                total_output_tokens += outcome.output_tokens
                total_cost += outcome.cost_usd
                total_latency_ms += outcome.latency_ms

                validated, error_code, error_detail = self._validate_structured(
                    outcome.raw_content, response_schema
                )
                if validated is not None:
                    if task_type == "extract_claims" and isinstance(
                        getattr(validated, "claims", None), list
                    ):
                        outcome.diagnostics["claims_extracted"] = len(validated.claims)
                    await self._ledger.finalize_attempt(
                        outcome.run_id,
                        status="succeeded",
                        diagnostics=outcome.diagnostics,
                        input_tokens=outcome.input_tokens,
                        output_tokens=outcome.output_tokens,
                        cost_usd=outcome.cost_usd,
                        latency_ms=outcome.latency_ms,
                        error_code=None,
                    )
                    logger.info(
                        "llm_structured_succeeded",
                        user_id=str(user_id),
                        task_type=effective_task,
                        model_id=model_id,
                        prompt_version=prompt_version,
                        prompt_hash=prompt_hash,
                        input_tokens=outcome.input_tokens,
                        output_tokens=outcome.output_tokens,
                        cost_usd=str(outcome.cost_usd),
                        latency_ms=outcome.latency_ms,
                        repair_used=repair_used,
                    )
                    return StructuredCompletionResult(
                        run_id=outcome.run_id,
                        parsed=validated,
                        model_id=model_id,
                        attempts=total_attempts,
                        repair_used=repair_used,
                        input_tokens=total_input_tokens,
                        output_tokens=total_output_tokens,
                        cost_usd=total_cost,
                        latency_ms=total_latency_ms,
                    )

                # Some gateways omit finish_reason even when the completion was cut off.
                if outcome.at_limit and error_code == "invalid_json":
                    error_code = "output_limit"
                await self._ledger.finalize_attempt(
                    outcome.run_id,
                    status="validation_error",
                    diagnostics=outcome.diagnostics,
                    input_tokens=outcome.input_tokens,
                    output_tokens=outcome.output_tokens,
                    cost_usd=outcome.cost_usd,
                    latency_ms=outcome.latency_ms,
                    error_code=error_code,
                )
                logger.warning(
                    "llm_structured_validation_failed",
                    user_id=str(user_id),
                    task_type=effective_task,
                    model_id=model_id,
                    error_code=error_code,
                    pass_idx=pass_idx,
                )

                if error_code == "output_limit":
                    raise StructuredOutputError("Model reached output limit", error_code=error_code)
                if pass_idx == 0 and task_type not in {"connection_test", "discovery_opportunity"}:
                    repair_used = True
                    current_messages = [
                        *messages,
                        {"role": "assistant", "content": outcome.raw_content},
                        {
                            "role": "user",
                            "content": (
                                "Your previous JSON response failed schema validation with the "
                                f"following error: {error_detail}\n"
                                "Return ONLY corrected valid JSON strictly matching the schema. "
                                "Do not fabricate or add claims not present in the redacted resume."
                            ),
                        },
                    ]
                    continue

                raise StructuredOutputError(
                    "LLM output failed structured schema validation after one repair attempt.",
                    error_code=error_code or "schema_validation_error",
                )
        finally:
            if owns_client:
                await client.aclose()

        raise StructuredOutputError("Unexpected end of structured completion loop.")
