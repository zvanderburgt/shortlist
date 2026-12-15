"""Authenticated status and explicit, budgeted test-before-save."""

import json
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_db_session_factory
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.llm.connection import FIELDS, Connection, candidate, cipher, public, resolve
from app.llm.errors import BudgetExceededError, LLMError
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient

router = APIRouter(prefix="/api/connection", tags=["connection"])


class Probe(BaseModel):
    ok: Literal[True]


@router.get("")
async def status(
    response: Response,
    user: User = Depends(get_current_user),
    base: Settings = Depends(get_settings),
):
    response.headers["Cache-Control"] = "no-store"
    return public(*resolve(user, base))


@router.post("")
async def connect(
    request: Request,
    user: User = Depends(get_current_user),
    base: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_db),
    factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
):
    # FastAPI's default 422 payload can echo input, including an entire request.
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "Use JSON for provider settings.")
    try:
        body = Connection.model_validate_json(await request.body())
    except ValidationError as exc:
        fields = {str(err["loc"][0]) for err in exc.errors(include_input=False) if err["loc"]}
        if "consent" in fields:
            raise HTTPException(422, "Confirm the model test before connecting.") from None
        raise HTTPException(422, "Check model IDs, prices and spending limits.") from None
    current, _ = resolve(user, base)
    cfg = candidate(current, body)
    data = cfg.model_dump(
        mode="json",
        include={*FIELDS, "llm_api_key", "llm_custom_headers_json", "llm_model_pricing_json"},
    )
    data["owner"] = str(user.id)
    try:
        encrypted = cipher(base, create=True).encrypt(json.dumps(data).encode()).decode()
    except (OSError, ValueError):
        raise HTTPException(
            503, "Check APP_MASTER_KEY and the writable server key volume."
        ) from None
    await db.commit()
    test = cfg.model_copy(
        update={"llm_max_retries": 0, "llm_timeout_seconds": min(cfg.llm_timeout_seconds, 20)}
    )
    client = OpenAICompatClient(test, LlmBudgetLedger(factory, test))
    for slot, model in [("fast", cfg.llm_fast_model), ("deep", cfg.llm_deep_model)]:
        if slot == "deep" and cfg.llm_deep_model == cfg.llm_fast_model:
            break
        try:
            await client.complete_structured(
                user_id=user.id,
                task_type="connection_test",
                model=model,
                messages=[{"role": "user", "content": 'Return only this JSON: {"ok":true}'}],
                response_schema=Probe,
            )
        except BudgetExceededError as exc:
            raise HTTPException(429, str(exc)) from None
        except LLMError as exc:
            hint = {
                "http_401": "Check your API key.",
                "http_403": "Check key and model permissions.",
                "http_404": "Check base URL and model ID.",
                "http_429": "Provider limit reached. Retry later.",
                "timeout": "Provider timed out. Check connectivity.",
                "transport_error": "Check the server address and TLS connection.",
            }.get(exc.error_code, "Check the model ID and JSON schema support.")
            raise HTTPException(502, f"{slot.title()} model test failed. {hint}") from None
        except (ValueError, httpx.HTTPError):
            raise HTTPException(502, "Check provider URL and header settings.") from None
    await db.execute(
        update(User)
        .where(User.id == user.id)
        .values(provider_ciphertext=encrypted, rejected_provider=None)
    )
    await db.commit()
    return public(cfg, None)
