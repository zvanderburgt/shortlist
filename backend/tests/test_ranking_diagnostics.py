import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from app.db.models import DiscoveryRun, LlmRun, User
from app.jobs.opportunity import FORMAT_REVISION, Reviews
from app.llm.errors import BudgetExceededError, StructuredOutputError
from app.llm.ledger import LlmBudgetLedger, opportunity_metadata
from app.llm.openai_compat import OpenAICompatClient
from tests.conftest import _make_client_for_user


async def test_request_metadata_survives_retries_format_failures_and_budget_block(test_env):
    factory, owner, _, cfg = test_env
    cfg.llm_max_retries = 1
    run = DiscoveryRun(
        user_id=owner.id, trigger="ranking", status="running", queued_at=datetime.now(UTC)
    )
    async with factory.begin() as db:
        db.add(run)
        user = await db.get(User, owner.id)
        user.matching = dict(mode="fast", opportunity_review=True, daily_requests=4, daily_usd=None)
    ledger = LlmBudgetLedger(factory, cfg, discovery=True, discovery_run_id=run.id)
    metadata = dict(depth="initial", jobs=5, format_revision=FORMAT_REVISION)
    assert opportunity_metadata(dict(depth="private", jobs=True, format_revision="private")) == {}
    replies = iter([(503, ""), (200, "private invalid json"), (200, "{}"), (200, "length")])

    def respond(request):
        assert b"format_revision" not in request.content
        status, content = next(replies)
        choice = dict(
            message={"content": content}, finish_reason="length" if content == "length" else "stop"
        )
        return httpx.Response(status, json={"choices": [choice]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = OpenAICompatClient(cfg, ledger, http_client=http, sleep_fn=AsyncMock())
        options = dict(
            user_id=owner.id,
            task_type="discovery_opportunity",
            prompt_version="v2",
            messages=[],
            response_schema=Reviews,
            discovery_metadata=dict(
                metadata, text="private", discovery_run_id="private", valid_reviews=5
            ),
        )
        for code in ("invalid_json", "schema_validation_error", "output_limit"):
            with pytest.raises(StructuredOutputError) as failure:
                await client.complete_structured(**options)
            assert failure.value.error_code == code
        with pytest.raises(BudgetExceededError):
            await client.complete_structured(**options)
    async with factory() as db:
        rows = (await db.scalars(select(LlmRun))).all()
        assert len(rows) == 5
        for row in rows:
            assert opportunity_metadata(row.diagnostics) == metadata
            assert row.diagnostics["discovery_run_id"] == str(run.id)
            assert (
                "private" not in json.dumps(row.diagnostics)
                and "valid_reviews" not in row.diagnostics
            )
    async with _make_client_for_user(factory, owner, cfg) as api:
        response = await api.get(f"/api/sources/runs/{run.id}/diagnostics")
        assert "private" not in response.text
        data = response.json()
        for attempt in data["attempts"]:
            assert opportunity_metadata(attempt) == metadata and "validation" not in attempt
        (group,) = data["aggregates"]
        assert group["attempts"] == 5 and group["budget_blocked"] == 1
        assert group["requests"] == 4 and group["attempted_jobs"] == 20
        assert group["format_failures"] == 3 and group["provider_failures"] == 1
        assert group["errors"]["output_limit"] == 1
        assert group["validated_batches"] == group["zero_batches"] == 0


async def test_full_run_aggregates_exclude_unlinked_rows_and_private_fields(test_env):
    factory, owner, other, cfg = test_env
    start = datetime.now(UTC) - timedelta(minutes=10)
    retry = datetime.now(UTC).isoformat()
    initial = dict(ready=2, cooling=1, exhausted=0, next_retry_at=retry)
    queues = dict(
        initial=dict(initial, private=1), upgrade=dict(ready=1, next_retry_at="private"), private={}
    )
    run = DiscoveryRun(
        id=uuid4(),
        user_id=owner.id,
        trigger="ranking",
        queued_at=start,
        status="partial",
        report={
            "ranking": dict(
                queue_states=queues, failed_initial=2, failed_upgrade=1, private="private"
            )
        },
    )
    linked = dict(
        discovery_run_id=str(run.id), format_revision=FORMAT_REVISION, depth="initial", jobs=2
    )
    valid = dict(linked, valid_reviews=2, returned_items=2)

    def add(offset, diagnostics, *, status="succeeded", version="v2", uid=owner.id):
        db.add(
            LlmRun(
                user_id=uid,
                task_type="discovery_opportunity",
                model_id="private",
                status=status,
                prompt_version=version,
                created_at=start + timedelta(seconds=offset),
                input_tokens=10,
                output_tokens=3,
                latency_ms=20,
                cost_usd=Decimal("0.000123"),
                diagnostics=diagnostics,
            )
        )

    async with factory.begin() as db:
        db.add(run)
        # Exercise multiple streamed chunks. The first failed batch is outside the recent 50.
        add(1, dict(linked, valid_reviews=0, returned_items=0, job_issues={"missing": 2}))
        for i in range(2, 132):
            add(i, valid)
        add(
            132,
            dict(
                linked,
                valid_reviews=1,
                returned_items=3,
                claim_issues={"minus_one_tier": 1, "private": 10},
                reason_checks={"within_500": 2, "over_500": 1},
                job_issues={"duplicate": 1},
                quote_issues={"cross_field": 1, "title_company": 1, "empty": 1, "too_short": 1},
                invalid_fields={"other": 1, "private": 2},
                rejections={"claim_index": 1},
            ),
        )
        add(133, dict(linked, jobs=1, depth="full"), version="v1")  # stopped before validation
        add(134, dict(linked, jobs=1, depth="full"), version="v1", status="pending")
        add(135, dict(valid, discovery_run_id=str(uuid4())))
        add(136, valid, uid=other.id)
        add(
            137,
            {
                "valid_reviews": 1,
                "jobs": 1,
                "depth": "initial",
                "reason_checks": {"within_400": 1},
                "quote_issues": {"short_or_empty": 1},
                "raw": "private",
            },
            version="private",
        )
    async with _make_client_for_user(factory, owner, cfg) as api:
        response = await api.get(f"/api/sources/runs/{run.id}/diagnostics")
        assert all(value not in response.text for value in ("private", str(owner.id), str(run.id)))
        data = response.json()
    assert data["ranking"] == dict(
        failed_initial=2, failed_upgrade=1, queue_states=dict(initial=initial, upgrade={"ready": 1})
    )
    attempts = data["attempts"]
    assert data["attempts_truncated"] and len(attempts) == 50
    assert attempts[-1]["match"] == "time_window_only"
    assert attempts[-1]["validation"]["reason_checks"] == {"within_400": 1}
    assert attempts[-1]["validation"]["quote_issues"] == {"short_or_empty": 1}
    assert "validation" not in attempts[-3]
    full, broad = data["aggregates"]
    assert (
        full["depth"] == "full" and full["batch"] == "solo" and full["descriptions"] == "ordinary"
    )
    assert full["pending"] == full["succeeded"] == 1 and full["input_tokens"] == 10
    assert full["validated_batches"] == 0 and "valid_reviews" not in full
    assert (
        broad["depth"] == "initial"
        and broad["batch"] == "multi"
        and broad["descriptions"] == "shared"
    )
    assert broad["validated_batches"] == broad["requests"] == 132
    assert broad["attempted_jobs"] == 264 and broad["returned_items"] == 263
    assert broad["valid_reviews"] == 261 and broad["count_mismatches"] == 2
    assert broad["bad_batches"] == 2 and broad["zero_batches"] == 1
    assert broad["job_issues"] == {"missing": 2, "duplicate": 1}
    assert broad["claim_issues"] == {"minus_one_tier": 1}
    assert broad["rejections"] == {"claim_index": 1}
    assert broad["quote_issues"] == attempts[-4]["validation"]["quote_issues"]
    assert broad["reason_checks"] == {"within_500": 2, "over_500": 1}
    assert broad["latency_ms"] == 2640 and broad["unsuccessful_latency_ms"] == 20
    assert broad["input_tokens"] == 1320 and broad["unsuccessful_input_tokens"] == 10
    assert broad["output_tokens"] == 396 and broad["unsuccessful_output_tokens"] == 3
    assert Decimal(broad["cost_usd"]) == 132 * Decimal("0.000123")
    assert broad["tokens_per_valid_review"] == round(1716 / 261, 2)
    assert broad["valid_reviews_per_request"] == round(261 / 132, 3)
