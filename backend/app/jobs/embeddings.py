"""Explicit embedding routes, separate from Fast and Deep."""

import asyncio
import hashlib
import json
import math
import time
from typing import Literal

import httpx
import numpy as np
from cryptography.fernet import InvalidToken
from pydantic import BaseModel, Field, SecretStr, ValidationError
from sqlalchemy import select

from app.db.models import Embedding, User
from app.jobs import local_model
from app.llm.catalog import provider as catalog_provider
from app.llm.connection import ProviderId, account_settings, key_valid, library
from app.llm.ledger import LlmBudgetLedger
from app.llm.pricing import compute_cost_usd
from app.llm.vault import cipher

GO_RATES = {"text-embedding-3-small": 0.02, "qwen3-embedding-8b": 0.01, "gemini-embedding-2": 0.20}
ENDPOINTS = {
    "go": "https://opencode.ai/inference/go/openai/v1/embeddings",
    "openai": "https://api.openai.com/v1/embeddings",
    "openrouter": "https://openrouter.ai/api/v1/embeddings",
}
EMBEDDING_PROVIDERS = {
    "opencode-go": "go",
    "openai": "openai",
    "openrouter": "openrouter",
}


class Matching(BaseModel):
    mode: Literal["off", "local", "cloud"]
    provider: Literal["openai", "openrouter", "go"] = "openai"
    model: str = Field(default="text-embedding-3-small", pattern=r"^[a-zA-Z0-9_./:-]{1,128}$")
    price: float = Field(default=0, ge=0, le=1000, allow_inf_nan=False)
    key: SecretStr = Field(default=SecretStr(""), max_length=8192)
    saved_id: ProviderId | None = None
    consent: bool = False
    approved_hash: str = ""


def _load_settings(user: User, settings):
    try:
        return account_settings(user, settings)
    except (InvalidToken, ValueError, KeyError, OSError, ValidationError):
        return None


def saved_connections(user: User, settings) -> list[dict]:
    cfg = _load_settings(user, settings)
    if cfg is None:
        return []
    saved = library(cfg)
    items = []
    for key, entry in saved.providers.items():
        if entry.plan_slot or entry.llm_keyless_local or not key_valid(entry.llm_api_key):
            continue
        emb_provider = EMBEDDING_PROVIDERS.get(catalog_provider(entry.llm_base_url))
        if not emb_provider:
            continue
        slots = [
            slot
            for slot, active in (("fast", saved.fast_id), ("deep", saved.deep_id))
            if active == key
        ]
        items.append({"id": key, "provider": emb_provider, "slots": slots})
    return items


def saved_connection_key(
    user: User, settings, saved_id: str, expected_provider: str
) -> str | None:
    cfg = _load_settings(user, settings)
    if cfg is None:
        return None
    entry = library(cfg).providers.get(saved_id)
    if (
        not entry
        or entry.plan_slot
        or entry.llm_keyless_local
        or not key_valid(entry.llm_api_key)
        or EMBEDDING_PROVIDERS.get(catalog_provider(entry.llm_base_url)) != expected_provider
    ):
        return None
    return entry.llm_api_key


def resolve_key(user: User, settings, config: dict) -> str:
    if saved_id := config.get("saved_id"):
        key = saved_connection_key(user, settings, saved_id, config["provider"])
        if not key:
            raise ValueError("saved connection unavailable")
        return key
    if not user.embedding_secret:
        raise ValueError("consent changed")
    return cipher(settings).decrypt(user.embedding_secret.encode()).decode()


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def unit(values, dimensions=None):
    vector = np.asarray(values, dtype=np.float32)
    if vector.ndim != 1 or not 1 <= len(vector) <= 4096 or dimensions and len(vector) != dimensions:
        raise ValueError("dimension mismatch")
    norm = np.linalg.norm(vector)
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("invalid embedding")
    return vector / norm


async def cloud(factory, settings, owner, config, key, texts):
    async with factory() as db:
        settings = account_settings(await db.get(User, owner), settings)
    model = config["model"]
    endpoint = ENDPOINTS[config["provider"]]
    rates = {model: {"input_per_1m": config["price"], "output_per_1m": 0}}
    route = settings.model_copy(
        update={
            "plan_slot": None,
            "codex_device": False,
            "llm_base_url": endpoint,
            "llm_model_pricing_json": json.dumps(rates),
        }
    )
    ledger = LlmBudgetLedger(factory, route)
    # One token per UTF-8 byte plus overhead is deliberately conservative.
    tokens = sum(len(t.encode()) + 16 for t in texts)
    run = await ledger.reserve_attempt(
        user_id=owner,
        task_type="embedding",
        slot="embedding",
        model_id=model,
        prompt_version=None,
        prompt_hash=None,
        estimated_input_tokens=tokens,
    )
    start = time.monotonic()
    status = "error"
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            async with client.stream(
                "POST",
                endpoint,
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "input": texts, "encoding_format": "float"},
            ) as res:
                res.raise_for_status()
                raw = bytearray()
                async for chunk in res.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 4_000_000:
                        raise ValueError("oversized embedding response")
        data = json.loads(raw)
        rows = sorted(data["data"], key=lambda r: r["index"])
        if [r["index"] for r in rows] != list(range(len(texts))):
            raise ValueError("missing embeddings")
        vectors = [unit(row["embedding"], config.get("dimensions")) for row in rows]
        usage = data.get("usage") or {}
        actual = usage.get("total_tokens") or usage.get("prompt_tokens")
        if type(actual) is int and 0 < actual <= 2_147_483_647:
            tokens = actual
        status = "success"
        return vectors
    finally:
        await ledger.finalize_attempt(
            run,
            status=status,
            input_tokens=tokens,
            output_tokens=0,
            cost_usd=compute_cost_usd(model, tokens, 0, route),
            latency_ms=int((time.monotonic() - start) * 1000),
            error_code=None if status == "success" else "embedding_unavailable",
        )


async def vectors(factory, settings, owner, config, texts):
    scope = dict(
        user_id=owner,
        provider=config["provider"],
        model=config["model"],
        dimensions=config["dimensions"],
    )
    unique = {digest(text): text for text in texts}
    async with factory() as db:
        cached = await db.scalars(
            select(Embedding).filter_by(**scope).where(Embedding.digest.in_(unique.keys()))
        )
        found = {row.digest: unit(row.vector, scope["dimensions"]) for row in cached}
    missing = [k for k in unique if k not in found]
    for i in range(0, len(missing), 16):
        batch = missing[i : i + 16]
        inputs = [unique[k] for k in batch]
        if config["mode"] == "local":
            output = await asyncio.to_thread(local_model.encode, inputs)
        else:
            async with factory() as db:
                user = await db.get(User, owner)
                if user.matching != config:
                    raise ValueError("consent changed")
                key = resolve_key(user, settings, config)
            output = await cloud(factory, settings, owner, config, key, inputs)
        async with factory.begin() as db:
            for k, v in zip(batch, output, strict=True):
                found[k] = unit(v, scope["dimensions"])
                db.add(Embedding(**scope, digest=k, vector=found[k].tolist()))
    return [found[digest(t)] for t in texts], len(missing)
