"""Operational LLM usage and spend-cap summary endpoints scoped to current user."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_llm_ledger
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import LlmRun, User
from app.db.session import get_db
from app.llm.connection import configured
from app.llm.ledger import LlmBudgetLedger, provider_id
from app.prompts.loader import PromptTemplate, load_prompt
from app.resume.schemas import LlmRunItem, LlmUsageOpsResponse
from app.resume.tailoring import PROMPT_VERSIONS

router = APIRouter(prefix="/api/ops", tags=["ops"])


def _matching_prompt(run: LlmRun) -> PromptTemplate | None:
    task = run.task_type.removesuffix(":repair")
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
            "clarify_master",
            "extract_jd",
            "tailor_resume",
            "build_master",
            "fit_resume",
            "review_resume",
            "match_skills",
            "discovery_opportunity",
        }
        and run.prompt_version in PROMPT_VERSIONS
    ):
        try:
            prompt = load_prompt(task, run.prompt_version)
        except FileNotFoundError:
            pass
        else:
            if run.prompt_hash == prompt.prompt_hash:
                return prompt
    return None


def _template(prompt: PromptTemplate) -> str:
    return f"{prompt.system}\n\n{prompt.user_template}"


@router.get("/llm-usage/{run_id}/prompt")
async def get_run_prompt(
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    run = await db.scalar(select(LlmRun).where(LlmRun.user_id == user.id, LlmRun.id == run_id))
    prompt = _matching_prompt(run) if run else None
    if not prompt:
        raise HTTPException(404, "Prompt template unavailable.")
    return {"template": _template(prompt)}


@router.get("/llm-usage", response_model=LlmUsageOpsResponse)
async def get_llm_usage(
    limit: int = Query(default=20, ge=0, le=100),
    templates: bool = True,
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
        prompt = _matching_prompt(run)
        item.prompt_available = prompt is not None
        if templates and prompt:
            item.prompt_template = _template(prompt)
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
