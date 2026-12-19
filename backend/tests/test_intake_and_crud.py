"""End-to-end offline FastAPI + async SQLite + respx tests for Session 2 intake and CRUD flows."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
import respx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import User
from app.llm.pricing import GO_URL
from tests.conftest import _make_client_for_user

SYNTHETIC_RESUME_RAW = """Taylor Chen
Ottawa, ON K1P 5G4 | (613) 555-0188 | taylor.chen@example.test
https://linkedin.com/in/taylor-chen-dev | github.com/tchen-code

EXPERIENCE
Full-Stack Developer — Maple Cloud Systems (2022-2025)
- Built async FastAPI microservices backed by PostgreSQL 16 serving 40,000 daily jobs.
- Cut CI test runtime by 55% using recorded HTTP fixtures.

SKILLS
Python, FastAPI, PostgreSQL, TypeScript, React, Docker
"""


async def test_paste_scrub_confirm_extract_and_claim_review_flow(
    test_env: tuple[async_sessionmaker[AsyncSession], User, User, Settings],
) -> None:
    factory, user_a, user_b, settings = test_env
    settings.llm_fast_thinking = "low"
    settings.llm_deep_thinking = "high"

    extracted_llm_json = json.dumps(
        {
            "claims": [
                {
                    "category": "metric",
                    "employer_or_context": "Maple Cloud Systems",
                    "date_range": "2022-2025",
                    "claim_text": (
                        "Built async FastAPI microservices backed by PostgreSQL 16 "
                        "serving 40,000 daily jobs."
                    ),
                },
                {
                    "category": "metric",
                    "employer_or_context": "Maple Cloud Systems",
                    "date_range": "2022-2025",
                    "claim_text": "Cut CI test runtime by 55% using recorded HTTP fixtures.",
                },
                {
                    "category": "skill",
                    "employer_or_context": "General Skills",
                    "date_range": None,
                    "claim_text": "Python, FastAPI, PostgreSQL, TypeScript, React, Docker",
                },
            ]
        }
    )

    async with (
        _make_client_for_user(factory, user_a, settings) as client_a,
        _make_client_for_user(factory, user_b, settings) as client_b,
    ):
        # 1. Scrub preview makes ZERO LLM calls and keeps contact header local
        with respx.mock(assert_all_called=False) as router:
            llm_route = router.post(
                "https://opencode.example/inference/go/openai/v1/chat/completions"
            ).mock(return_value=httpx.Response(500))

            preview_resp = await client_a.post(
                "/api/intake/scrub-preview",
                json={
                    "raw_text": SYNTHETIC_RESUME_RAW,
                    "full_name": "Taylor Chen",
                    "filename": "taylor-resume.txt",
                },
            )
            assert preview_resp.status_code == 201
            assert llm_route.call_count == 0

        preview = preview_resp.json()
        source_doc_id = preview["source_doc_id"]
        redacted_sha = preview["redacted_sha256"]
        assert preview["confirmed_at"] is None
        assert preview["contact_header"]["full_name"] == "Taylor Chen"
        assert preview["contact_header"]["emails"] == ["taylor.chen@example.test"]
        assert preview["contact_header"]["postal_codes"] == ["K1P 5G4"]
        assert "Taylor Chen" not in preview["redacted_text"]
        assert "taylor.chen@example.test" not in preview["redacted_text"]
        assert "613" not in preview["redacted_text"]
        assert "K1P 5G4" not in preview["redacted_text"]

        # 2. Extract refuses without explicit confirmation (400) and with wrong digest (409)
        unconfirmed_resp = await client_a.post(
            "/api/intake/extract-claims",
            json={
                "source_doc_id": source_doc_id,
                "redacted_sha256": redacted_sha,
                "confirm_redaction_reviewed": False,
            },
        )
        assert unconfirmed_resp.status_code == 400

        stale_hash_resp = await client_a.post(
            "/api/intake/extract-claims",
            json={
                "source_doc_id": source_doc_id,
                "redacted_sha256": "0" * 64,
                "confirm_redaction_reviewed": True,
            },
        )
        assert stale_hash_resp.status_code == 409

        # 3. User edits redacted text -> new hash issued and prior confirmation cleared
        edited_text = preview["redacted_text"] + "\nAdditional note: Available in Ontario."
        patch_resp = await client_a.patch(
            f"/api/intake/documents/{source_doc_id}/redaction",
            json={"redacted_text": edited_text},
        )
        assert patch_resp.status_code == 200
        new_sha = patch_resp.json()["redacted_sha256"]
        assert new_sha != redacted_sha
        assert patch_resp.json()["confirmed_at"] is None

        # Explicit confirm endpoint binds to updated digest
        confirm_resp = await client_a.post(
            f"/api/intake/documents/{source_doc_id}/confirm",
            json={"redacted_sha256": new_sha, "confirm_redaction_reviewed": True},
        )
        assert confirm_resp.status_code == 200
        assert confirm_resp.json()["confirmed_at"] is not None

        # 4. Extract claims sends ONLY redacted text (zero raw PII) and saves unverified drafts
        with respx.mock(assert_all_called=True) as router:
            llm_route = router.post(
                "https://opencode.example/inference/go/openai/v1/chat/completions"
            ).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "id": "chatcmpl-1",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": extracted_llm_json},
                            }
                        ],
                        "usage": {"prompt_tokens": 220, "completion_tokens": 110},
                    },
                )
            )
            extract_resp = await client_a.post(
                "/api/intake/extract-claims",
                json={
                    "source_doc_id": source_doc_id,
                    "redacted_sha256": new_sha,
                    "confirm_redaction_reviewed": True,
                },
            )

        assert extract_resp.status_code == 201
        outbound_body = llm_route.calls[0].request.content.decode("utf-8")
        assert json.loads(outbound_body)["reasoning_effort"] == "high"
        assert json.loads(outbound_body)["model"] == settings.llm_deep_model
        for secret_pii in (
            "Taylor Chen",
            "taylor.chen@example.test",
            "613",
            "555-0188",
            "K1P 5G4",
            "linkedin.com/in/taylor-chen-dev",
            "github.com/tchen-code",
        ):
            assert secret_pii not in outbound_body, f"Outbound LLM payload leaked PII: {secret_pii}"
        assert "Maple Cloud Systems" in outbound_body

        extracted = extract_resp.json()
        assert extracted["prompt_version"] == "v4"
        assert len(extracted["prompt_hash"]) == 64
        assert len(extracted["claims"]) == 3
        assert all(c["verified_by_user"] is False for c in extracted["claims"])
        assert all(c["source_doc_id"] == source_doc_id for c in extracted["claims"])

        claim_ids = [c["id"] for c in extracted["claims"]]

        # 5. Claim CRUD: filter, edit, verify, bulk-verify, manual add, delete
        unverified_list = await client_a.get("/api/claims", params={"verified": "false"})
        assert unverified_list.status_code == 200
        assert len(unverified_list.json()) == 3

        edit_resp = await client_a.patch(
            f"/api/claims/{claim_ids[0]}",
            json={
                "claim_text": (
                    "Built async FastAPI services backed by PostgreSQL 16 serving 40,000 jobs/day."
                ),
                "verified_by_user": True,
            },
        )
        assert edit_resp.status_code == 200
        assert edit_resp.json()["verified_by_user"] is True

        bulk_resp = await client_a.post(
            "/api/claims/verify-bulk",
            json={"claim_ids": claim_ids[1:], "verified": True},
        )
        assert bulk_resp.status_code == 200
        assert bulk_resp.json()["updated_count"] == 2

        manual_resp = await client_a.post(
            "/api/claims",
            json={
                "category": "project",
                "employer_or_context": "Shortlist",
                "date_range": "2026",
                "claim_text": "Designed self-hosted FastAPI + PostgreSQL job-search copilot.",
                "verified_by_user": True,
            },
        )
        assert manual_resp.status_code == 201
        manual_id = manual_resp.json()["id"]

        del_resp = await client_a.delete(f"/api/claims/{manual_id}")
        assert del_resp.status_code == 204
        assert (await client_a.get(f"/api/claims/{manual_id}")).status_code == 404

        # 6. Profile & preferences CRUD with version bump
        prof_get = await client_a.get("/api/profile")
        assert prof_get.status_code == 200
        assert prof_get.json()["version"] == 1

        prof_put = await client_a.put(
            "/api/profile",
            json={
                "preferences": {
                    "target_roles": ["Backend Software Engineer", "Full-Stack Developer"],
                    "target_locations": ["Toronto, ON", "Remote Canada"],
                    "canada_remote_ok": True,
                    "work_modes": ["remote", "hybrid"],
                    "min_salary_cad": 115000,
                    "dealbreakers": ["Unpaid overtime"],
                    "blocked_companies": ["SpamCorp"],
                },
                "expanded_roles": {"adjacent": ["AI Application Developer"]},
                "skill_aliases": {"Postgres": ["PostgreSQL", "PG"]},
            },
        )
        assert prof_put.status_code == 200
        assert prof_put.json()["version"] == 2
        assert prof_put.json()["preferences"]["min_salary_cad"] == 115000

        # 7. Ops usage endpoint reflects recorded llm_runs
        ops_resp = await client_a.get("/api/ops/llm-usage")
        assert ops_resp.status_code == 200
        ops = ops_resp.json()
        assert ops["daily_requests"] == 1
        assert ops["daily_tokens"] == 330
        assert len(ops["recent_runs"]) == 1

        # 8. Strict multi-user isolation: User B cannot view/modify User A's docs, claims, or usage
        assert (await client_b.get(f"/api/intake/documents/{source_doc_id}")).status_code == 404
        assert (
            await client_b.post(
                "/api/intake/extract-claims",
                json={
                    "source_doc_id": source_doc_id,
                    "redacted_sha256": new_sha,
                    "confirm_redaction_reviewed": True,
                },
            )
        ).status_code == 404
        assert (await client_b.get("/api/claims")).json() == []
        assert (await client_b.get(f"/api/claims/{claim_ids[0]}")).status_code == 404
        assert (
            await client_b.patch(f"/api/claims/{claim_ids[0]}", json={"claim_text": "hijack"})
        ).status_code == 404
        assert (await client_b.delete(f"/api/claims/{claim_ids[0]}")).status_code == 404
        assert (await client_b.get("/api/ops/llm-usage")).json()["daily_requests"] == 0


async def test_extract_claims_budget_exceeded_returns_429(
    test_env: tuple[async_sessionmaker[AsyncSession], User, User, Settings],
) -> None:
    factory, user_a, _user_b, _settings = test_env
    tight_settings = Settings(
        _env_file=None,
        auth_mode="trusted_network",
        llm_base_url="https://opencode.example/inference/go/openai/v1",
        llm_api_key="sk-synthetic-test-key",
        llm_fast_model="gpt-4o-mini",
        max_daily_tokens=1,
    )

    async with _make_client_for_user(factory, user_a, tight_settings) as client:
        preview = (
            await client.post(
                "/api/intake/scrub-preview",
                json={"raw_text": SYNTHETIC_RESUME_RAW, "full_name": "Taylor Chen"},
            )
        ).json()

        with respx.mock(assert_all_called=False) as router:
            route = router.post(
                "https://opencode.example/inference/go/openai/v1/chat/completions"
            ).mock(return_value=httpx.Response(200, json={}))
            resp = await client.post(
                "/api/intake/extract-claims",
                json={
                    "source_doc_id": preview["source_doc_id"],
                    "redacted_sha256": preview["redacted_sha256"],
                    "confirm_redaction_reviewed": True,
                },
            )
            assert resp.status_code == 429
            assert route.call_count == 0


async def test_polled_extraction_slow_success_duplicate_and_stale_preview(test_env):
    factory, user, _, settings = test_env
    settings.llm_base_url = GO_URL
    settings.llm_deep_model = "deepseek-v4.1-flash"
    settings.llm_deep_thinking = "low"
    settings.llm_timeout_seconds = 0.01
    settings.claim_extraction_timeout_seconds = 5
    started = asyncio.Event()
    release = asyncio.Event()

    async def delayed(request):
        assert request.extensions["timeout"]["read"] == 5
        assert request.headers["x-opencode-session"]
        assert request.headers["user-agent"].startswith("Shortlist/")
        assert json.loads(request.content)["reasoning_effort"] == "low"
        await asyncio.sleep(0.03)
        assert b"taylor.chen@" not in request.content
        started.set()
        await release.wait()
        result = {
            "claims": [
                {
                    "category": "skill",
                    "employer_or_context": "General Skills",
                    "date_range": None,
                    "claim_text": "Python",
                }
            ]
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(result)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            },
        )

    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        route = router.post(settings.llm_base_url + "/chat/completions").mock(side_effect=delayed)
        path = "/api/intake/extractions"
        preview = (
            await client.post(
                "/api/intake/scrub-preview",
                json={"raw_text": SYNTHETIC_RESUME_RAW, "full_name": "Taylor Chen"},
            )
        ).json()
        doc = "/api/intake/documents/" + preview["source_doc_id"]
        confirm = {
            "redacted_sha256": preview["redacted_sha256"],
            "confirm_redaction_reviewed": True,
        }
        body = confirm | {"source_doc_id": preview["source_doc_id"]}
        assert (await client.post(path, json=body)).status_code == 409
        await client.post(doc + "/confirm", json=confirm)

        async def begin():
            response = await client.post(path, json=body)
            assert response.status_code == 202
            await asyncio.wait_for(started.wait(), 2)
            return path + "/" + response.json()["id"]

        async def finish():
            release.set()
            await asyncio.wait_for(client._transport.app.state.extractions.runs[user.id].task, 2)

        status = await begin()
        assert (await client.get(status)).json() == {"pending": True}
        assert (await client.get("/api/me")).json()["active_extraction_id"] == status.split("/")[-1]
        assert await begin() == status
        await finish()
        assert route.call_count == 1
        assert "active_extraction_id" not in (await client.get("/api/me")).json()
        assert (await client.get(status)).json() == {"pending": False}
        claims = (await client.get("/api/claims")).json()
        assert len(claims) == 1 and not claims[0]["verified_by_user"]
        started.clear()
        release.clear()
        status = await begin()
        await client.patch(doc + "/redaction", json={"redacted_text": "Different text"})
        await finish()
        assert (await client.get(status)).status_code == 409
        assert (await client.get("/api/claims")).json() == claims


async def test_extraction_timeout_is_actionable_and_does_not_repeat(test_env):
    factory, user, _, settings = test_env
    settings.llm_max_retries = 2
    settings.claim_extraction_timeout_seconds = 0.05

    async def slow(request):
        await asyncio.sleep(5)

    async with (
        _make_client_for_user(factory, user, settings) as client,
        respx.mock(assert_all_called=False) as router,
    ):
        router.post(settings.llm_base_url + "/chat/completions").mock(side_effect=slow)
        preview = (
            await client.post(
                "/api/intake/scrub-preview",
                json={"raw_text": SYNTHETIC_RESUME_RAW, "full_name": "Taylor Chen"},
            )
        ).json()
        doc = "/api/intake/documents/" + preview["source_doc_id"]
        body = {
            "source_doc_id": preview["source_doc_id"],
            "redacted_sha256": preview["redacted_sha256"],
            "confirm_redaction_reviewed": True,
        }
        result = await asyncio.wait_for(client.post("/api/intake/extract-claims", json=body), 2)
        assert result.status_code == 504 and "Deep model timed out" in result.text
        assert (await client.get(doc)).json()["redacted_text"] == preview["redacted_text"]
        assert not (await client.get("/api/claims")).json()
        usage = (await client.get("/api/ops/llm-usage")).json()
        assert usage["daily_requests"] == 1 and usage["recent_runs"][0]["status"] == "timeout"


async def test_extraction_retries_only_one_connection_timeout(test_env):
    factory, user, _, settings = test_env
    settings.llm_max_retries = 3
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        route = router.post(settings.llm_base_url + "/chat/completions").mock(
            side_effect=httpx.ConnectTimeout("connection timed out")
        )
        preview = (
            await client.post("/api/intake/scrub-preview", json={"raw_text": SYNTHETIC_RESUME_RAW})
        ).json()
        result = await client.post(
            "/api/intake/extract-claims",
            json={
                "source_doc_id": preview["source_doc_id"],
                "redacted_sha256": preview["redacted_sha256"],
                "confirm_redaction_reviewed": True,
            },
        )
        assert result.status_code == 504 and route.call_count == 2
        assert "timed out connecting" in result.text
        assert not (await client.get("/api/claims")).json()


@pytest.mark.parametrize("code", [408, 504, 522, 524])
async def test_go_upstream_timeout_is_distinct_and_does_not_retry(test_env, code):
    factory, user, _, settings = test_env
    settings.llm_base_url = GO_URL
    settings.llm_max_retries = 2
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        route = router.post(GO_URL + "/chat/completions").respond(
            code, text="private upstream error"
        )
        preview = (
            await client.post(
                "/api/intake/scrub-preview",
                json={"raw_text": SYNTHETIC_RESUME_RAW, "full_name": "Taylor Chen"},
            )
        ).json()
        result = await client.post(
            "/api/intake/extract-claims",
            json={
                "source_doc_id": preview["source_doc_id"],
                "redacted_sha256": preview["redacted_sha256"],
                "confirm_redaction_reviewed": True,
            },
        )
        assert result.status_code == 504 and route.call_count == 1
        assert f"OpenCode Go returned HTTP {code}" in result.text
        assert "private upstream error" not in result.text
        run = (await client.get("/api/ops/llm-usage")).json()["recent_runs"][0]
        assert run["opencode_go"] and run["error_code"] == f"http_{code}"


@pytest.mark.parametrize(
    "reason,content,tokens",
    [
        (None, '{"claims":[', 12000),
        (None, None, 12000),
        ("length", "", 8000),
        (
            "stop",
            '{"claims":[{"category":"skill","claim_text":"Python",'
            '"employer_or_context":"General Skills","date_range":null}]}',
            20000,
        ),
    ],
)
async def test_go_claim_output_limit_and_saved_thinking(test_env, reason, content, tokens):
    factory, user, _, settings = test_env
    settings.llm_base_url = GO_URL
    settings.llm_deep_model = "deepseek-v4.1-flash"
    settings.llm_deep_thinking = "low"
    if reason is None:
        settings.llm_extract_claims_tokens = 12000
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        route = router.post(GO_URL + "/chat/completions").respond(
            200,
            json={
                "choices": [{"message": {"content": content}, "finish_reason": reason}],
                "usage": {"prompt_tokens": 3293, "completion_tokens": tokens},
            },
        )
        preview = (
            await client.post(
                "/api/intake/scrub-preview",
                json={"raw_text": SYNTHETIC_RESUME_RAW, "full_name": "Taylor Chen"},
            )
        ).json()
        result = await client.post(
            "/api/intake/extract-claims",
            json={
                "source_doc_id": preview["source_doc_id"],
                "redacted_sha256": preview["redacted_sha256"],
                "confirm_redaction_reviewed": True,
            },
        )
        assert route.call_count == 1
        payload = json.loads(route.calls[0].request.content)
        assert "thinking" not in payload
        assert payload["reasoning_effort"] == "low"
        if reason is None:
            assert payload["max_tokens"] == 12000
        else:
            assert "max_tokens" not in payload and "max_completion_tokens" not in payload
        assert settings.llm_deep_thinking == "low"
        (run,) = (await client.get("/api/ops/llm-usage")).json()["recent_runs"]
        assert run["output_tokens"] == tokens
        if reason == "stop":
            assert result.status_code == 201
        else:
            assert result.status_code == 502 and "output limit" in result.text
            assert run["error_code"] == "output_limit"
            assert not (await client.get("/api/claims")).json()


@pytest.mark.parametrize("finish", ["stop", "length", None])
async def test_streamed_go_diagnostics_and_private_prompt(test_env, finish):
    factory, user, _, settings = test_env
    settings.llm_base_url = GO_URL
    settings.llm_deep_model = "deepseek-v4.1-flash"
    settings.llm_extract_claims_tokens = 12000
    claim = {
        "claim_text": "Built async FastAPI microservices backed by PostgreSQL 16 "
        "serving 40,000 daily jobs.",
        "category": "metric",
        "employer_or_context": "Maple Cloud Systems",
        "date_range": "2022-2025",
    }
    chunks = [
        {"choices": [{"delta": {"reasoning_content": "sensitive analysis"}}]},
        {"choices": [{"delta": {"content": '{"claims":'}}]},
        {"choices": [{"delta": {"content": json.dumps([claim]) + "}"}}]},
    ]
    if finish:
        chunks += [
            {"choices": [{"delta": {}, "finish_reason": finish}]},
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 80,
                    "completion_tokens_details": {"reasoning_tokens": 30},
                },
            },
        ]
    stream = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    async with _make_client_for_user(factory, user, settings) as client, respx.mock() as router:
        route = router.post(GO_URL + "/chat/completions").respond(
            200, text=stream, headers={"content-type": "text/event-stream"}
        )
        preview = (
            await client.post(
                "/api/intake/scrub-preview",
                json={"raw_text": SYNTHETIC_RESUME_RAW, "full_name": "Taylor Chen"},
            )
        ).json()
        result = await client.post(
            "/api/intake/extract-claims",
            json={
                "source_doc_id": preview["source_doc_id"],
                "redacted_sha256": preview["redacted_sha256"],
                "confirm_redaction_reviewed": True,
            },
        )
        assert route.call_count == 1
        request = json.loads(route.calls[0].request.content)
        assert request["max_tokens"] == 12000 and request["stream_options"]["include_usage"]
        ops = await client.get("/api/ops/llm-usage")
        (run,) = ops.json()["recent_runs"]
        assert run["prompt_version"] == "v4" and "{redacted_text}" in run["prompt_template"]
        assert "sensitive analysis" not in ops.text and "Maple Cloud" not in ops.text
        d = run["diagnostics"]
        assert d["thinking"] == "default" and d["output_limit"] == 12000
        if finish:
            assert d["first_text_ms"] >= 0 and d["finish_reason"] == finish
            assert d["reasoning_tokens"] == 30 and d["visible_tokens"] == 50
        if finish == "stop":
            assert result.status_code == 201 and d["claims_extracted"] == 1
        else:
            assert result.status_code == 502 and d["claims_extracted"] is None
            assert run["error_code"] == ("output_limit" if finish else "incomplete_stream")
            assert not (await client.get("/api/claims")).json()


@pytest.mark.parametrize("mode,blocked", [("high", False), ("max", True)])
async def test_go_flash_extra_reasoning_space_and_budget(test_env, mode, blocked):
    factory, user, _, settings = test_env
    settings.llm_base_url = GO_URL
    settings.llm_deep_model = "deepseek-v4.1-flash"
    settings.llm_deep_thinking = mode
    settings.max_daily_tokens = 30000 if blocked else 100000
    async with (
        _make_client_for_user(factory, user, settings) as client,
        respx.mock(assert_all_called=False) as router,
    ):
        route = router.post(GO_URL + "/chat/completions").respond(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "claims": [
                                        {
                                            "category": "skill",
                                            "employer_or_context": "General Skills",
                                            "claim_text": "Python",
                                        }
                                    ]
                                }
                            )
                        },
                    }
                ],
                "usage": {
                    "prompt_tokens": 3721,
                    "completion_tokens": 19500,
                    "completion_tokens_details": {"reasoning_tokens": 15170},
                },
            },
        )
        preview = (
            await client.post(
                "/api/intake/scrub-preview",
                json={"raw_text": SYNTHETIC_RESUME_RAW, "full_name": "Taylor Chen"},
            )
        ).json()
        result = await client.post(
            "/api/intake/extract-claims",
            json={
                "source_doc_id": preview["source_doc_id"],
                "redacted_sha256": preview["redacted_sha256"],
                "confirm_redaction_reviewed": True,
            },
        )
        if blocked:
            assert result.status_code == 429 and not route.called
            return
        assert result.status_code == 201 and route.call_count == 1
        request = route.calls[0].request
        payload = json.loads(request.content)
        assert "max_tokens" not in payload and "max_completion_tokens" not in payload
        assert payload["reasoning_effort"] == mode
        assert request.extensions["timeout"]["read"] == 420
        assert settings.llm_extract_claims_tokens == 16384
        usage = (await client.get("/api/ops/llm-usage")).json()
        (run,) = usage["recent_runs"]
        assert run["diagnostics"]["output_limit"] == 32768
        assert run["diagnostics"]["reservation_only"] is True
        assert run["diagnostics"]["visible_tokens"] == 4330
        assert usage["daily_tokens"] == 23221


def test_go_high_respects_custom_limits_and_route():
    from app.llm.catalog import high_claim_limits

    cfg = Settings(
        _env_file=None,
        llm_base_url=GO_URL,
        llm_deep_model="deepseek-v4.1-flash",
        llm_deep_thinking="high",
        llm_extract_claims_tokens=12000,
        claim_extraction_timeout_seconds=180,
    )
    assert high_claim_limits(cfg) == (12000, 180)
    cfg.llm_go_high_claims_tokens = 25000
    cfg.go_high_claims_timeout_seconds = 330
    assert high_claim_limits(cfg) == (25000, 330)
    cfg.llm_deep_thinking = "low"
    assert high_claim_limits(cfg) is None
    cfg.llm_deep_thinking = "high"
    cfg.llm_base_url = "https://other.example/v1"
    assert high_claim_limits(cfg) is None
