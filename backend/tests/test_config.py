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
        "LLM_MODEL_PRICING_JSON",
        "LLM_MAX_RETRIES",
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
    assert settings.llm_model_pricing == {}
    assert settings.llm_max_retries == 2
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


def test_settings_model_pricing_json_valid_and_invalid() -> None:
    settings = Settings(
        _env_file=None,
        llm_model_pricing_json='{"custom-flash":{"input_per_1m":"0.25","output_per_1m":"0.75"}}',
    )
    assert settings.llm_model_pricing == {
        "custom-flash": (Decimal("0.25"), Decimal("0.75")),
    }

    with pytest.raises(ValidationError, match="valid JSON"):
        Settings(_env_file=None, llm_model_pricing_json="{bad}")

    with pytest.raises(ValidationError, match="missing 'output_per_1m'"):
        Settings(_env_file=None, llm_model_pricing_json='{"m":{"input_per_1m":"1"}}')

    with pytest.raises(ValidationError, match="cannot be negative"):
        Settings(
            _env_file=None,
            llm_model_pricing_json='{"m":{"input_per_1m":"-1","output_per_1m":"1"}}',
        )


def test_settings_rejects_negative_budget_caps() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_daily_tokens=-1)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, daily_usd_cap=Decimal("-0.50"))


def test_settings_repr_omits_secrets() -> None:
    settings = Settings(
        _env_file=None,
        llm_api_key="sk-synthetic-secret-value-12345",
        app_passcode="synthetic-passcode-999",
    )
    rendered = repr(settings)
    assert "sk-synthetic-secret-value-12345" not in rendered
    assert "synthetic-passcode-999" not in rendered
