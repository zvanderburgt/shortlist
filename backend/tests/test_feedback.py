from datetime import UTC, datetime
from uuid import uuid4

import respx

from app.db.models import Job, ListingReview
from tests.conftest import _make_client_for_user
from tests.test_jobs import BASE, POST, completion

REPORT = "/api/jobs/feedback"


async def test_explicit_history_independent_of_archive_and_feedback(test_env):
    factory, alice, bob, settings = test_env
    async with (
        _make_client_for_user(factory, alice, settings) as client,
        _make_client_for_user(factory, bob, settings) as other,
        respx.mock() as router,
    ):
        probe = router.post(f"{settings.llm_base_url}/chat/completions").mock(
            return_value=completion()
        )
        job = (await client.post(POST, json=BASE)).raise_for_status().json()
        assert job["outcomes"] == {}
        path = "/api/jobs/" + job["id"]
        timeline = path + "/outcomes"
        await client.put(path + "/application", json={"state": "completed"})
        assert not (await client.get(REPORT)).json()["totals"]
        dates = {"applied": "2025-02-01", "interview": "2025-02-10", "rejected": "2025-02-15"}
        update = {"original": {}, "outcomes": dates}
        assert (await other.put(timeline, json=update)).status_code == 404
        for invalid in (
            {"applied": "2999-01-01"},
            {"hired": "2025-02-01"},
            dates | {"offer": "2025-02-07"},
            dates | {"withdrawn": "2025-02-15"},
        ):
            response = await client.put(timeline, json={"original": {}, "outcomes": invalid})
            assert response.status_code == 422
        saved = (await client.put(timeline, json=update)).raise_for_status().json()
        assert saved["outcomes"] == dates and saved["application_state"] == "completed"
        assert saved["score"] == job["score"]
        assert (await client.get(REPORT)).json()["totals"] == {"applied": 1, "progressed": 1}
        assert not (await other.get(REPORT)).json()["totals"]
        feedback = {"reason": "skills", "note": "private", "lower": None}
        result = await client.put(
            path + "/application", json={"state": "dismissed", "dismissal": feedback}
        )
        assert result.json()["dismissal"] == feedback
        assert "private" not in (await client.get(REPORT)).text
        reopened = await client.put(path + "/application", json={"state": "in_progress"})
        assert reopened.json()["outcomes"] == dates
        revised = {"interview": "2025-02-14"}
        (
            await client.put(timeline, json={"original": dates, "outcomes": revised})
        ).raise_for_status()
        assert not (await client.get(REPORT)).json()["totals"]
        stale = await client.put(timeline, json={"original": dates, "outcomes": {}})
        assert stale.status_code == 409 and "reload" in stale.json()["detail"]
        assert (await client.put(timeline, json=update)).status_code == 409
        assert (await client.put(timeline, json={"outcomes": {}})).status_code == 422
        assert (await client.get(path)).json()["outcomes"] == revised
        (await client.put(timeline, json={"original": revised, "outcomes": {}})).raise_for_status()
        assert (await client.get("/api/jobs")).json()[0]["outcomes"] == {}
        assert probe.call_count == 1


async def test_outcomes_use_local_calendar_day(test_env, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2025, 1, 1, 10, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr("app.jobs.schemas.datetime", Clock)
    factory, owner, _, settings = test_env
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as router:
        router.post(f"{settings.llm_base_url}/chat/completions").mock(return_value=completion())
        job = (await client.post(POST, json=BASE)).raise_for_status().json()
        timeline = f"/api/jobs/{job['id']}/outcomes"
        update = {"original": {}, "outcomes": {"applied": "2025-01-02"}}
        assert (await client.put(timeline, json=update)).status_code == 422  # UTC fallback
        for timezone, day in (
            ("Pacific/Kiritimati", "2025-01-03"),
            ("Pacific/Pago_Pago", "2025-01-01"),
            ("Not/AZone", "2024-12-30"),
        ):
            invalid = {"original": {}, "outcomes": {"applied": day}, "timezone": timezone}
            assert (await client.put(timeline, json=invalid)).status_code == 422
        result = await client.put(timeline, json=update | {"timezone": "Pacific/Kiritimati"})
        assert result.raise_for_status().json()["outcomes"] == update["outcomes"]


async def test_comparisons_need_two_populated_groups_and_recurring_dismissals(test_env):
    factory, alice, bob, settings = test_env
    day = "2025-02-01"

    def application(mode, stage=None):
        return Job(
            user_id=alice.id,
            canonical_url_hash=uuid4().hex,
            title="Engineer",
            company="Example",
            normalized_company="example",
            work_mode=mode,
            description_plain="Test",
            extracted_json={},
            outcomes={"applied": day, **({stage: day} if stage else {})},
        )

    def dismissed(user):
        return ListingReview(
            user_id=user.id,
            group_id=uuid4(),
            state="dismissed",
            dismissal={"reason": "commute", "note": "private"},
        )

    async with factory.begin() as db:
        db.add_all([application("remote", "screen") for _ in range(5)])
        db.add_all([application("hybrid", "rejected") for _ in range(4)])
        db.add_all([application("hybrid"), application("hybrid", "withdrawn")])
        db.add_all([dismissed(alice), dismissed(alice), dismissed(bob)])
    async with _make_client_for_user(factory, alice, settings) as client:
        report = (await client.get(REPORT)).raise_for_status().json()
        assert not report["cohorts"] and not report["recurring"]
        assert report["totals"]["pending"] == report["totals"]["withdrawn"] == 1
        async with factory.begin() as db:
            db.add_all([application("hybrid", "offer"), dismissed(alice)])
        report = (await client.get(REPORT)).raise_for_status().json()
        assert report["cohorts"] == [
            {"mode": "remote", "known": 5, "progressed": 5},
            {"mode": "hybrid", "known": 5, "progressed": 1},
        ]
        assert report["recurring"] == [{"reason": "commute", "count": 3}]


async def test_qualification_uses_one_intake_per_application(test_env):
    from app.db.models import JobScore

    factory, owner, _, settings = test_env
    async with factory.begin() as db:
        for i in range(11):
            job = Job(
                id=uuid4(),
                user_id=owner.id,
                canonical_url_hash=uuid4().hex,
                title="Engineer",
                company="Example",
                normalized_company="example",
                description_plain="Test",
                extracted_json={},
                outcomes={"applied": "2025-01-05", "screen" if i < 5 else "rejected": "2025-01-20"},
            )
            db.add(job)
            for version in (1, 2):
                coverage = None if i == 10 else (80 if i < 5 else 0)
                db.add(
                    JobScore(
                        user_id=owner.id,
                        job=job,
                        profile_version=version,
                        passed_hard_rules=True,
                        scored_at=datetime(2025, 1, version, tzinfo=UTC),
                        breakdown_json={"qualification": coverage if version == 1 else 95},
                    )
                )
    async with _make_client_for_user(factory, owner, settings) as client:
        report = (await client.get(REPORT)).raise_for_status().json()
        assert report["totals"]["applied"] == 11
        jobs = (await client.get("/api/jobs")).raise_for_status().json()
        assert len(jobs) == 11
        path = f"/api/jobs/{jobs[0]['id']}"
        result = await client.put(
            path + "/outcomes",
            json={"original": jobs[0]["outcomes"], "outcomes": {"applied": "2025-01-05"}},
        )
        assert result.raise_for_status().json()["score"]["profile_version"] == 1
        assert (await client.get(path)).json()["outcomes"] == {"applied": "2025-01-05"}
        assert report["qualification"] == {
            "progressed": {"count": 5, "mean": 80},
            "rejected": {"count": 5, "mean": 0},
        }
