"""Application configuration loaded from environment variables."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app import __version__

DEFAULT_CLAIM_RESERVATION = 16384

Thinking = Literal[
    "default", "disabled", "enabled", "none", "minimal", "low", "medium", "high", "xhigh", "max"
]


class ProviderConfig(BaseModel):
    llm_base_url: str
    llm_keyless_local: bool
    llm_api_key: str = Field(repr=False)
    llm_custom_headers_json: str = Field(repr=False)
    llm_model_pricing_json: str
    codex_device: bool = False
    plan_slot: Literal["fast", "deep"] | None


class ProviderLibrary(BaseModel):
    tested_ids: list[str] | None = None
    providers: dict[str, ProviderConfig]
    fast_id: str
    deep_id: str


class Settings(BaseSettings):
    """Typed runtime settings for the Shortlist backend."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    # Runtime
    app_name: str = "Shortlist"
    app_version: str = __version__
    app_env: Literal["development", "production", "test"] = "development"
    log_level: str = "INFO"

    # Database
    redis_url: str = Field(default="redis://localhost:6379/0", repr=False)
    database_url: str = Field(
        default="postgresql+asyncpg://shortlist:shortlist_dev_change_me@localhost:5432/shortlist",
        repr=False,
    )

    # Auth
    auth_mode: Literal["trusted_network", "passcode", "password"] = "trusted_network"
    app_passcode: str | None = Field(default=None, repr=False)
    app_password_hash: str = Field(default="", repr=False)
    default_user_email: str = "default@local"

    # LLM Gateway (OpenAI-compatible)
    app_master_key: str = Field(default="", repr=False)
    siwc_container: bool = False
    chatgpt_http_origin: str = ""
    codex_device: bool = False
    plan_slot: Literal["fast", "deep"] | None = None
    provider_library: ProviderLibrary | None = Field(default=None, repr=False)
    deep_override: ProviderConfig | None = Field(default=None, repr=False)
    provider_key_dir: Path = Path.home() / ".shortlist"
    llm_keyless_local: bool = False
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = Field(default="", repr=False)
    llm_fast_thinking: Thinking = "default"
    llm_deep_thinking: Thinking = "default"
    llm_fast_model: str = "gpt-4o-mini"
    llm_deep_model: str = "gpt-4o"
    llm_custom_headers_json: str = Field(default="{}", repr=False)
    claim_extraction_timeout_seconds: float = Field(default=240.0, gt=0)
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_go_stream_claims: bool = True
    llm_reasoning_test_tokens: int = Field(default=2048, ge=1, le=131072)
    llm_connection_test_tokens: int = Field(default=512, ge=1, le=131072)
    llm_extract_claims_tokens: int = Field(default=DEFAULT_CLAIM_RESERVATION, ge=1, le=131072)
    llm_go_high_claims_tokens: int | None = Field(default=None, ge=1, le=131072)
    go_high_claims_timeout_seconds: float | None = Field(default=None, gt=0)
    llm_extract_jd_tokens: int = Field(default=4096, ge=1, le=131072)
    llm_tailor_resume_tokens: int = Field(default=16384, ge=1, le=131072)

    def output_limit(self, task: str, mode: str = "default") -> int:
        if task == "connection_test" and mode not in {"default", "none", "disabled"}:
            return self.llm_reasoning_test_tokens
        return {
            "connection_test": self.llm_connection_test_tokens,
            "extract_claims": self.llm_extract_claims_tokens,
            "extract_support": self.llm_extract_claims_tokens,
            "verify_master": self.llm_tailor_resume_tokens,
            "review_resume": self.llm_tailor_resume_tokens,
            "edit_master": self.llm_tailor_resume_tokens,
            "clarify_master": self.llm_tailor_resume_tokens,
            "extract_jd": self.llm_extract_jd_tokens,
            "match_skills": self.llm_extract_jd_tokens,
            "discovery_opportunity": self.llm_extract_jd_tokens,
            "tailor_resume": self.llm_tailor_resume_tokens,
            "build_master": self.llm_tailor_resume_tokens,
            "fit_resume": self.llm_tailor_resume_tokens,
        }.get(task.removesuffix(":repair"), 8192)

    llm_max_retries: int = Field(default=2, ge=0, le=5)
    llm_model_pricing_json: str = "{}"
    llm_default_input_usd_per_1m: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    llm_default_output_usd_per_1m: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))

    # Explicit null means unlimited; zero still pauses calls.
    max_daily_tokens: int | None = Field(default=500_000, ge=0)
    max_daily_requests: int | None = Field(default=300, ge=0)
    daily_usd_cap: Decimal | None = Field(default=Decimal("2.00"), ge=0)
    monthly_usd_cap: Decimal | None = Field(default=Decimal("25.00"), ge=0)

    def for_slot(self, slot: str) -> Settings:
        if slot == "deep" and self.deep_override:
            return self.model_copy(
                update={**self.deep_override.model_dump(), "deep_override": None}
            )
        return self

    @field_validator("llm_custom_headers_json")
    @classmethod
    def validate_custom_headers_json(cls, value: str) -> str:
        raw = value.strip() or "{}"
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("LLM_CUSTOM_HEADERS_JSON must be valid JSON") from exc
        if not isinstance(parsed, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in parsed.items()
        ):
            raise ValueError("LLM_CUSTOM_HEADERS_JSON must be a JSON object of string key/values")
        return raw

    @field_validator("llm_model_pricing_json")
    @classmethod
    def validate_model_pricing_json(cls, value: str) -> str:
        raw = value.strip() or "{}"
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("LLM_MODEL_PRICING_JSON must be valid JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("LLM_MODEL_PRICING_JSON must be a JSON object mapping model IDs")
        for model_id, entry in parsed.items():
            if not isinstance(model_id, str) or not isinstance(entry, dict):
                raise ValueError("Each LLM_MODEL_PRICING_JSON entry must be a JSON object")
            for field in ("input_per_1m", "output_per_1m"):
                if field not in entry:
                    raise ValueError(f"Pricing entry for '{model_id}' missing '{field}'")
                try:
                    rate = Decimal(str(entry[field]))
                except (InvalidOperation, ValueError) as exc:
                    raise ValueError(
                        f"Pricing '{field}' for '{model_id}' must be a valid decimal"
                    ) from exc
                if not rate.is_finite() or rate < 0:
                    raise ValueError(f"Pricing '{field}' for '{model_id}' cannot be negative")
        return raw

    @property
    def llm_custom_headers(self) -> dict[str, str]:
        """Return parsed custom HTTP headers for LLM requests."""
        parsed = json.loads(self.llm_custom_headers_json or "{}")
        return {str(k): str(v) for k, v in parsed.items()}

    @property
    def llm_model_pricing(self) -> dict[str, tuple[Decimal, Decimal]]:
        """Return parsed per-model (input_per_1m, output_per_1m) USD pricing."""
        parsed = json.loads(self.llm_model_pricing_json or "{}")
        return {
            str(model_id): (
                Decimal(str(entry["input_per_1m"])),
                Decimal(str(entry["output_per_1m"])),
            )
            for model_id, entry in parsed.items()
        }


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    try:
        return Settings()
    except ValidationError as exc:
        # Keep health and setup available for malformed provider environment entries.
        # Never relax an invalid budget or substitute a different endpoint for a key.
        overrides = {}
        for error in exc.errors(include_input=False):
            name = error["loc"][0]
            if name.startswith("llm_"):
                overrides[name] = Settings.model_fields[name].default
            elif name in {
                "max_daily_requests",
                "max_daily_tokens",
                "daily_usd_cap",
                "monthly_usd_cap",
            }:
                overrides[name] = 0
            else:
                raise
        overrides.update(llm_api_key="", llm_custom_headers_json="{}", llm_keyless_local=False)
        return Settings(**overrides)
