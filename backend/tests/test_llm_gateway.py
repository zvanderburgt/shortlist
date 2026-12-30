"""Offline respx + async SQLite unit tests for OpenAICompatClient and fail-closed budget ledger."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
import respx
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings
from app.db.models import Base, LlmRun, User
from app.llm.errors import BudgetExceededError, LLMRequestError, StructuredOutputError
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient, build_chat_completions_url
from app.logging import scrub_sensitive_fields
from app.resume.schemas import ExtractedClaimsPayload


@pytest.fixture
async def db_session_factory(tmp_path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    # Concurrent reservations and finalizations need separate transactions.
    # In-memory SQLite shares one connection across all async sessions.
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'ledger.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _create_user(
    factory: async_sessionmaker[AsyncSession],
    email: str = "test@local",
) -> User:
    user = User(id=uuid.uuid4(), email=email, password_hash=None)
    async with factory() as session:
        session.add(user)
        await session.commit()
    return user


def _chat_completion_payload(
    content: str,
    *,
    prompt_tokens: int = 120,
    completion_tokens: int = 80,
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-synthetic",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def test_build_chat_completions_url_preserves_opencode_prefixes() -> None:
    assert (
        build_chat_completions_url("https://opencode.ai/inference/go/openai/v1")
        == "https://opencode.ai/inference/go/openai/v1/chat/completions"
    )
    assert (
        build_chat_completions_url("https://opencode.ai/inference/")
        == "https://opencode.ai/inference/chat/completions"
    )
    assert (
        build_chat_completions_url("https://api.openai.com/v1/chat/completions")
        == "https://api.openai.com/v1/chat/completions"
    )


async def test_opencode_headers_and_per_attempt_usage_cost_accounting(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user = await _create_user(db_session_factory)
    settings = Settings(
        _env_file=None,
        llm_base_url="https://opencode.example/inference/go/openai/v1",
        llm_api_key="sk-synthetic-opencode-key",
        llm_fast_model="deepseek-v4.1-flash",
        llm_custom_headers_json='{"User-Agent":"shortlist/0.1","x-opencode-session":"sess-42"}',
        llm_model_pricing_json='{"deepseek-v4.1-flash":{"input_per_1m":"1.00","output_per_1m":"2.00"}}',
    )
    ledger = LlmBudgetLedger(db_session_factory, settings)

    valid_json = json.dumps(
        {
            "claims": [
                {
                    "category": "metric",
                    "employer_or_context": "Northstar Logistics",
                    "date_range": "2021-2024",
                    "claim_text": "Reduced p95 latency from 800ms to 200ms.",
                }
            ]
        }
    )

    async def no_sleep(_seconds: float) -> None:
        return None

    with respx.mock(assert_all_called=True) as router:
        route = router.post(
            "https://opencode.example/inference/go/openai/v1/chat/completions"
        ).mock(
            return_value=httpx.Response(
                200,
                json=_chat_completion_payload(
                    valid_json, prompt_tokens=1000, completion_tokens=500
                ),
            )
        )
        client = OpenAICompatClient(settings, ledger, sleep_fn=no_sleep)
        result = await client.complete_structured(
            user_id=user.id,
            task_type="extract_claims",
            messages=[
                {"role": "system", "content": "Extract claims."},
                {"role": "user", "content": "Reduced p95 latency from 800ms to 200ms."},
            ],
            response_schema=ExtractedClaimsPayload,
            prompt_version="v1",
            prompt_hash="a" * 64,
        )

    assert route.call_count == 1
    sent_headers = route.calls[0].request.headers
    assert sent_headers["authorization"] == "Bearer sk-synthetic-opencode-key"
    assert sent_headers["user-agent"] == "shortlist/0.1"
    assert sent_headers["x-opencode-session"] == "sess-42"

    assert len(result.parsed.claims) == 1
    assert result.attempts == 1
    assert result.repair_used is False
    assert result.input_tokens == 1000
    assert result.output_tokens == 500
    # (1000 * 1.00 + 500 * 2.00) / 1_000_000 = 0.002000
    assert result.cost_usd == Decimal("0.002000")

    async with db_session_factory() as session:
        stmt = select(LlmRun).where(LlmRun.user_id == user.id)
        runs = list((await session.execute(stmt)).scalars())
    assert len(runs) == 1
    assert runs[0].status == "succeeded"
    assert runs[0].prompt_version == "v1"
    assert runs[0].prompt_hash == "a" * 64
    assert runs[0].input_tokens == 1000
    assert runs[0].output_tokens == 500
    assert runs[0].cost_usd == Decimal("0.002000")
    assert runs[0].latency_ms is not None


async def test_bounded_retries_record_each_attempt_and_stop_on_400(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user = await _create_user(db_session_factory)
    settings = Settings(
        _env_file=None,
        llm_base_url="https://llm.example/v1",
        llm_api_key="sk-synthetic",
        llm_fast_model="gpt-4o-mini",
        llm_max_retries=2,
    )
    ledger = LlmBudgetLedger(db_session_factory, settings)

    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)

    valid_json = json.dumps({"claims": []})

    with respx.mock(assert_all_called=True) as router:
        route = router.post("https://llm.example/v1/chat/completions").mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "1"}),
                httpx.Response(503),
                httpx.Response(
                    200,
                    json=_chat_completion_payload(
                        valid_json, prompt_tokens=50, completion_tokens=10
                    ),
                ),
            ]
        )
        client = OpenAICompatClient(settings, ledger, sleep_fn=fake_sleep)
        result = await client.complete_structured(
            user_id=user.id,
            task_type="extract_claims",
            messages=[{"role": "user", "content": "resume"}],
            response_schema=ExtractedClaimsPayload,
        )

    assert route.call_count == 3
    assert len(sleep_calls) == 2
    assert result.attempts == 3

    async with db_session_factory() as session:
        runs = list(
            (
                await session.execute(
                    select(LlmRun)
                    .where(LlmRun.user_id == user.id)
                    .order_by(LlmRun.created_at.asc())
                )
            ).scalars()
        )
    assert len(runs) == 3
    assert [r.status for r in runs] == ["http_error", "http_error", "succeeded"]
    assert [r.error_code for r in runs] == ["http_429", "http_503", None]
    assert runs[0].input_tokens == runs[0].output_tokens == runs[0].cost_usd == 0
    assert runs[1].diagnostics["usage_estimated"] and runs[1].cost_usd > 0

    # Non-retryable 400 fails immediately without retrying
    with respx.mock(assert_all_called=True) as router:
        route_400 = router.post("https://llm.example/v1/chat/completions").mock(
            return_value=httpx.Response(400, json={"error": "bad request"})
        )
        client = OpenAICompatClient(settings, ledger, sleep_fn=fake_sleep)
        with pytest.raises(LLMRequestError) as exc_info:
            await client.complete_structured(
                user_id=user.id,
                task_type="extract_claims",
                messages=[{"role": "user", "content": "resume"}],
                response_schema=ExtractedClaimsPayload,
            )
    assert route_400.call_count == 1
    assert exc_info.value.status_code == 400


async def test_structured_validation_triggers_at_most_one_repair(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user = await _create_user(db_session_factory)
    settings = Settings(
        _env_file=None,
        llm_base_url="https://llm.example/v1",
        llm_api_key="sk-synthetic",
        llm_fast_model="gpt-4o-mini",
        llm_max_retries=0,
    )
    ledger = LlmBudgetLedger(db_session_factory, settings)

    async def no_sleep(_seconds: float) -> None:
        return None

    bad_category_json = json.dumps(
        {
            "claims": [
                {
                    "category": "invalid_category",
                    "employer_or_context": "Acme",
                    "claim_text": "Shipped API.",
                }
            ]
        }
    )
    repaired_json = json.dumps(
        {
            "claims": [
                {
                    "category": "role",
                    "employer_or_context": "Acme",
                    "claim_text": "Shipped API.",
                }
            ]
        }
    )

    # Case 1: Initial fails Pydantic validation -> 1 repair succeeds
    with respx.mock(assert_all_called=True) as router:
        route = router.post("https://llm.example/v1/chat/completions").mock(
            side_effect=[
                httpx.Response(
                    200,
                    json=_chat_completion_payload(
                        bad_category_json, prompt_tokens=100, completion_tokens=40
                    ),
                ),
                httpx.Response(
                    200,
                    json=_chat_completion_payload(
                        repaired_json, prompt_tokens=180, completion_tokens=45
                    ),
                ),
            ]
        )
        client = OpenAICompatClient(settings, ledger, sleep_fn=no_sleep)
        result = await client.complete_structured(
            user_id=user.id,
            task_type="extract_claims",
            messages=[{"role": "user", "content": "resume"}],
            response_schema=ExtractedClaimsPayload,
        )

    assert route.call_count == 2
    for call in route.calls:
        payload = json.loads(call.request.content)
        assert "max_tokens" not in payload and "max_completion_tokens" not in payload
    assert result.repair_used is True
    assert result.attempts == 2
    assert result.input_tokens == 280
    assert result.output_tokens == 85
    assert result.parsed.claims[0].category == "role"

    # Case 2: Both initial and repair fail -> raises StructuredOutputError after exactly 2 calls
    with respx.mock(assert_all_called=True) as router:
        route_fail = router.post("https://llm.example/v1/chat/completions").mock(
            side_effect=[
                httpx.Response(
                    200, json=_chat_completion_payload("not valid json", completion_tokens=20000)
                ),
                httpx.Response(200, json=_chat_completion_payload("still {bad json")),
            ]
        )
        client = OpenAICompatClient(settings, ledger, sleep_fn=no_sleep)
        with pytest.raises(StructuredOutputError):
            await client.complete_structured(
                user_id=user.id,
                task_type="extract_claims",
                messages=[{"role": "user", "content": "resume"}],
                response_schema=ExtractedClaimsPayload,
            )

    assert route_fail.call_count == 2


async def test_fail_closed_daily_and_monthly_caps(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user = await _create_user(db_session_factory)
    now = datetime.now(UTC)

    # 1. Daily token cap
    token_settings = Settings(_env_file=None, max_daily_tokens=50, max_daily_requests=100)
    token_ledger = LlmBudgetLedger(db_session_factory, token_settings)
    with pytest.raises(BudgetExceededError) as exc_tok:
        await token_ledger.reserve_attempt(
            user_id=user.id,
            task_type="extract_claims",
            model_id="gpt-4o-mini",
            prompt_version="v1",
            prompt_hash="h",
            estimated_input_tokens=60,
        )
    assert exc_tok.value.cap_type == "max_daily_tokens"

    # 2. Daily USD cap
    async with db_session_factory() as session:
        session.add(
            LlmRun(
                user_id=user.id,
                task_type="extract_claims",
                model_id="gpt-4o",
                input_tokens=10,
                output_tokens=10,
                cost_usd=Decimal("1.990000"),
                status="succeeded",
                created_at=now,
            )
        )
        await session.commit()

    usd_settings = Settings(
        _env_file=None,
        daily_usd_cap=Decimal("2.00"),
        monthly_usd_cap=Decimal("25.00"),
        llm_model_pricing_json='{"expensive-model":{"input_per_1m":"1000.00","output_per_1m":"1000.00"}}',
    )
    usd_ledger = LlmBudgetLedger(db_session_factory, usd_settings)
    with pytest.raises(BudgetExceededError) as exc_daily_usd:
        await usd_ledger.reserve_attempt(
            user_id=user.id,
            task_type="extract_claims",
            model_id="expensive-model",
            prompt_version="v1",
            prompt_hash="h",
            estimated_input_tokens=100,  # costs $0.10 -> 1.99 + 0.10 > 2.00
        )
    assert exc_daily_usd.value.cap_type == "daily_usd_cap"

    # 3. Monthly USD cap (seed earlier-in-month spend on a separate user)
    user_m = await _create_user(db_session_factory, email="month@local")
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    earlier_this_month = month_start + timedelta(minutes=5)
    async with db_session_factory() as session:
        session.add(
            LlmRun(
                user_id=user_m.id,
                task_type="extract_claims",
                model_id="gpt-4o",
                input_tokens=10,
                output_tokens=10,
                cost_usd=Decimal("5.000000"),
                status="succeeded",
                created_at=earlier_this_month,
            )
        )
        await session.commit()

    monthly_settings = Settings(
        _env_file=None,
        daily_usd_cap=Decimal("10.00"),
        monthly_usd_cap=Decimal("5.00"),
    )
    monthly_ledger = LlmBudgetLedger(db_session_factory, monthly_settings)
    with pytest.raises(BudgetExceededError) as exc_monthly:
        await monthly_ledger.reserve_attempt(
            user_id=user_m.id,
            task_type="extract_claims",
            model_id="gpt-4o-mini",
            prompt_version="v1",
            prompt_hash="h",
            estimated_input_tokens=10,
        )
    assert exc_monthly.value.cap_type == "monthly_usd_cap"


async def test_concurrent_attempts_respect_request_and_token_caps_fail_closed(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user = await _create_user(db_session_factory, email="concurrent@local")
    settings = Settings(
        _env_file=None,
        llm_base_url="https://llm.example/v1",
        llm_api_key="sk-synthetic",
        llm_fast_model="gpt-4o-mini",
        llm_max_retries=0,
        max_daily_requests=3,
        max_daily_tokens=100_000,
    )
    ledger = LlmBudgetLedger(db_session_factory, settings)

    valid_json = json.dumps({"claims": []})

    async def slow_handler(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.03)
        return httpx.Response(
            200,
            json=_chat_completion_payload(valid_json, prompt_tokens=40, completion_tokens=10),
        )

    with respx.mock() as router:
        route = router.post("https://llm.example/v1/chat/completions").mock(
            side_effect=slow_handler
        )
        client = OpenAICompatClient(settings, ledger)
        results = await asyncio.gather(
            *[
                client.complete_structured(
                    user_id=user.id,
                    task_type="extract_claims",
                    messages=[{"role": "user", "content": f"resume {idx}"}],
                    response_schema=ExtractedClaimsPayload,
                )
                for idx in range(8)
            ],
            return_exceptions=True,
        )

    succeeded = [r for r in results if not isinstance(r, BaseException)]
    blocked = [r for r in results if isinstance(r, BudgetExceededError)]
    assert len(succeeded) == 3
    assert len(blocked) == 5
    assert route.call_count == 3

    async with db_session_factory() as session:
        stmt = select(LlmRun).where(LlmRun.user_id == user.id)
        runs = list((await session.execute(stmt)).scalars())
    assert sum(1 for r in runs if r.status == "succeeded") == 3
    assert sum(1 for r in runs if r.status == "budget_blocked") == 5


async def test_concurrent_attempts_respect_token_and_usd_caps_fail_closed(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # 1. Concurrent token cap: each prompt estimates ~76 tokens (240 chars // 4 + 16 = 76).
    # With max_daily_tokens=160, at most 2 concurrent calls (154 <= 160) can reserve; 3rd blocks.
    user_tok = await _create_user(db_session_factory, email="conc-tok@local")
    tok_settings = Settings(
        _env_file=None,
        llm_base_url="https://llm.example/v1",
        llm_api_key="sk-synthetic",
        llm_fast_model="gpt-4o-mini",
        llm_max_retries=0,
        max_daily_requests=50,
        max_daily_tokens=160,
        llm_extract_claims_tokens=1,
    )
    tok_ledger = LlmBudgetLedger(db_session_factory, tok_settings)
    valid_json = json.dumps({"claims": []})
    prompt_body = "x" * 240

    async def slow_tok_handler(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.02)
        return httpx.Response(
            200,
            json=_chat_completion_payload(valid_json, prompt_tokens=60, completion_tokens=10),
        )

    with respx.mock() as router:
        route = router.post("https://llm.example/v1/chat/completions").mock(
            side_effect=slow_tok_handler
        )
        client = OpenAICompatClient(tok_settings, tok_ledger)
        results = await asyncio.gather(
            *[
                client.complete_structured(
                    user_id=user_tok.id,
                    task_type="extract_claims",
                    messages=[{"role": "user", "content": prompt_body}],
                    response_schema=ExtractedClaimsPayload,
                )
                for _ in range(5)
            ],
            return_exceptions=True,
        )

    assert sum(1 for r in results if not isinstance(r, BaseException)) == 2
    assert (
        sum(
            1
            for r in results
            if isinstance(r, BudgetExceededError) and r.cap_type == "max_daily_tokens"
        )
        == 3
    )
    assert route.call_count == 2

    # 2. Concurrent USD cap: each reserved input costs $0.76 (76 tokens @ $10,000/1M);
    # with daily_usd_cap=$1.60, at most 2 concurrent calls can reserve ($1.54 <= $1.60).
    user_usd = await _create_user(db_session_factory, email="conc-usd@local")
    usd_settings = Settings(
        _env_file=None,
        llm_base_url="https://llm.example/v1",
        llm_api_key="sk-synthetic",
        llm_fast_model="pricey-test",
        llm_max_retries=0,
        max_daily_requests=50,
        max_daily_tokens=100_000,
        daily_usd_cap=Decimal("1.60"),
        llm_extract_claims_tokens=1,
        monthly_usd_cap=Decimal("50.00"),
        llm_model_pricing_json='{"pricey-test":{"input_per_1m":"10000","output_per_1m":"10000"}}',
    )
    usd_ledger = LlmBudgetLedger(db_session_factory, usd_settings)

    with respx.mock() as router:
        route_usd = router.post("https://llm.example/v1/chat/completions").mock(
            side_effect=slow_tok_handler
        )
        client_usd = OpenAICompatClient(usd_settings, usd_ledger)
        usd_results = await asyncio.gather(
            *[
                client_usd.complete_structured(
                    user_id=user_usd.id,
                    task_type="extract_claims",
                    messages=[{"role": "user", "content": prompt_body}],
                    response_schema=ExtractedClaimsPayload,
                )
                for _ in range(5)
            ],
            return_exceptions=True,
        )

    assert sum(1 for r in usd_results if not isinstance(r, BaseException)) == 2
    assert (
        sum(
            1
            for r in usd_results
            if isinstance(r, BudgetExceededError) and r.cap_type == "daily_usd_cap"
        )
        == 3
    )
    assert route_usd.call_count == 2


async def test_timeout_retries_bounded_and_records_attempts(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user = await _create_user(db_session_factory, email="timeout@local")
    settings = Settings(
        _env_file=None,
        llm_base_url="https://llm.example/v1",
        llm_api_key="sk-synthetic",
        llm_fast_model="gpt-4o-mini",
        llm_max_retries=1,
    )
    ledger = LlmBudgetLedger(db_session_factory, settings)

    async def no_sleep(_seconds: float) -> None:
        return None

    with respx.mock(assert_all_called=True) as router:
        route = router.post("https://llm.example/v1/chat/completions").mock(
            side_effect=httpx.ReadTimeout("timed out")
        )
        client = OpenAICompatClient(settings, ledger, sleep_fn=no_sleep)
        with pytest.raises(LLMRequestError) as exc_info:
            await client.complete_structured(
                user_id=user.id,
                task_type="extract_claims",
                messages=[{"role": "user", "content": "resume"}],
                response_schema=ExtractedClaimsPayload,
            )

    assert route.call_count == 2
    assert exc_info.value.error_code == "timeout"

    async with db_session_factory() as session:
        stmt = select(LlmRun).where(LlmRun.user_id == user.id)
        runs = list((await session.execute(stmt)).scalars())
    assert len(runs) == 2
    assert all(r.status == "timeout" and r.error_code == "timeout" for r in runs)
    assert all(r.diagnostics["usage_estimated"] and r.cost_usd > 0 for r in runs)


def test_structlog_scrubber_redacts_secrets_and_pii() -> None:
    event = scrub_sensitive_fields(
        None,
        "info",
        {
            "event": "Authorization: Bearer sk-secret-123456789 for alice@example.test",
            "api_key": "sk-secret-123456789",
            "headers": {"X-Api-Key": "private-anthropic-key"},
            "raw_text": "Private resume text",
            "contact_header": {"full_name": "Jordan Vance", "phone": "416-555-0199"},
            "input_tokens": 120,
            "output_tokens": 45,
        },
    )
    serialized = json.dumps(event)
    assert "sk-secret-123456789" not in serialized
    assert "private-anthropic-key" not in serialized
    assert "alice@example.test" not in serialized
    assert "Private resume text" not in serialized
    assert "Jordan Vance" not in serialized
    assert "416-555-0199" not in serialized
    # Safe operational telemetry stays intact
    assert event["input_tokens"] == 120
    assert event["output_tokens"] == 45

    # Verify structlog pipeline runs cleanly with scrub_sensitive_fields
    captured: list[dict[str, Any]] = []
    with structlog.testing.capture_logs() as cap:
        logger = structlog.wrap_logger(
            structlog.PrintLogger(),
            processors=[scrub_sensitive_fields],
        )
        assert logger is not None
        captured.extend(cap)


def _test_completion(client, user, **kwargs):
    return client.complete_structured(
        user_id=user.id,
        task_type="extract_jd",
        messages=[{"role": "user", "content": "test"}],
        response_schema=ExtractedClaimsPayload,
        **kwargs,
    )


@pytest.mark.parametrize(
    "usage, expected, estimated",
    [
        (None, (17, 4096), True),
        ("unavailable", (17, 4096), True),
        ({"input_tokens": 44}, (44, 4096), True),
        ({"completion_tokens": 7}, (17, 7), True),
        ({"prompt_tokens": -1, "output_tokens": 8}, (17, 8), True),
        ({"prompt_tokens": 0, "completion_tokens": False}, (0, 4096), True),
        ({"input_tokens": 3.5, "output_tokens": "0"}, (17, 4096), True),
        ({"input_tokens": 2**64, "output_tokens": 0}, (17, 0), True),
        ({"prompt_tokens": 0, "completion_tokens": 0}, (0, 0), False),
        ({"input_tokens": 25, "output_tokens": 12}, (25, 12), False),
    ],
)
async def test_only_unknown_counts_keep_reservation(test_env, usage, expected, estimated):
    factory, user, _, cfg = test_env
    ledger = LlmBudgetLedger(factory, cfg)
    body = _chat_completion_payload('{"claims":[]}')
    if usage is None:
        del body["usage"]
    else:
        body["usage"] = usage
    with respx.mock() as router:
        router.post(build_chat_completions_url(cfg.llm_base_url)).respond(200, json=body)
        result = await _test_completion(OpenAICompatClient(cfg, ledger), user)
    snapshot = await ledger.get_usage_snapshot(user.id)
    (run,) = snapshot.recent_runs
    assert (result.input_tokens, result.output_tokens) == expected
    assert (run.input_tokens, run.output_tokens) == expected
    assert run.diagnostics.get("usage_estimated", False) is estimated
    assert snapshot.daily_tokens == sum(expected)
    assert (snapshot.daily_cost_usd > 0) == bool(sum(expected))
    assert result.cost_usd == run.cost_usd == snapshot.daily_cost_usd


@pytest.mark.parametrize("interrupted", [False, True])
async def test_missing_usage_prevents_a_second_dispatch_over_budget(test_env, interrupted):
    factory, user, _, cfg = test_env
    cfg.max_daily_tokens = 4200
    cfg.llm_max_retries = 1
    ledger = LlmBudgetLedger(factory, cfg)
    client = OpenAICompatClient(cfg, ledger, sleep_fn=lambda delay: asyncio.sleep(0))
    with respx.mock() as router:
        route = router.post(build_chat_completions_url(cfg.llm_base_url))
        if interrupted:
            route.mock(side_effect=httpx.ReadTimeout("after dispatch"))
        else:
            body = _chat_completion_payload('{"claims":[]}')
            del body["usage"]
            route.respond(200, json=body)
            await _test_completion(client, user)
        with pytest.raises(BudgetExceededError):
            await _test_completion(client, user)
        assert route.call_count == 1
    totals = await ledger.get_usage_snapshot(user.id)
    assert totals.daily_requests == 1 and totals.daily_tokens == 4113
    assert totals.daily_cost_usd > 0


@pytest.mark.parametrize(
    "error, estimated",
    [
        (httpx.ConnectTimeout, False),
        (httpx.PoolTimeout, False),
        (httpx.ConnectError, False),
        (httpx.ReadError, True),
        (httpx.WriteTimeout, True),
        (asyncio.CancelledError, True),
    ],
)
async def test_transport_accounting_depends_on_dispatch(test_env, error, estimated):
    factory, user, _, cfg = test_env
    ledger = LlmBudgetLedger(factory, cfg)

    async def interrupted(request):
        raise error("interrupted")

    async with httpx.AsyncClient(transport=httpx.MockTransport(interrupted)) as http:
        client = OpenAICompatClient(cfg, ledger, http_client=http)
        with pytest.raises(
            asyncio.CancelledError if error is asyncio.CancelledError else LLMRequestError
        ):
            await _test_completion(client, user)
    snapshot = await ledger.get_usage_snapshot(user.id)
    (run,) = snapshot.recent_runs
    assert run.diagnostics.get("usage_estimated", False) is estimated
    assert snapshot.daily_tokens == (4113 if estimated else 0)
    assert (snapshot.daily_cost_usd > 0) is estimated


async def test_missing_usage_alone_does_not_indicate_truncation(test_env):
    factory, user, _, cfg = test_env
    ledger = LlmBudgetLedger(factory, cfg)
    initial = _chat_completion_payload('{"claims":')
    del initial["usage"]
    with respx.mock() as router:
        route = router.post(build_chat_completions_url(cfg.llm_base_url)).mock(
            side_effect=[
                httpx.Response(200, json=initial),
                httpx.Response(200, json=_chat_completion_payload('{"claims":[]}')),
            ]
        )
        result = await _test_completion(OpenAICompatClient(cfg, ledger), user)
    assert route.call_count == 2 and result.repair_used
    snapshot = await ledger.get_usage_snapshot(user.id)
    assert snapshot.daily_tokens == 4113 + 200
    invalid = next(r for r in snapshot.recent_runs if r.status == "validation_error")
    assert invalid.error_code == "invalid_json" and invalid.diagnostics["usage_estimated"]
