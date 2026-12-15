"""Unit tests for typed application Settings."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "AUTH_MODE",
        "LLM_BASE_URL",
        "LLM_CUSTOM_HEADERS_JSON",
        "MAX_DAILY_TOKENS",
        "MAX_DAILY_REQUESTS",
        "DAILY_USD_CAP",
        "MONTHLY_USD_CAP",
    ):
        monkeypatch.delenv(key, raising=False)

    settings = Settings(_env_file=None)
    assert settings.auth_mode == "trusted_network"
    assert settings.default_user_email == "default@local"
    assert settings.llm_custom_headers == {}
    assert settings.max_daily_tokens == 500_000
    assert settings.max_daily_requests == 300
    assert settings.daily_usd_cap == Decimal("2.00")
    assert settings.monthly_usd_cap == Decimal("25.00")


def test_settings_custom_headers_json_valid() -> None:
    settings = Settings(
        _env_file=None,
        llm_custom_headers_json='{"User-Agent":"shortlist/0.1","x-opencode-session":"abc"}',
    )
    assert settings.llm_custom_headers == {
        "User-Agent": "shortlist/0.1",
        "x-opencode-session": "abc",
    }


def test_settings_custom_headers_json_invalid() -> None:
    with pytest.raises(ValidationError, match="valid JSON"):
        Settings(_env_file=None, llm_custom_headers_json="{not-json}")

    with pytest.raises(ValidationError, match="JSON object"):
        Settings(_env_file=None, llm_custom_headers_json='["not-an-object"]')

    with pytest.raises(ValidationError, match="string key/values"):
        Settings(_env_file=None, llm_custom_headers_json='{"count": 42}')


def test_settings_rejects_negative_budget_caps() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_daily_tokens=-1)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, daily_usd_cap=Decimal("-0.50"))
