"""Typed exceptions for the Shortlist LLM gateway."""

from __future__ import annotations


class LLMError(Exception):
    """Base exception for LLM gateway failures."""

    def __init__(self, message: str, *, error_code: str = "llm_error") -> None:
        super().__init__(message)
        self.error_code = error_code


class BudgetExceededError(LLMError):
    """Raised fail-closed when a daily or monthly request/token/USD cap would be exceeded."""

    def __init__(self, cap_type: str, detail: str) -> None:
        super().__init__(detail, error_code=f"budget_{cap_type}")
        self.cap_type = cap_type


class LLMRequestError(LLMError):
    """Raised when an upstream LLM HTTP request fails after bounded retries."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str = "llm_request_error",
    ) -> None:
        super().__init__(message, error_code=error_code)
        self.status_code = status_code


class StructuredOutputError(LLMError):
    """Raised when structured JSON/Pydantic validation fails even after at most one repair."""

    def __init__(self, message: str, *, error_code: str = "structured_output_error") -> None:
        super().__init__(message, error_code=error_code)
