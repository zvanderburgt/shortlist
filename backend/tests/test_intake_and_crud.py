"""End-to-end offline FastAPI + async SQLite + respx tests for Session 2 intake and CRUD flows."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_db_session_factory, get_llm_client
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import Base, User
from app.db.session import get_db
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient
from app.main import create_app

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


@pytest.fixture
async def test_env() -> AsyncIterator[
    tuple[async_sessionmaker[AsyncSession], User, User, Settings]
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    user_a = User(id=uuid.uuid4(), email="alice@local", password_hash=None)
    user_b = User(id=uuid.uuid4(), email="bob@local", password_hash=None)
    async with factory() as session:
        session.add_all([user_a, user_b])
        await session.commit()

    settings = Settings(
        _env_file=None,
        auth_mode="trusted_network",
        llm_base_url="https://opencode.example/inference/go/openai/v1",
        llm_api_key="sk-synthetic-test-key",
        llm_fast_model="gpt-4o-mini",
        llm_max_retries=0,
        max_daily_requests=50,
        max_daily_tokens=100_000,
    )
    try:
        yield factory, user_a, user_b, settings
    finally:
        await engine.dispose()


def _make_client_for_user(
    factory: async_sessionmaker[AsyncSession],
    user: User,
    settings: Settings,
) -> httpx.AsyncClient:
    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    async def no_sleep(_seconds: float) -> None:
        return None

    ledger = LlmBudgetLedger(factory, settings)
    llm_client = OpenAICompatClient(settings, ledger, sleep_fn=no_sleep)

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_db_session_factory] = lambda: factory
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_llm_client] = lambda: llm_client

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    )


async def test_paste_scrub_confirm_extract_and_claim_review_flow(
    test_env: tuple[async_sessionmaker[AsyncSession], User, User, Settings],
) -> None:
    factory, user_a, user_b, settings = test_env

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
        assert extracted["prompt_version"] == "v1"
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
        max_daily_requests=0,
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
