"""Concurrency-safe, fail-closed LLM budget reservation and per-attempt ledger."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import structlog
from sqlalchemy import func, select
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


def discovery_settings(cfg: Settings) -> Settings:
    # Reserve at least a fifth of each shared cap for interactive work.
    return cfg.model_copy(
        update={
            "max_daily_requests": cfg.max_daily_requests * 4 // 5,
            "max_daily_tokens": cfg.max_daily_tokens * 4 // 5,
            "daily_usd_cap": cfg.daily_usd_cap * Decimal("0.8"),
            "monthly_usd_cap": cfg.monthly_usd_cap * Decimal("0.8"),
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
        self._settings = settings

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
    ) -> tuple[str, str] | None:
        cfg = self._settings
        if cfg.max_daily_requests <= 0 or daily_requests + 1 > cfg.max_daily_requests:
            return (
                "max_daily_requests",
                f"Daily LLM request cap reached ({daily_requests}/{cfg.max_daily_requests}).",
            )
        if (
            cfg.max_daily_tokens <= 0
            or daily_tokens >= cfg.max_daily_tokens
            or daily_tokens + estimated_input_tokens > cfg.max_daily_tokens
        ):
            return (
                "max_daily_tokens",
                f"Daily LLM token cap reached ({daily_tokens}/{cfg.max_daily_tokens}).",
            )
        if (
            cfg.daily_usd_cap <= Decimal("0")
            or daily_cost >= cfg.daily_usd_cap
            or daily_cost + estimated_cost > cfg.daily_usd_cap
        ):
            return (
                "daily_usd_cap",
                f"Daily LLM USD cap reached (${daily_cost:.4f}/${cfg.daily_usd_cap:.2f}).",
            )
        if (
            cfg.monthly_usd_cap <= Decimal("0")
            or monthly_cost >= cfg.monthly_usd_cap
            or monthly_cost + estimated_cost > cfg.monthly_usd_cap
        ):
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
                    LlmRun.task_type.in_(["discovery_jd", "discovery_jd:repair"]),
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
        count, spend = await cls._discovery_usage(session, user_id, now)
        local_left = max(0, config.daily_requests - count)
        shared_left = max(0, cfg.max_daily_requests - requests)
        return dict(
            requests_left=min(local_left, shared_left),
            discovery_left=local_left,
            workspace_left=shared_left,
            tokens_left=max(0, cfg.max_daily_tokens - tokens),
            output_reserve=cfg.llm_extract_jd_tokens,
            discovery_usd_left=max(0, config.daily_usd - spend),
            daily_usd_left=max(0, cfg.daily_usd_cap - daily),
            monthly_usd_left=max(0, cfg.monthly_usd_cap - monthly),
        )

    async def _discovery_limit(self, session, user_id, now, estimated_cost):
        # Read live consent and caps under the same owner lock as the reservation.
        config = await session.scalar(select(User.matching).where(User.id == user_id))
        if not config or config.get("mode") != "fast":
            return ("discovery_disabled", "Automatic Fast scoring is disabled.")
        count, spend = await self._discovery_usage(session, user_id, now)
        if count >= config["daily_requests"]:
            return ("discovery_requests", "Daily discovery request limit reached.")
        if spend + estimated_cost > Decimal(str(config["daily_usd"])):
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
            task_type = task_type.replace("extract_jd", "discovery_jd")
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

                violation = self._check_caps(
                    daily_requests=daily_requests,
                    daily_tokens=daily_tokens,
                    daily_cost=daily_cost,
                    monthly_cost=monthly_cost,
                    estimated_input_tokens=estimated_input_tokens + estimated_output_tokens,
                    estimated_cost=estimated_cost,
                )
                if self._discovery and violation is None:
                    violation = await self._discovery_limit(session, user_id, now, estimated_cost)
                if violation is not None:
                    cap_type, detail = violation
                    blocked_run = LlmRun(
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
