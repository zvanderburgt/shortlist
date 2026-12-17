"""Private daily reports and saved SMTP configuration."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db_session_factory
from app.auth.deps import get_current_user
from app.config import Settings, get_settings
from app.db.models import DailyDigest, User
from app.db.session import get_db
from app.jobs import digest, mail

router = APIRouter(prefix="/api/digests", tags=["digests"])
local_router = APIRouter(prefix="/api/digests", tags=["digests"])


def history(owner):
    return (
        select(DailyDigest)
        .where(DailyDigest.user_id == owner)
        .order_by(DailyDigest.created_at.desc())
    )


def delivery(row):
    return dict(
        date=row.digest_date,
        created_at=row.created_at,
        status=row.status,
        error=row.error,
        attempts=row.attempts,
        retry_at=row.next_attempt_at if row.status == "retry" else None,
    )


@local_router.get("")
async def dashboard(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner = await db.get(User, user.id)
    prefs = mail.Preferences.model_validate(owner.digest_preferences or {})
    latest = await db.scalar(history(owner.id).where(DailyDigest.digest_date.is_not(None)).limit(1))
    now = datetime.now(UTC)
    return dict(
        next_at=owner.next_digest_at or prefs.schedule().next_after(now),
        latest=latest.report if latest else None,
        preview=await digest.summary(db, owner.id, prefs, now - timedelta(days=1), now),
    )


@local_router.get("/history")
async def deliveries(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return [delivery(row) for row in await db.scalars(history(user.id).limit(20))]


def config(owner, settings):
    prefs = mail.Preferences.model_validate(owner.digest_preferences or {})
    server = None
    if owner.smtp_secret:
        try:
            server, _ = mail.unseal(settings, owner)
        except Exception:
            return dict(**prefs.model_dump(), mail=None, unreadable=True)
    return dict(**prefs.model_dump(), mail=server, unreadable=False)


@router.get("/settings")
async def read(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    return config(await db.get(User, user.id), settings)


@router.put("/settings")
async def save(
    body: dict,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    # FastAPI's default validation response can echo the entire input, including the password.
    try:
        update = mail.Update.model_validate(body)
    except ValidationError as exc:
        errors = [
            {"loc": ["body", *e["loc"]], "msg": e["msg"]} for e in exc.errors(include_input=False)
        ]
        raise HTTPException(422, errors) from None
    owner = await db.get(User, user.id, with_for_update=True, populate_existing=True)
    current = mail.Preferences.model_validate(owner.digest_preferences or {})
    if update.version != current.version:
        raise HTTPException(409, "Settings changed. Reload before saving.")
    prefs = mail.Preferences(
        **update.model_dump(exclude={"mail", "password", "version"}), version=current.version + 1
    )
    if update.mail:
        password = update.password.get_secret_value()
        if not password:
            try:
                old, password = mail.unseal(settings, owner)
                if old.account() != update.mail.account():
                    raise ValueError()
            except Exception:
                raise HTTPException(422, "Enter a password or API key for this account.") from None
        if not password.isascii() or not password.isprintable() or len(password) > 1024:
            raise HTTPException(422, "Use an ASCII app password or API key up to 1024 characters.")
        owner.smtp_secret = mail.seal(settings, owner.id, update.mail, password)
    else:
        owner.smtp_secret = None
    if not owner.next_digest_at or prefs.schedule() != current.schedule():
        owner.next_digest_at = prefs.schedule().next_after(datetime.now(UTC))
    owner.digest_preferences = prefs.model_dump()
    result = config(owner, settings)
    await db.commit()
    return result


@router.post("/test")
async def test_email(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
    factory=Depends(get_db_session_factory),
):
    owner = await db.get(User, user.id, with_for_update=True, populate_existing=True)
    if not owner.smtp_secret:
        raise HTTPException(422, "Save an email account first.")
    now = datetime.now(UTC)
    if await db.scalar(
        history(owner.id)
        .where(
            DailyDigest.digest_date.is_(None), DailyDigest.created_at > now - timedelta(minutes=1)
        )
        .limit(1)
    ):
        raise HTTPException(409, "Wait a minute before sending another test.")
    row = DailyDigest(
        user_id=owner.id,
        created_at=now,
        status="queued",
        next_attempt_at=now,
        version=owner.digest_preferences["version"],
    )
    db.add(row)
    await db.flush()
    uid = row.id
    await db.commit()
    await digest.deliver_digest({"factory": factory, "settings": settings}, str(uid))
    return delivery(await db.get(DailyDigest, uid, populate_existing=True))
