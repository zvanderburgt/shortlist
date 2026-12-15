"""Operational LLM usage and spend-cap summary endpoints scoped to current user."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_llm_ledger
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import User
from app.llm.connection import configured
from app.llm.ledger import LlmBudgetLedger
from app.resume.schemas import LlmRunItem, LlmUsageOpsResponse

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/llm-usage", response_model=LlmUsageOpsResponse)
async def get_llm_usage(
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(configured),
    ledger: LlmBudgetLedger = Depends(get_llm_ledger),
) -> LlmUsageOpsResponse:
    """Return daily/monthly LLM usage totals against configured fail-closed caps."""
    snapshot = await ledger.get_usage_snapshot(user.id, recent_limit=limit)
    return LlmUsageOpsResponse(
        daily_requests=snapshot.daily_requests,
        max_daily_requests=settings.max_daily_requests,
        daily_tokens=snapshot.daily_tokens,
        max_daily_tokens=settings.max_daily_tokens,
        daily_cost_usd=snapshot.daily_cost_usd,
        daily_usd_cap=settings.daily_usd_cap,
        monthly_cost_usd=snapshot.monthly_cost_usd,
        monthly_usd_cap=settings.monthly_usd_cap,
        recent_runs=[LlmRunItem.model_validate(run) for run in snapshot.recent_runs],
    )
