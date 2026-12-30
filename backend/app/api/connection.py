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
from app.llm.catalog import discover, provider, read_json
from app.llm.connection import (
    FIELDS,
    Connection,
    Credentials,
    candidate,
    credentials,
    independent_deep,
    library,
    provider_list,
    public,
    resolve,
    tested_ids,
)
from app.llm.errors import BudgetExceededError, LLMError
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient
from app.llm.siwc import Grant
from app.llm.vault import cipher
from app.resume import master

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
        if provider(cfg.llm_base_url) == "opencode-go":
            raise HTTPException(
                502, "Cannot list compatible Go models. Check workspace access and refresh."
            ) from None
        if cfg.plan_slot:
            raise HTTPException(502, "Cannot load ChatGPT models. Try refreshing.") from None
        raise HTTPException(
            502, "No usable list. Check the endpoint or enter models manually."
        ) from None


async def go_usage(cfg: Settings) -> dict:
    """Check the selected key against Go, never against the PAYG service."""
    try:
        data = await read_json(
            "https://opencode.ai/inference/go/v1/usage",
            {"Authorization": "Bearer " + cfg.llm_api_key},
            64000,
        )
        meters = {}
        for name in ("rolling", "weekly", "monthly"):
            meter = data["usage"][name]
            percent = meter["percent"]
            if type(percent) is not int or not 0 <= percent <= 100:
                raise ValueError
            if meter["status"] == "rate-limited":
                raise HTTPException(429, f"OpenCode Go {name} limit reached. Wait for reset.")
            if meter["status"] != "ok":
                raise ValueError
            meters[name] = percent
        return meters
    except httpx.HTTPStatusError as exc:
        hint = {
            401: "Invalid Go key.",
            403: "Check your subscription and the workspace that issued this key.",
            429: "Go limit reached. Wait for reset.",
        }.get(exc.response.status_code, "Check Go service availability.")
        raise HTTPException(502, "OpenCode Go could not verify access. " + hint) from None
    except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError, RecursionError):
        raise HTTPException(502, "Cannot verify OpenCode Go usage. Retry later.") from None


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
    # Older clients used the task to identify an account. New clients pass
    # an explicit saved connection or sign-in registration instead.
    if slot == "deep" and not body.saved_id:
        current = independent_deep(current)
    if body.api_key.get_secret_value() and not body.saved_id:
        current = current.model_copy(update={"llm_custom_headers_json": "{}"})
    cfg = credentials(current, body, slot)
    await db.commit()
    usage = {}
    if provider(cfg.llm_base_url) == "opencode-go":
        usage["go_usage"] = await go_usage(cfg)
    return {"models": await lookup(cfg, user.id), **usage}


@router.get("")
async def status(
    response: Response,
    user: User = Depends(get_current_user),
    base: Settings = Depends(get_settings),
):
    response.headers["Cache-Control"] = "no-store"
    cfg, problem = resolve(user, base)
    return public(cfg, problem) | provider_list(cfg, user.id)


@router.post("")
async def connect(
    request: Request,
    user: User = Depends(get_current_user),
    base: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_db),
    factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
):
    body = await parse(request, Connection)
    original = user.provider_ciphertext
    current, problem = resolve(user, base)
    cfg = candidate(current, body)
    old, new = library(current), library(cfg)
    trusted = set()
    if not problem:
        for key in tested_ids(old) & new.providers.keys() & old.providers.keys():
            previous = old.providers[key]
            proposed = new.providers[key]
            # Compare actual server-side credentials, never a client-supplied trust flag.
            if (
                previous.model_copy(
                    update={"llm_model_pricing_json": proposed.llm_model_pricing_json}
                )
                == proposed
            ):
                trusted.add(key)
    selections = []
    for slot, key in (("fast", new.fast_id), ("deep", new.deep_id)):
        if key not in trusted:
            selections.append(
                (slot, getattr(cfg, f"llm_{slot}_model"), getattr(cfg, f"llm_{slot}_thinking"))
            )
    if selections and not body.consent:
        raise HTTPException(422, "Confirm the model test for new or changed connections.")
    # This library is persisted only after all required probes succeed.
    if cfg.provider_library:
        cfg.provider_library.tested_ids = sorted(trusted | {new.fast_id, new.deep_id})
    await db.commit()
    catalogs = {}
    for slot, mid, mode in selections:
        route = cfg.for_slot(slot)
        go = provider(route.llm_base_url) == "opencode-go"
        if route.plan_slot or go or mode != "default":
            key = slot if cfg.deep_override else "shared"
            if key not in catalogs:
                if go:
                    await go_usage(route)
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
            "provider_library",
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
                "http_529": "Provider overloaded. Retry later.",
                "content_filter": "The provider declined the test request.",
                "timeout": "Provider timed out. Check connectivity or lower thinking effort.",
                "empty_content": "Try less thinking effort or a different model.",
                "transport_error": "Check the server address and TLS connection.",
            }.get(exc.error_code, "Check the model ID and JSON schema support.")
            if provider(cfg.for_slot(slot).llm_base_url) == "opencode-go":
                hint = {
                    "http_400": "Check Go model support for structured output and thinking.",
                    "http_402": "Check your Go subscription and remaining usage.",
                    "http_403": "Go may restrict non-coding traffic. Check region access.",
                    "http_429": "Check your Go usage limits.",
                }.get(exc.error_code, hint)
                hint = f"OpenCode Go ({exc.error_code}). {hint}"
            raise HTTPException(502, f"{slot.title()} model test failed. {hint}") from None
        except (ValueError, httpx.HTTPError):
            raise HTTPException(502, "Check provider URL and header settings.") from None
    saved = await db.scalar(
        update(User)
        .where(User.id == user.id, User.provider_ciphertext == original)
        .values(provider_ciphertext=encrypted, rejected_provider=None)
        .returning(User.id)
    )
    if not saved:
        raise HTTPException(409, "Connection changed during testing. Refresh setup and retry.")
    if master.deep_revision(current) != master.deep_revision(cfg):
        await master.invalidate(db, user.id)
    await db.commit()
    return public(cfg, None) | provider_list(cfg, user.id)
