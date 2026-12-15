"""Resolve a user's encrypted provider override without changing process settings."""

import hashlib
import ipaddress
import json
import os
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from app.auth.deps import get_current_user
from app.config import Settings, Thinking, get_settings
from app.db.models import User
from app.llm.catalog import provider
from app.llm.pricing import BUILTIN_MODEL_PRICING_USD_PER_1M, resolve_model_rates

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


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)
    llm_base_url: str = Field(max_length=1000)
    llm_keyless_local: bool = False
    api_key: SecretStr = Field(default=SecretStr(""), max_length=8192)


class Connection(Credentials):
    llm_fast_model: str = Field(min_length=1, max_length=128)
    llm_deep_model: str = Field(min_length=1, max_length=128)
    llm_fast_thinking: Thinking = "default"
    llm_deep_thinking: Thinking = "default"
    fast_rate: Rate
    deep_rate: Rate
    max_daily_requests: int = Field(ge=0)
    max_daily_tokens: int = Field(ge=0)
    daily_usd_cap: Decimal = Field(ge=0)
    monthly_usd_cap: Decimal = Field(ge=0)
    consent: Literal[True]


def cipher(settings: Settings, *, create: bool = False) -> Fernet:
    if settings.app_master_key:
        return Fernet(settings.app_master_key)
    folder = settings.provider_key_dir
    path = folder / "provider.key"
    if create and not path.exists():
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
                f.write(Fernet.generate_key())
                f.flush()
                os.fsync(f.fileno())
        except FileExistsError:
            pass
    return Fernet(path.read_bytes())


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
    problem = endpoint_issue(cfg.llm_base_url, cfg.llm_keyless_local)
    if problem:
        return problem
    if not cfg.llm_keyless_local and not key_valid(cfg.llm_api_key):
        return "Enter a provider key or choose a keyless local service."
    if any(not m.strip() or len(m) > 128 for m in (cfg.llm_fast_model, cfg.llm_deep_model)):
        return "Choose both model IDs."
    if any(getattr(cfg, k) <= 0 for k in CAPS):
        return "A zero limit pauses calls. Choose positive limits to enable testing."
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
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


REJECTED = "Provider rejected the connection. Check your key, endpoint and model access."


def problem_for(user: User, cfg: Settings) -> str | None:
    return REJECTED if user.rejected_provider == fingerprint(cfg) else issue(cfg)


def resolve(user: User, base: Settings) -> tuple[Settings, str | None]:
    if not user.provider_ciphertext:
        if base.llm_keyless_local:
            base = base.model_copy(update={"llm_api_key": "", "llm_custom_headers_json": "{}"})
        return base, problem_for(user, base)
    try:
        data = json.loads(cipher(base).decrypt(user.provider_ciphertext.encode()))
        if data.pop("owner") != str(user.id):
            raise ValueError
        cfg = Settings.model_validate({**base.model_dump(), **data})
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
    for slot in ("fast", "deep"):
        mid = getattr(cfg, f"llm_{slot}_model")
        a, b = resolve_model_rates(mid, cfg)
        if mid in cfg.llm_model_pricing:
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
        "has_key": key_valid(cfg.llm_api_key),
    }


def credentials(current: Settings, body: Credentials) -> Settings:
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
            "llm_base_url": body.llm_base_url,
            "llm_keyless_local": body.llm_keyless_local,
            "llm_api_key": "" if body.llm_keyless_local else key,
            "llm_custom_headers_json": current.llm_custom_headers_json if same else "{}",
        }
    )


def candidate(current: Settings, body: Connection) -> Settings:
    current = credentials(current, body)
    if body.llm_fast_model == body.llm_deep_model and body.fast_rate != body.deep_rate:
        raise HTTPException(422, "Use the same prices for identical model IDs.")
    rates = {
        body.llm_fast_model: body.fast_rate.model_dump(mode="json"),
        body.llm_deep_model: body.deep_rate.model_dump(mode="json"),
    }
    cfg = current.model_copy(
        update={
            **body.model_dump(include=set(FIELDS)),
            "llm_model_pricing_json": json.dumps(rates),
        }
    )
    if problem := issue(cfg):
        raise HTTPException(422, problem)
    return cfg
