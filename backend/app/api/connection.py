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
from app.llm import codex, plan
from app.llm.catalog import discover
from app.llm.connection import (
    FIELDS,
    Connection,
    Credentials,
    candidate,
    credentials,
    independent_deep,
    public,
    resolve,
)
from app.llm.errors import BudgetExceededError, LLMError
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient
from app.llm.siwc import Grant
from app.llm.vault import cipher

router = APIRouter(prefix="/api/connection", tags=["connection"])


class Probe(BaseModel):
    ok: Literal[True]


async def parse(request: Request, schema):
    # FastAPI's default 422 payload can echo input, including an entire request.
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "Use JSON for provider settings.")
    try:
        return schema.model_validate_json(await request.body())
    except ValidationError as exc:
        fields = {str(err["loc"][0]) for err in exc.errors(include_input=False) if err["loc"]}
        if "consent" in fields:
            raise HTTPException(422, "Confirm the model test before connecting.") from None
        raise HTTPException(
            422, "Check provider, model IDs, thinking options, prices and limits."
        ) from None


async def lookup(cfg: Settings, user_id) -> list[dict]:
    try:
        if cfg.codex_device:
            if not codex.marker(cfg, user_id, cfg.plan_slot).exists():
                raise HTTPException(428, codex.RECONNECT)
            return await codex.models(user_id, cfg.plan_slot)
        if cfg.plan_slot:
            return await plan.models(Grant(cfg, user_id, cfg.plan_slot))
        return await discover(cfg)
    except httpx.HTTPStatusError as exc:
        hint = {
            401: "Check your provider key.",
            403: "Check model list permissions (Models Read).",
            429: "Provider rate limit reached. Try again later.",
        }.get(exc.response.status_code, "Check the API base URL or enter model IDs manually.")
        raise HTTPException(502, "Could not list models. " + hint) from None
    except (ValueError, httpx.HTTPError, httpx.InvalidURL, TimeoutError, RecursionError):
        if cfg.plan_slot:
            raise HTTPException(502, "Cannot load ChatGPT models. Try refreshing.") from None
        raise HTTPException(
            502, "No usable list. Check the endpoint or enter models manually."
        ) from None


@router.post("/models")
async def models(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    base: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    body = await parse(request, Credentials)
    current = resolve(user, base)[0]
    slot = request.query_params.get("slot", "fast")
    if slot not in ("fast", "deep"):
        raise HTTPException(422, "Unknown model slot.")
    deep = slot == "deep"
    cfg = credentials(
        independent_deep(current) if deep else current, body, "deep" if deep else "fast"
    )
    await db.commit()
    return {"models": await lookup(cfg, user.id)}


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
    body = await parse(request, Connection)
    current, _ = resolve(user, base)
    cfg = candidate(current, body)
    await db.commit()
    selections = [
        ("fast", cfg.llm_fast_model, cfg.llm_fast_thinking),
        ("deep", cfg.llm_deep_model, cfg.llm_deep_thinking),
    ]
    catalogs = {}
    for slot, mid, mode in selections:
        route = cfg.for_slot(slot)
        if route.plan_slot or mode != "default":
            key = slot if cfg.deep_override else "shared"
            if key not in catalogs:
                catalogs[key] = {m["id"]: m["modes"] for m in await lookup(route, user.id)}
            available = catalogs[key]
            if mid not in available or (mode != "default" and mode not in available[mid]):
                raise HTTPException(422, f"Refresh the {slot} model and thinking selection.")
    data = cfg.model_dump(
        mode="json",
        include={
            *FIELDS,
            "codex_device",
            "plan_slot",
            "deep_override",
            "llm_api_key",
            "llm_custom_headers_json",
            "llm_model_pricing_json",
        },
    )
    data["owner"] = str(user.id)
    try:
        encrypted = cipher(base, create=True).encrypt(json.dumps(data).encode()).decode()
    except (OSError, ValueError):
        raise HTTPException(
            503, "Check APP_MASTER_KEY and the writable server key volume."
        ) from None
    test = cfg.model_copy(update={"llm_max_retries": 0})
    client = OpenAICompatClient(test, LlmBudgetLedger(factory, test))
    for slot, model, mode in selections:
        if not cfg.deep_override and slot == "deep" and (model, mode) == selections[0][1:]:
            break
        try:
            await client.complete_structured(
                user_id=user.id,
                task_type="connection_test",
                model=model,
                slot=slot,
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
                "timeout": "Provider timed out. Check connectivity or lower thinking effort.",
                "empty_content": "Try less thinking effort or a different model.",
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
