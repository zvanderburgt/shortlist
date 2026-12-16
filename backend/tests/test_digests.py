from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

from sqlalchemy import select

from app.db.models import DailyDigest, DiscoveryRun, Listing, ListingReview, ProfileClaim, User
from app.jobs import digest, mail
from app.jobs.discovery import store_board
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG
from tests.conftest import _make_client_for_user

API = "/api/digests"
PATH = API + "/settings"
ACCOUNT = dict(
    provider="resend",
    host="smtp.resend.com",
    port=587,
    username="resend",
    sender="from@example.com",
    recipient="to@example.com",
)


async def test_account_test_email_and_history(test_env, tmp_path, monkeypatch):
    factory, owner, other, cfg = test_env
    cfg.provider_key_dir = tmp_path
    secret = "synthetic-password"
    send = Mock(return_value=("sent", None))
    monkeypatch.setattr(mail, "send", send)
    async with (
        _make_client_for_user(factory, owner, cfg) as client,
        _make_client_for_user(factory, other, cfg) as second,
    ):
        assert not (await client.get(PATH)).json()["enabled"]
        for invalid in (
            {"enabled": True},
            {"timezone": "invalid"},
            {"at": "24:01"},
            {"limit": 11},
            {"mail": {**ACCOUNT, "host": "invalid"}},
        ):
            response = await client.put(PATH, json=dict(**invalid, password=secret))
            assert response.status_code == 422 and secret not in response.text
        response = await client.put(PATH, json=dict(mail=ACCOUNT, password=secret))
        assert response.is_success and secret not in response.text
        assert (await client.put(PATH, json={})).status_code == 409
        assert not (await second.get(PATH)).json()["mail"]
        async with factory() as db:
            user = await db.get(User, owner.id)
            assert secret not in user.smtp_secret and ACCOUNT["sender"] not in user.smtp_secret
            assert mail.unseal(cfg, user)[1] == secret
        changed = {**ACCOUNT, "provider": "smtp", "host": "example.com"}
        assert (await client.put(PATH, json=dict(version=1, mail=changed))).status_code == 422
        assert (
            await client.put(PATH, json=dict(version=1, mail=ACCOUNT, enabled=False))
        ).is_success
        send.assert_not_called()
        assert (await client.post(API + "/test")).json()["status"] == "sent"
        assert (await client.post(API + "/test")).status_code == 409
        assert (await second.get(API + "/history")).json() == []
        assert (await client.get(API + "/history")).json()[0]["attempts"] == 1
        assert send.call_count == 1 and send.call_args.args[1] == secret
        assert send.call_args.args[2]["Subject"] == "Shortlist test email"
        assert (await client.put(PATH, json=dict(version=2))).json()["mail"] is None
        assert (await client.post(API + "/test")).status_code == 422


async def test_report_window_duplicates_errors_and_ownership(test_env):
    factory, owner, other, cfg = test_env
    board = CATALOG[0]
    async with factory.begin() as db:
        db.add(
            ProfileClaim(
                user_id=owner.id,
                category="skill",
                employer_or_context="Hospital",
                claim_text="Patient care",
                verified_by_user=True,
            )
        )
        await store_board(
            db,
            owner.id,
            board,
            {
                str(i): ManualJob(
                    title=f"Nurse {i}",
                    company="Pine",
                    description="Patient care",
                    url=board.url + f"/jobs/{i}",
                )
                for i in range(6)
            },
        )
        await db.flush()
        rows = list(await db.scalars(select(Listing)))
        for row in rows:
            row.fit = 70
            row.fit_detail = {"matched": ["care", "removed"]}
        rows[1].group_id = rows[0].group_id
        rows[2].misses = 3
        rows[3].fit = 49
        rows[4].first_seen_at = datetime.now(UTC) - timedelta(days=4)
        db.add(ListingReview(user_id=owner.id, group_id=rows[5].group_id, state="saved"))
        now = datetime.now(UTC)
        run = DiscoveryRun(user_id=owner.id, trigger="manual", queued_at=now, status="running")
        db.add(run)
        user = await db.get(User, owner.id)
        user.next_digest_at = now - timedelta(minutes=1)
        await db.flush()
        await digest.prepare(db, user, now)
        assert user.next_digest_at < now
        run.finished_at = now
        run.status = "completed"
        run.report = {
            "seen": 6,
            "results": [{"company": "Pine", "error": "offline"}],
            "ranking": {"fallback": "budget"},
        }
    ctx = {"factory": factory, "redis": AsyncMock()}
    await digest.dispatch_digests(ctx)
    await digest.dispatch_digests(ctx)
    ctx["redis"].enqueue_job.assert_not_called()
    async with (
        _make_client_for_user(factory, owner, cfg) as client,
        _make_client_for_user(factory, other, cfg) as second,
    ):
        report = (await client.get(API)).json()["latest"]
        assert report["matches"] == 1 and report["new"] == 4
        assert report["fetched"] == 6 and "terms" not in report["top"][0]
        assert report["warnings"] == ["Pine · offline", "budget_cap_reached"]
        assert (await client.get(API + "/history")).json()[0]["status"] == "in_app"
        assert (await second.get(API)).json()["preview"]["matches"] == 0
        await client.put(PATH, json={"personalized": True})
        data = (await client.get(API)).json()
        assert data["preview"]["top"][0]["terms"] == ["care"]
        assert data["latest"] == report


async def test_queue_retry_unknown_and_cancel(test_env, tmp_path, monkeypatch):
    factory, owner, _, cfg = test_env
    cfg.provider_key_dir = tmp_path
    ctx = {"factory": factory, "settings": cfg, "redis": AsyncMock()}
    send = Mock(side_effect=[("retry", "connection"), ("unknown", "interrupted")])
    monkeypatch.setattr(mail, "send", send)
    async with factory.begin() as db:
        user = await db.get(User, owner.id)
        user.smtp_secret = mail.seal(cfg, user.id, mail.Mail(**ACCOUNT), "secret")
        user.digest_preferences = {"enabled": True}
        user.next_digest_at = datetime.now(UTC) - timedelta(days=2)
    await digest.dispatch_digests(ctx)
    ctx["redis"].enqueue_job.assert_not_called()
    async with factory.begin() as db:
        first = await db.scalar(select(DailyDigest))
        assert first.status == "empty"
        first.digest_date = "2001-01-01"
        user = await db.get(User, owner.id)
        user.digest_preferences = {"enabled": True, "empty": True}
        user.next_digest_at = datetime.now(UTC) - timedelta(minutes=1)
    await digest.dispatch_digests(ctx)
    _, uid = ctx["redis"].enqueue_job.call_args.args
    await digest.deliver_digest(ctx, uid)
    await digest.deliver_digest(ctx, uid)
    async with factory.begin() as db:
        row = await db.scalar(select(DailyDigest).where(DailyDigest.status == "retry"))
        assert row.attempts == 1 and send.call_count == 1
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
    await digest.deliver_digest(ctx, uid)
    await digest.deliver_digest(ctx, uid)
    assert send.call_count == 2
    async with factory.begin() as db:
        row = await db.scalar(select(DailyDigest).where(DailyDigest.status == "unknown"))
        assert row.next_attempt_at is None
        row.status = "queued"
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        user = await db.get(User, owner.id)
        user.digest_preferences = {"enabled": False, "version": 1}
    await digest.deliver_digest(ctx, uid)
    async with factory() as db:
        assert await db.scalar(select(DailyDigest).where(DailyDigest.status == "cancelled"))
    assert send.call_count == 2


def test_tls_required_and_submission_ambiguity(monkeypatch):
    smtp = Mock()
    monkeypatch.setattr(mail.smtplib, "SMTP", smtp)
    client = smtp.return_value
    client.starttls.side_effect = mail.smtplib.SMTPNotSupportedError()
    account = mail.Mail(**ACCOUNT)
    msg = mail.message(account, DailyDigest(digest_date=None))
    assert mail.send(account, "secret", msg) == ("failed", "tls")
    client.login.assert_not_called()
    client.starttls.side_effect = None
    client.send_message.side_effect = TimeoutError()
    assert mail.send(account, "secret", msg) == ("unknown", "interrupted")
    assert client.starttls.call_args.kwargs["context"].check_hostname
