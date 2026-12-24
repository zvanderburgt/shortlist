"""Operational LLM usage and spend-cap summary endpoints scoped to current user."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_llm_ledger
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import User
from app.llm.connection import configured
from app.llm.ledger import LlmBudgetLedger, provider_id
from app.prompts.loader import load_prompt
from app.resume.schemas import LlmRunItem, LlmUsageOpsResponse
from app.resume.tailoring import PROMPT_VERSIONS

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
    routes = {
        provider_id(user.id, slot, plan, device, go): (slot, plan, device, go)
        for slot in ("fast", "deep")
        for plan, device, go in (
            (False, False, False),
            (True, False, False),
            (True, True, False),
            (False, False, True),
        )
    }
    runs = []
    for run in snapshot.recent_runs:
        item = LlmRunItem.model_validate(run)
        # Older rows predate slot attribution and remain ordinary API runs.
        item.slot, item.chatgpt, item.codex_device, item.opencode_go = routes.get(
            run.provider_id, (None, False, False, False)
        )
        task = item.task_type.removesuffix(":repair")
        if task == "discovery_jd":
            task = "extract_jd"
        if task == "discovery_skills":
            task = "match_skills"
        if (
            task
            in {
                "extract_claims",
                "extract_support",
                "verify_master",
                "edit_master",
                "extract_jd",
                "tailor_resume",
                "build_master",
                "fit_resume",
                "review_resume",
                "match_skills",
                "discovery_opportunity",
            }
            and item.prompt_version in PROMPT_VERSIONS
        ):
            try:
                prompt = load_prompt(task, item.prompt_version)
            except FileNotFoundError:
                pass
            else:
                if item.prompt_hash == prompt.prompt_hash:
                    item.prompt_template = f"{prompt.system}\n\n{prompt.user_template}"
        runs.append(item)
    return LlmUsageOpsResponse(
        daily_requests=snapshot.daily_requests,
        max_daily_requests=settings.max_daily_requests,
        daily_tokens=snapshot.daily_tokens,
        max_daily_tokens=settings.max_daily_tokens,
        daily_cost_usd=snapshot.daily_cost_usd,
        daily_usd_cap=settings.daily_usd_cap,
        monthly_cost_usd=snapshot.monthly_cost_usd,
        monthly_usd_cap=settings.monthly_usd_cap,
        recent_runs=runs,
    )
