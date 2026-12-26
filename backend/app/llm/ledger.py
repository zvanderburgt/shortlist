"""Concurrency-safe, fail-closed LLM budget reservation and per-attempt ledger."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import DiscoveryRun, LlmRun, User
from app.llm.errors import BudgetExceededError
from app.llm.pricing import compute_cost_usd, is_go

logger = structlog.get_logger(__name__)

# Statuses excluded from consumed request/token/USD counts.
_NON_CONSUMED_STATUSES = ("budget_blocked",)

# Per-user asyncio locks serialize concurrent in-process reservations (SQLite & Postgres).
_USER_LOCKS: dict[uuid.UUID, asyncio.Lock] = {}


def _get_user_lock(user_id: uuid.UUID) -> asyncio.Lock:
    lock = _USER_LOCKS.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _USER_LOCKS[user_id] = lock
    return lock


@dataclass(frozen=True)
class UsageSnapshot:
    """Aggregated daily/monthly usage and recent run ledger entries for a user."""

    daily_requests: int
    daily_tokens: int
    daily_cost_usd: Decimal
    monthly_cost_usd: Decimal
    recent_runs: list[LlmRun]


def provider_id(
    user_id: uuid.UUID, slot: str, chatgpt: bool, device: bool = False, go: bool = False
) -> uuid.UUID:
    """Stable per-user route identity, independent of key rotation and model names."""
    kind = "go" if go else "device" if device else "chatgpt" if chatgpt else "api"
    return uuid.uuid5(user_id, f"shortlist:{slot}:{kind}")


def opportunity_metadata(data: dict) -> dict:
    """Only request shape, never caller text or validation outcomes."""
    result = {}
    if data.get("depth") in ("initial", "full"):
        result["depth"] = data["depth"]
    for key in ("jobs", "format_revision"):
        if type(data.get(key)) is int and data[key] > 0:
            result[key] = data[key]
    if (
        result.get("depth") == "initial"
        and 2 <= result.get("jobs", 0) <= 8
        and data.get("compression_arm") in ("ordinary", "shared")
    ):
        result["compression_arm"] = data["compression_arm"]
    return result


def can_bypass_daily_limits(cfg: Settings) -> bool:
    # A zero workspace cap is an explicit pause, not an allowance to override.
    return 0 not in (cfg.max_daily_requests, cfg.max_daily_tokens, cfg.daily_usd_cap)


def exceeds(limit, used, reserved):
    return limit is not None and (used >= limit or used + reserved > limit)


def remaining(limit, used):
    return None if limit is None else max(0, limit - used)


def request_limit(*limits: int | None) -> int | None:
    return min((value for value in limits if value is not None), default=None)


def discovery_settings(cfg: Settings) -> Settings:
    # Reserve at least a fifth of each finite shared cap for interactive work.
    def share(limit):
        if limit is None:
            return None
        return limit * 4 // 5 if isinstance(limit, int) else limit * Decimal("0.8")

    return cfg.model_copy(
        update={
            "max_daily_requests": share(cfg.max_daily_requests),
            "max_daily_tokens": share(cfg.max_daily_tokens),
            "daily_usd_cap": share(cfg.daily_usd_cap),
            "monthly_usd_cap": share(cfg.monthly_usd_cap),
            "llm_max_retries": 0,
        }
    )


class LlmBudgetLedger:
    """Atomic pre-flight budget guard and per-attempt llm_runs recorder."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        discovery: bool = False,
        discovery_run_id: uuid.UUID | None = None,
    ) -> None:
        self._discovery = discovery
        self._discovery_run_id = discovery_run_id
        self._session_factory = session_factory
        self._can_skip_daily = discovery and can_bypass_daily_limits(settings)
        self._settings = discovery_settings(settings) if discovery else settings

    @staticmethod
    def _window_starts(now: datetime) -> tuple[datetime, datetime]:
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        month_start = day_start.replace(day=1)
        return day_start, month_start

    @classmethod
    async def _query_usage_totals(
        cls,
        session: AsyncSession,
        user_id: uuid.UUID,
        now: datetime,
    ) -> tuple[int, int, Decimal, Decimal]:
        day_start, month_start = cls._window_starts(now)

        daily_stmt = select(
            func.count(LlmRun.id),
            func.coalesce(func.sum(LlmRun.input_tokens + LlmRun.output_tokens), 0),
            func.coalesce(func.sum(LlmRun.cost_usd), Decimal("0")),
        ).where(
            LlmRun.user_id == user_id,
            LlmRun.created_at >= day_start,
            LlmRun.status.notin_(_NON_CONSUMED_STATUSES),
        )
        daily_row = (await session.execute(daily_stmt)).one()
        daily_requests = int(daily_row[0] or 0)
        daily_tokens = int(daily_row[1] or 0)
        daily_cost = Decimal(str(daily_row[2] or "0"))

        monthly_stmt = select(
            func.coalesce(func.sum(LlmRun.cost_usd), Decimal("0")),
        ).where(
            LlmRun.user_id == user_id,
            LlmRun.created_at >= month_start,
            LlmRun.status.notin_(_NON_CONSUMED_STATUSES),
        )
        monthly_val = (await session.execute(monthly_stmt)).scalar_one()
        monthly_cost = Decimal(str(monthly_val or "0"))

        return daily_requests, daily_tokens, daily_cost, monthly_cost

    def _check_caps(
        self,
        *,
        daily_requests: int,
        daily_tokens: int,
        daily_cost: Decimal,
        monthly_cost: Decimal,
        estimated_input_tokens: int,
        estimated_cost: Decimal,
        skip_daily: bool,
    ) -> tuple[str, str] | None:
        cfg = self._settings
        if not skip_daily and exceeds(cfg.max_daily_requests, daily_requests, 1):
            return (
                "max_daily_requests",
                f"Daily LLM request cap reached ({daily_requests}/{cfg.max_daily_requests}).",
            )
        if not skip_daily and exceeds(cfg.max_daily_tokens, daily_tokens, estimated_input_tokens):
            return (
                "max_daily_tokens",
                f"Daily LLM token cap reached ({daily_tokens}/{cfg.max_daily_tokens}).",
            )
        if not skip_daily and exceeds(cfg.daily_usd_cap, daily_cost, estimated_cost):
            return (
                "daily_usd_cap",
                f"Daily LLM USD cap reached (${daily_cost:.4f}/${cfg.daily_usd_cap:.2f}).",
            )
        if exceeds(cfg.monthly_usd_cap, monthly_cost, estimated_cost):
            return (
                "monthly_usd_cap",
                f"Monthly LLM USD cap reached (${monthly_cost:.4f}/${cfg.monthly_usd_cap:.2f}).",
            )
        return None

    @classmethod
    async def _discovery_usage(cls, session, user_id, now):
        start, _ = cls._window_starts(now)
        count, spend = (
            await session.execute(
                select(func.count(LlmRun.id), func.coalesce(func.sum(LlmRun.cost_usd), 0)).where(
                    LlmRun.user_id == user_id,
                    LlmRun.task_type.in_(
                        [
                            "discovery_jd",
                            "discovery_jd:repair",
                            "discovery_skills",
                            "discovery_skills:repair",
                            "discovery_opportunity",
                        ]
                    ),
                    LlmRun.created_at >= start,
                    LlmRun.status.notin_(_NON_CONSUMED_STATUSES),
                )
            )
        ).one()
        return count, Decimal(str(spend))

    @classmethod
    async def discovery_allowance(cls, session, user_id, settings, config):
        """Snapshot only. The locked reservation still checks every attempt and repair."""
        cfg = discovery_settings(settings)
        now = datetime.now(UTC)
        requests, tokens, daily, monthly = await cls._query_usage_totals(session, user_id, now)
        skip_daily = config.skip_daily_limits and can_bypass_daily_limits(settings)
        count, spend = await cls._discovery_usage(session, user_id, now)
        local_left = None if skip_daily else remaining(config.daily_requests, count)
        shared_left = None if skip_daily else remaining(cfg.max_daily_requests, requests)
        return dict(
            skip_daily_limits=skip_daily,
            requests_left=request_limit(local_left, shared_left),
            discovery_left=local_left,
            workspace_left=shared_left,
            tokens_left=None if skip_daily else remaining(cfg.max_daily_tokens, tokens),
            output_reserve=cfg.llm_extract_jd_tokens,
            discovery_usd_left=None if skip_daily else remaining(config.daily_usd, spend),
            daily_usd_left=None if skip_daily else remaining(cfg.daily_usd_cap, daily),
            monthly_usd_left=remaining(cfg.monthly_usd_cap, monthly),
        )

    async def _discovery_limit(self, session, user_id, now, estimated_cost, config):
        if config.get("mode") != "fast":
            return ("discovery_disabled", "Automatic Fast scoring is disabled.")
        count, spend = await self._discovery_usage(session, user_id, now)
        if config["daily_requests"] is not None and count >= config["daily_requests"]:
            return ("discovery_requests", "Daily discovery request limit reached.")
        if config["daily_usd"] is not None and spend + estimated_cost > Decimal(
            str(config["daily_usd"])
        ):
            return ("discovery_cost", "Daily discovery cost limit reached.")
        return None

    async def reserve_attempt(
        self,
        *,
        user_id: uuid.UUID,
        task_type: str,
        model_id: str,
        prompt_version: str | None,
        prompt_hash: str | None,
        estimated_input_tokens: int,
        estimated_output_tokens: int = 0,
        diagnostics: dict | None = None,
        slot: str = "fast",
    ) -> uuid.UUID:
        """Atomically verify all daily/monthly caps and reserve a pending llm_runs row.

        Fails closed under concurrency by serializing per-user checks with an in-process
        asyncio.Lock plus PostgreSQL row-level `SELECT ... FOR UPDATE` on `users`.
        """
        if self._discovery:
            task_type = task_type.replace("extract_jd", "discovery_jd").replace(
                "match_skills", "discovery_skills"
            )
        route = self._settings.for_slot(slot)
        route_id = provider_id(
            user_id, slot, bool(route.plan_slot), route.codex_device, is_go(route.llm_base_url)
        )
        estimated_cost = compute_cost_usd(
            model_id=model_id,
            input_tokens=estimated_input_tokens,
            output_tokens=estimated_output_tokens,
            settings=route,
        )

        lock = _get_user_lock(user_id)
        async with lock:
            async with self._session_factory() as session:
                bind = session.get_bind()
                if bind is not None and bind.dialect.name == "postgresql":
                    await session.execute(
                        select(User.id).where(User.id == user_id).with_for_update()
                    )

                # Serialize Stop with each paid reservation, including schema repairs.
                if self._discovery_run_id:
                    active = await session.scalar(
                        select(DiscoveryRun.id)
                        .where(
                            DiscoveryRun.id == self._discovery_run_id,
                            DiscoveryRun.user_id == user_id,
                            DiscoveryRun.status == "running",
                            DiscoveryRun.error_code.is_distinct_from("stop_requested"),
                        )
                        .with_for_update()
                    )
                    if not active:
                        raise BudgetExceededError("stopped", "Discovery ranking stopped.")
                now = datetime.now(UTC)
                (
                    daily_requests,
                    daily_tokens,
                    daily_cost,
                    monthly_cost,
                ) = await self._query_usage_totals(session, user_id, now)

                # Check the live opt-in under the owner lock, including on repairs.
                config = {}
                if self._discovery or task_type.startswith("match_skills"):
                    config = (
                        await session.scalar(select(User.matching).where(User.id == user_id)) or {}
                    )
                if task_type.startswith("discovery_opportunity") and (
                    not self._discovery
                    or config.get("opportunity_review") is not True
                    or config.get("mode") != "fast"
                    or (
                        (diagnostics or {}).get("compression_arm")
                        and config.get("compare_shared_passages") is not True
                    )
                ):
                    raise BudgetExceededError("consent", "Opportunity review disabled.")
                if task_type.split(":")[0] in {"match_skills", "discovery_skills"} and (
                    config.get("related_experience") is not True
                    or (self._discovery and config.get("mode") != "fast")
                ):
                    raise BudgetExceededError("consent", "Related experience matching disabled.")
                skip_daily = (
                    self._can_skip_daily
                    and slot == "fast"
                    and config.get("mode") == "fast"
                    and config.get("skip_daily_limits") is True
                )
                violation = self._check_caps(
                    skip_daily=skip_daily,
                    daily_requests=daily_requests,
                    daily_tokens=daily_tokens,
                    daily_cost=daily_cost,
                    monthly_cost=monthly_cost,
                    estimated_input_tokens=estimated_input_tokens + estimated_output_tokens,
                    estimated_cost=estimated_cost,
                )
                if self._discovery and not skip_daily and violation is None:
                    violation = await self._discovery_limit(
                        session, user_id, now, estimated_cost, config
                    )
                if self._discovery_run_id and diagnostics:
                    diagnostics = {**diagnostics, "discovery_run_id": str(self._discovery_run_id)}
                if violation is not None:
                    cap_type, detail = violation
                    blocked_run = LlmRun(
                        diagnostics=diagnostics
                        if self._discovery_run_id or task_type == "discovery_opportunity"
                        else None,
                        provider_id=route_id,
                        user_id=user_id,
                        task_type=task_type,
                        model_id=model_id,
                        prompt_version=prompt_version,
                        prompt_hash=prompt_hash,
                        input_tokens=0,
                        output_tokens=0,
                        cost_usd=Decimal("0"),
                        latency_ms=0,
                        status="budget_blocked",
                        error_code=f"budget_{cap_type}",
                        created_at=now,
                    )
                    session.add(blocked_run)
                    await session.commit()
                    logger.warning(
                        "llm_budget_blocked",
                        user_id=str(user_id),
                        task_type=task_type,
                        model_id=model_id,
                        cap_type=cap_type,
                    )
                    raise BudgetExceededError(cap_type, detail)

                pending_run = LlmRun(
                    diagnostics=diagnostics,
                    provider_id=route_id,
                    user_id=user_id,
                    task_type=task_type,
                    model_id=model_id,
                    prompt_version=prompt_version,
                    prompt_hash=prompt_hash,
                    input_tokens=estimated_input_tokens,
                    output_tokens=estimated_output_tokens,
                    cost_usd=estimated_cost,
                    latency_ms=None,
                    status="pending",
                    error_code=None,
                    created_at=now,
                )
                session.add(pending_run)
                await session.commit()
                return pending_run.id

    async def release_unsent(self, run_id: uuid.UUID) -> None:
        """Return the request slot and token reserve if disclosure consent changed."""
        async with self._session_factory() as session:
            await session.execute(
                delete(LlmRun).where(LlmRun.id == run_id, LlmRun.status == "pending")
            )
            await session.commit()

    async def finalize_attempt(
        self,
        run_id: uuid.UUID,
        *,
        status: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: Decimal,
        latency_ms: int,
        error_code: str | None = None,
        diagnostics: dict | None = None,
    ) -> None:
        """Update a reserved llm_runs row with final usage, cost, latency, and status."""
        async with self._session_factory() as session:
            run = await session.get(LlmRun, run_id)
            if run is None:
                logger.warning("llm_run_missing_on_finalize", run_id=str(run_id))
                return
            if diagnostics:
                run.diagnostics = {**(run.diagnostics or {}), **diagnostics}
            run.status = status
            run.input_tokens = max(0, input_tokens)
            run.output_tokens = max(0, output_tokens)
            run.cost_usd = cost_usd
            run.latency_ms = max(0, latency_ms)
            run.error_code = error_code
            await session.commit()

    async def get_usage_snapshot(
        self,
        user_id: uuid.UUID,
        *,
        recent_limit: int = 20,
    ) -> UsageSnapshot:
        """Return current daily/monthly usage totals and recent llm_runs rows."""
        async with self._session_factory() as session:
            now = datetime.now(UTC)
            daily_requests, daily_tokens, daily_cost, monthly_cost = await self._query_usage_totals(
                session, user_id, now
            )
            recent_runs = []
            if recent_limit > 0:
                recent_stmt = (
                    select(LlmRun)
                    .where(LlmRun.user_id == user_id)
                    .order_by(LlmRun.created_at.desc())
                    .limit(recent_limit)
                )
                recent_runs = list((await session.execute(recent_stmt)).scalars().all())
            return UsageSnapshot(
                daily_requests=daily_requests,
                daily_tokens=daily_tokens,
                daily_cost_usd=daily_cost,
                monthly_cost_usd=monthly_cost,
                recent_runs=recent_runs,
            )
