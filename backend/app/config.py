"""Application configuration loaded from environment variables."""

from __future__ import annotations

import json
from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app import __version__


class Settings(BaseSettings):
    """Typed runtime settings for the Shortlist backend."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Runtime
    app_name: str = "Shortlist"
    app_version: str = __version__
    app_env: Literal["development", "production", "test"] = "development"
    log_level: str = "INFO"

    # Database
    database_url: str = (
        "postgresql+asyncpg://shortlist:shortlist_dev_change_me@localhost:5432/shortlist"
    )

    # Auth
    auth_mode: Literal["trusted_network", "passcode"] = "trusted_network"
    app_passcode: str | None = None
    default_user_email: str = "default@local"

    # LLM Gateway (OpenAI-compatible)
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_fast_model: str = "gpt-4o-mini"
    llm_deep_model: str = "gpt-4o"
    llm_custom_headers_json: str = "{}"
    llm_timeout_seconds: float = Field(default=60.0, gt=0)

    # Fail-closed spend caps
    max_daily_tokens: int = Field(default=500_000, ge=0)
    max_daily_requests: int = Field(default=300, ge=0)
    daily_usd_cap: Decimal = Field(default=Decimal("2.00"), ge=Decimal("0"))
    monthly_usd_cap: Decimal = Field(default=Decimal("25.00"), ge=Decimal("0"))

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

    @property
    def llm_custom_headers(self) -> dict[str, str]:
        """Return parsed custom HTTP headers for LLM requests."""
        parsed = json.loads(self.llm_custom_headers_json or "{}")
        return {str(k): str(v) for k, v in parsed.items()}


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
