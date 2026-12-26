"""FastAPI application entrypoint for Shortlist."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import structlog
from fastapi import Depends, FastAPI, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.builds import router as builds_router
from app.api.chatgpt import SignIn
from app.api.chatgpt import router as chatgpt_router
from app.api.claims import router as claims_router
from app.api.connection import router as connection_router
from app.api.device import Logins
from app.api.device import router as device_router
from app.api.digests import local_router as local_digests
from app.api.digests import router as digests_router
from app.api.discovery_coverage import router as discovery_coverage_router
from app.api.editor import router as editor_router
from app.api.intake import Extractions
from app.api.intake import router as intake_router
from app.api.jobs import router as jobs_router
from app.api.master import router as master_router
from app.api.ops import router as ops_router
from app.api.profile import router as profile_router
from app.api.readiness import router as readiness_router
from app.api.sessions import router as experience_router
from app.api.sources import local_router as local_sources
from app.api.sources import router as sources_router
from app.api.support import router as support_router
from app.api.upgrade import router as upgrade_router
from app.api.uploads import router as uploads_router
from app.api.variants import router as variants_router
from app.auth.deps import get_current_user
from app.auth.password import Sessions
from app.auth.password import router as password_router
from app.config import Settings, get_settings
from app.db.models import CandidateProfile, ProfileClaim, User
from app.db.seed import ensure_default_user
from app.db.session import check_db_connection, dispose_engine, get_db, get_session_factory
from app.llm.connection import configured
from app.logging import configure_logging

logger = structlog.get_logger(__name__)


class HealthResponse(BaseModel):
    """Health check payload returned by GET /api/healthz."""

    status: str
    version: str
    auth_mode: str
    database: str
    timestamp: datetime


class CurrentUserResponse(BaseModel):
    """Authenticated principal summary returned by GET /api/me."""

    id: str
    email: str
    auth_mode: str
    active_extraction_id: str | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize logging, idempotently seed default local user, and clean up on shutdown."""
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info(
        "shortlist_starting",
        version=settings.app_version,
        env=settings.app_env,
        auth_mode=settings.auth_mode,
    )

    if settings.auth_mode == "trusted_network":
        try:
            factory = get_session_factory()
            async with factory() as session:
                user = await ensure_default_user(session, email=settings.default_user_email)
                logger.info("default_user_ready", user_id=str(user.id))
        except Exception as exc:
            logger.warning("default_user_seed_skipped", error=str(exc))

    try:
        yield
    finally:
        await _app.state.extractions.close()
        await _app.state.devices.close()
        _app.state.signin.close()
        await dispose_engine()
        logger.info("shortlist_stopped")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )

    @application.get("/api/healthz", response_model=HealthResponse, tags=["ops"])
    async def healthz(
        db: AsyncSession = Depends(get_db),
        cfg: Settings = Depends(get_settings),
    ) -> JSONResponse:
        now = datetime.now(UTC)
        try:
            await check_db_connection(db)
            payload = HealthResponse(
                status="ok",
                version=cfg.app_version,
                auth_mode=cfg.auth_mode,
                database="ok",
                timestamp=now,
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content=payload.model_dump(mode="json"),
            )
        except Exception as exc:
            logger.warning("healthz_db_check_failed", error=str(exc))
            payload = HealthResponse(
                status="degraded",
                version=cfg.app_version,
                auth_mode=cfg.auth_mode,
                database="error",
                timestamp=now,
            )
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content=payload.model_dump(mode="json"),
            )

    @application.get(
        "/api/me",
        response_model=CurrentUserResponse,
        response_model_exclude_none=True,
        tags=["auth"],
    )
    async def me(
        user: User = Depends(get_current_user),
        cfg: Settings = Depends(get_settings),
    ) -> CurrentUserResponse:
        run = application.state.extractions.runs.get(user.id)
        return CurrentUserResponse(
            active_extraction_id=str(run.id) if run and not run.task.done() else None,
            id=str(user.id),
            email=user.email,
            auth_mode=cfg.auth_mode,
        )

    @application.get("/api/me/summary", tags=["auth"])
    async def workspace_summary(
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> dict[str, bool | int]:
        """Digest needs only counts and whether matching criteria are enabled."""
        criteria = (
            select(CandidateProfile.preferences_json["criteria"])
            .where(CandidateProfile.user_id == user.id)
            .order_by(CandidateProfile.version.desc())
            .limit(1)
            .scalar_subquery()
        )
        stmt = select(
            func.count(ProfileClaim.id),
            func.count().filter(ProfileClaim.verified_by_user.is_(False)),
            criteria,
        ).where(ProfileClaim.user_id == user.id)
        claims, unconfirmed, rules = (await db.execute(stmt)).one()
        return {"claims": claims, "unconfirmed": unconfirmed, "has_criteria": rules is not None}

    application.state.sessions = Sessions()
    application.include_router(password_router)
    application.include_router(upgrade_router)
    application.state.import_lock = asyncio.Lock()
    application.state.extractions = Extractions()
    application.state.devices = Logins()
    application.include_router(device_router)
    application.state.signin = SignIn()
    application.include_router(chatgpt_router)
    application.include_router(connection_router)
    # Local experience tools are usable during setup. Deep operations check configured separately.
    for local in (
        jobs_router,
        readiness_router,
        builds_router,
        variants_router,
        local_sources,
        local_digests,
        discovery_coverage_router,
        editor_router,
        experience_router,
        claims_router,
        profile_router,
        support_router,
        intake_router,
        uploads_router,
    ):
        application.include_router(local, dependencies=[Depends(get_current_user)])
    for router in (
        master_router,
        sources_router,
        digests_router,
        ops_router,
    ):
        application.include_router(router, dependencies=[Depends(configured)])

    return application


app = create_app()
