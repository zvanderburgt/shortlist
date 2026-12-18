"""Resolve a user's encrypted provider override without changing process settings."""

import hashlib
import ipaddress
import json
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import InvalidToken
from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from app.auth.deps import get_current_user
from app.config import ProviderConfig, ProviderLibrary, Settings, Thinking, get_settings
from app.db.models import User
from app.llm import codex
from app.llm.catalog import high_claim_limits, provider
from app.llm.pricing import BUILTIN_MODEL_PRICING_USD_PER_1M, resolve_model_rates
from app.llm.siwc import RECONNECT, RESOURCE, Grant
from app.llm.vault import cipher

CAPS = ("max_daily_requests", "max_daily_tokens", "daily_usd_cap", "monthly_usd_cap")
FIELDS = (
    "llm_base_url",
    "llm_fast_model",
    "llm_deep_model",
    "llm_keyless_local",
    "llm_fast_thinking",
    "llm_deep_thinking",
    *CAPS,
)


class Rate(BaseModel):
    input_per_1m: Decimal = Field(ge=0, le=1000000)
    output_per_1m: Decimal = Field(ge=0, le=1000000)


ProviderId = Annotated[str, Field(pattern=r"^p[0-9]{1,8}$")]


class Credentials(BaseModel):
    registration: Literal["fast", "deep"] | None = None
    saved_id: ProviderId | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)
    codex_device: bool = False
    chatgpt: bool = False
    llm_base_url: str = Field(default="", max_length=1000)
    llm_keyless_local: bool = False
    api_key: SecretStr = Field(default=SecretStr(""), max_length=8192)


class Connection(Credentials):
    providers: dict[ProviderId, Credentials] | None = Field(
        default=None, min_length=1, max_length=32
    )
    fast_id: ProviderId | None = None
    deep_id: ProviderId | None = None
    deep_provider: Credentials | None = None
    llm_fast_model: str = Field(min_length=1, max_length=128)
    llm_deep_model: str = Field(min_length=1, max_length=128)
    llm_fast_thinking: Thinking = "default"
    llm_deep_thinking: Thinking = "default"
    fast_rate: Rate
    deep_rate: Rate
    max_daily_requests: int | None = Field(ge=0)
    max_daily_tokens: int | None = Field(ge=0)
    daily_usd_cap: Decimal | None = Field(ge=0)
    monthly_usd_cap: Decimal | None = Field(ge=0)
    consent: bool = Field(default=False, strict=True)


def key_valid(key: str) -> bool:
    return bool(
        key
        and key.isascii()
        and key.isprintable()
        and " " not in key
        and key.lower()
        not in {
            "replace-with-your-api-key",
            "your-api-key",
            "your-provider-key",
            "sk-your-api-key",
            "changeme",
            "placeholder",
            "your_api_key_here",
            "none",
            "null",
            "sk-...",
            "your-api-key-here",
        }
    )


def endpoint_issue(url: str, keyless: bool) -> str | None:
    invalid = "Enter an HTTPS API base URL without credentials, query or fragment."
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if (
            not host
            or parts.username is not None
            or parts.query
            or parts.fragment
            or any(c.isspace() for c in url)
            or "\\" in url
            or not httpx.URL(url).is_absolute_url
        ):
            return invalid
        if parts.scheme not in ("http", "https"):
            return invalid
        try:
            address = ipaddress.ip_address(host)
            local = address.is_loopback or (
                address.is_private and not address.is_link_local and not address.is_unspecified
            )
        except ValueError:
            local = "." not in host or host.endswith((".local", ".internal", ".lan"))
        if keyless and not local:
            return "Keyless mode requires a local address or service name."
        if parts.scheme == "http" and not local:
            return invalid
    except (ValueError, httpx.InvalidURL):
        return invalid
    return None


def issue(cfg: Settings) -> str | None:
    for route in (cfg, cfg.for_slot("deep")):
        if route.plan_slot:
            continue
        if problem := endpoint_issue(route.llm_base_url, route.llm_keyless_local):
            return problem
        if not route.llm_keyless_local and not key_valid(route.llm_api_key):
            return "Choose ChatGPT sign-in, a provider key or a keyless local service."
    if any(not m.strip() or len(m) > 128 for m in (cfg.llm_fast_model, cfg.llm_deep_model)):
        return "Choose both model IDs."
    if any(getattr(cfg, k) == 0 for k in CAPS):
        return "A zero limit pauses calls. Choose a positive limit or Unlimited to enable testing."
    return None


def fingerprint(cfg: Settings) -> str:
    # A corrected environment should automatically clear a previous rejection.
    fields = [
        cfg.llm_base_url,
        cfg.llm_fast_model,
        cfg.llm_deep_model,
        cfg.llm_api_key,
        cfg.llm_custom_headers_json,
    ]
    if cfg.deep_override or cfg.plan_slot:
        deep = cfg.deep_override and cfg.deep_override.model_dump(exclude_defaults=True)
        fields.extend([cfg.plan_slot, deep])
        if cfg.codex_device:
            fields.append("codex")
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


REJECTED = "Provider rejected the connection. Check your key, endpoint and model access."


def problem_for(user: User, cfg: Settings) -> str | None:
    for route in (cfg, cfg.for_slot("deep")):
        if route.codex_device:
            if not codex.marker(cfg, user.id, route.plan_slot).exists():
                return codex.RECONNECT
            if not codex.SOCKET.is_socket():
                return codex.UNAVAILABLE
        elif route.plan_slot:
            try:
                if not Grant(cfg, user.id, route.plan_slot).status()["connected"]:
                    return RECONNECT
            except HTTPException as exc:
                return exc.detail
    return REJECTED if user.rejected_provider == fingerprint(cfg) else issue(cfg)


def account_settings(user: User, base: Settings) -> Settings:
    """Load saved limits without requiring chat provider sockets in the worker."""
    if not user.provider_ciphertext:
        return base
    data = json.loads(cipher(base).decrypt(user.provider_ciphertext.encode()))
    if data.pop("owner") != str(user.id):
        raise ValueError
    return Settings.model_validate({**base.model_dump(), **data})


def resolve(user: User, base: Settings) -> tuple[Settings, str | None]:
    if not user.provider_ciphertext:
        if base.llm_keyless_local:
            base = base.model_copy(update={"llm_api_key": "", "llm_custom_headers_json": "{}"})
        return base, problem_for(user, base)
    try:
        cfg = account_settings(user, base)
        return cfg, problem_for(user, cfg)
    except (InvalidToken, ValueError, KeyError, OSError, ValidationError):
        return base.model_copy(update={"llm_api_key": "", "llm_custom_headers_json": "{}"}), (
            "Cannot read saved settings. Restore the server key or enter a new connection."
        )


def configured(
    user: User = Depends(get_current_user), base: Settings = Depends(get_settings)
) -> Settings:
    cfg, problem = resolve(user, base)
    if problem:
        raise HTTPException(428, problem)
    return cfg


def public(cfg: Settings, problem: str | None) -> dict:
    result = {k: getattr(cfg, k) for k in FIELDS}
    if endpoint_issue(cfg.llm_base_url, cfg.llm_keyless_local):
        result["llm_base_url"] = ""
    if limits := high_claim_limits(cfg):
        result["high_claim_limits"] = dict(tokens=limits[0], seconds=limits[1])
    result["codex_device"] = cfg.codex_device
    result["chatgpt"] = bool(cfg.plan_slot) and not cfg.codex_device
    result["has_key"] = key_valid(cfg.llm_api_key)
    result["deep_provider"] = None
    if cfg.deep_override:
        deep = cfg.for_slot("deep")
        result["deep_provider"] = dict(
            codex_device=deep.codex_device,
            chatgpt=bool(deep.plan_slot) and not deep.codex_device,
            llm_base_url=deep.llm_base_url,
            llm_keyless_local=deep.llm_keyless_local,
            has_key=key_valid(deep.llm_api_key),
        )
    for slot in ("fast", "deep"):
        cfg = cfg.for_slot(slot)
        mid = getattr(cfg, f"llm_{slot}_model")
        a, b = resolve_model_rates(mid, cfg)
        if cfg.plan_slot:
            source = "Codex · ChatGPT plan" if cfg.codex_device else "ChatGPT plan"
        elif provider(cfg.llm_base_url) == "opencode-go":
            source = "OpenCode Go"
        elif mid in cfg.llm_model_pricing:
            source = "Configured"
        elif provider(cfg.llm_base_url) == "openai" and mid in BUILTIN_MODEL_PRICING_USD_PER_1M:
            source = "OpenAI reference"
        elif cfg.llm_default_input_usd_per_1m or cfg.llm_default_output_usd_per_1m:
            a, b = cfg.llm_default_input_usd_per_1m, cfg.llm_default_output_usd_per_1m
            source = "Configured defaults"
        else:
            a, b = "", ""
            source = None
        result[slot + "_source"] = source
        result[slot + "_rate"] = {"input_per_1m": str(a), "output_per_1m": str(b)}
    return {
        **result,
        "ready": not problem,
        "problem": problem,
    }


def independent_deep(cfg: Settings) -> Settings:
    # Selecting a second provider never implicitly copies Fast's credentials.
    if cfg.deep_override:
        return cfg.for_slot("deep")
    return cfg.model_copy(
        update={
            "llm_api_key": "",
            "llm_custom_headers_json": "{}",
            "plan_slot": None,
            "codex_device": False,
        }
    )


def snapshot(route: Settings) -> ProviderConfig:
    return ProviderConfig.model_validate(route.model_dump(include=set(ProviderConfig.model_fields)))


def library(cfg: Settings) -> ProviderLibrary:
    if cfg.provider_library:
        return cfg.provider_library
    # Old encrypted settings only contained the active routes.
    entries = {"p1": snapshot(cfg)}
    if cfg.deep_override:
        entries["p2"] = cfg.deep_override
    return ProviderLibrary(
        providers=entries, fast_id="p1", deep_id="p2" if cfg.deep_override else "p1"
    )


def tested_ids(saved: ProviderLibrary):
    # Older saves tested both assigned routes but could include unused providers.
    return set(saved.tested_ids if saved.tested_ids is not None else [saved.fast_id, saved.deep_id])


def provider_list(cfg: Settings, user_id) -> dict:
    saved = library(cfg)
    entries = {
        key: route
        for key, route in saved.providers.items()
        if route.plan_slot or route.llm_keyless_local or key_valid(route.llm_api_key)
    }
    # OAuth can complete before the first model configuration is saved.
    for handle in ("fast", "deep"):
        for device in (False, True):
            if any(r.plan_slot == handle and r.codex_device == device for r in entries.values()):
                continue
            if device:
                connected = codex.marker(cfg, user_id, handle).exists()
            else:
                try:
                    connected = Grant(cfg, user_id, handle).status()["connected"]
                except HTTPException:
                    connected = False
            if connected:
                key = next(f"p{i}" for i in range(1, 40) if f"p{i}" not in entries)
                account = Credentials(chatgpt=not device, codex_device=device)
                entries[key] = snapshot(credentials(cfg, account, handle))
    providers = {}
    for key, r in entries.items():
        providers[key] = dict(
            registration=r.plan_slot,
            chatgpt=bool(r.plan_slot) and not r.codex_device,
            codex_device=r.codex_device,
            has_key=key_valid(r.llm_api_key),
            llm_keyless_local=r.llm_keyless_local,
            llm_base_url=""
            if endpoint_issue(r.llm_base_url, r.llm_keyless_local)
            else r.llm_base_url,
        )
    return dict(
        providers=providers,
        fast_id=saved.fast_id,
        deep_id=saved.deep_id,
        tested_ids=sorted(tested_ids(saved) & entries.keys()),
    )


def credentials(current: Settings, body: Credentials, slot="fast") -> Settings:
    if body.saved_id:
        entry = library(current).providers.get(body.saved_id)
        if (
            not entry
            or entry.plan_slot
            or entry.llm_base_url != body.llm_base_url
            or body.chatgpt
            or body.codex_device
            or body.llm_keyless_local
        ):
            raise HTTPException(422, "Saved connection changed. Refresh setup.")
        current = current.model_copy(update=entry.model_dump())
    if body.registration and not (body.chatgpt or body.codex_device):
        raise HTTPException(422, "Only ChatGPT uses sign-in registrations.")
    if body.chatgpt and body.codex_device:
        raise HTTPException(422, "Choose one sign-in method.")
    if body.chatgpt or body.codex_device:
        if (
            body.api_key.get_secret_value()
            or body.llm_keyless_local
            or body.llm_base_url not in ("", RESOURCE)
        ):
            raise HTTPException(422, "ChatGPT uses sign-in only.")
        return current.model_copy(
            update={
                "llm_base_url": RESOURCE,
                "codex_device": body.codex_device,
                "plan_slot": body.registration or slot,
                "llm_keyless_local": False,
                "llm_api_key": "",
                "llm_custom_headers_json": "{}",
            }
        )
    same = body.llm_base_url == current.llm_base_url and not body.llm_keyless_local
    key = body.api_key.get_secret_value().strip()
    if not key and same:
        key = current.llm_api_key
    if problem := endpoint_issue(body.llm_base_url, body.llm_keyless_local):
        raise HTTPException(422, problem)
    if not body.llm_keyless_local and not key_valid(key):
        raise HTTPException(422, "Enter a provider key or choose a keyless local service.")
    return current.model_copy(
        update={
            "codex_device": False,
            "plan_slot": None,
            "llm_base_url": body.llm_base_url,
            "llm_keyless_local": body.llm_keyless_local,
            "llm_api_key": "" if body.llm_keyless_local else key,
            "llm_custom_headers_json": current.llm_custom_headers_json if same else "{}",
        }
    )


def candidate(current: Settings, body: Connection) -> Settings:
    saved = None
    if body.providers:
        if body.fast_id not in body.providers or body.deep_id not in body.providers:
            raise HTTPException(422, "Choose a connection for Fast and Deep.")
        entries = {}
        empty = current.model_copy(update={"llm_api_key": "", "llm_custom_headers_json": "{}"})
        for key, item in body.providers.items():
            if item.saved_id and item.saved_id != key:
                raise HTTPException(422, "Saved connection changed. Refresh setup.")
            route = credentials(current if item.saved_id else empty, item)
            if route.plan_slot and any(
                entry.plan_slot == route.plan_slot and entry.codex_device == route.codex_device
                for entry in entries.values()
            ):
                raise HTTPException(422, "Use one connection for each ChatGPT account.")
            entries[key] = snapshot(route)
        saved = ProviderLibrary(providers=entries, fast_id=body.fast_id, deep_id=body.deep_id)
        fast = current.model_copy(update=entries[body.fast_id].model_dump())
        deep = (
            current.model_copy(update=entries[body.deep_id].model_dump())
            if body.fast_id != body.deep_id
            else None
        )
    else:
        fast = credentials(current, body)
        deep = (
            credentials(independent_deep(current), body.deep_provider, "deep")
            if body.deep_provider
            else None
        )
    if not deep and body.llm_fast_model == body.llm_deep_model and body.fast_rate != body.deep_rate:
        raise HTTPException(422, "Use the same prices for identical model IDs.")
    rates = {body.llm_fast_model: body.fast_rate.model_dump(mode="json")}
    deep_rate = {body.llm_deep_model: body.deep_rate.model_dump(mode="json")}
    override = None
    if deep:
        override = ProviderConfig.model_validate(
            {
                **deep.model_dump(include=set(ProviderConfig.model_fields)),
                "llm_model_pricing_json": json.dumps(deep_rate),
            }
        )
    else:
        rates.update(deep_rate)
    cfg = fast.model_copy(
        update={
            **body.model_dump(include=set(FIELDS) - {"llm_base_url", "llm_keyless_local"}),
            "provider_library": saved,
            "deep_override": override,
            "llm_model_pricing_json": json.dumps(rates),
        }
    )
    if problem := issue(cfg):
        raise HTTPException(422, problem)
    return cfg
