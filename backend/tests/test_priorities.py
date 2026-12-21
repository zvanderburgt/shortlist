from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select

from app.db.models import Listing, LlmRun
from app.jobs import digest, mail, ranking
from app.jobs.discovery import store_board
from app.jobs.schemas import ExtractedJob, ManualJob
from app.jobs.sources import CATALOG
from app.resume.schemas import CandidateProfileUpdateRequest
from tests.conftest import _make_client_for_user

SAVE = "/api/sources/priorities"
LIST = "/api/sources/listings"


def test_inferred_remote_ignores_commute_only_for_personalized_factors():
    profile = CandidateProfileUpdateRequest(
        preferences=dict(hometown="Toronto, ON", commute_radius=30, commute_unit="km")
    )
    ctx = ranking.RankingContext(profile.preferences, [], set(), profile, 1, "", "", [])
    today = datetime.now(UTC).date()
    extracted = ExtractedJob(required_skills=["SQL"], preferred_skills=[], role_family=None)
    for mode in (None, "remote"):
        posting = ManualJob(
            title="Developer",
            company="Example",
            description="Fully remote across Canada. SQL required.",
            location="Vancouver, BC",
            work_mode=mode,
            canada_eligible=True,
        ).model_dump()
        detail = ranking.estimate(posting, ctx, today)
        assert not detail["filters"] and not detail["clarification"]
        assert detail["factors"]["remote"] == detail["factors"]["location"] == 100
        assert detail["points"]["location"] == (12 if mode else 0)

        candidate = ranking.Candidate(uuid4(), "", {"fit_detail": {}}, [])
        ranking.apply_fast(candidate, posting, {}, extracted, ctx, today)
        fast = candidate.values["fit_detail"]
        assert not fast["filters"] and not fast["clarification"]
        assert fast["factors"]["remote"] == fast["factors"]["location"] == 100
        assert (fast["assessment"]["commute"] is None) == (mode == "remote")


async def test_weight_change_reorders_across_pages_and_digest_without_rescoring(test_env):
    factory, owner, other, cfg = test_env
    board = CATALOG[0]
    jobs = {
        str(i): ManualJob(
            title=f"Software Developer {i}",
            company="Example",
            description="Python",
            location="Canada",
            work_mode=None if i == 10 else "hybrid",
            url=f"{board.url}/jobs/{i}",
        )
        for i in range(12)
    }
    async with factory.begin() as db:
        await store_board(db, owner.id, board, jobs)
        await db.flush()
        virtual = await db.scalar(select(Listing).where(Listing.external_id == "10"))
        virtual.source_metadata = {"virtual": True, "countries": ["CA"]}
    await ranking.rank(factory, owner.id)
    async with factory.begin() as db:
        for row in await db.scalars(select(Listing)):
            i = int(row.external_id)
            row.fit = 60 if i == 10 else (-1 if i == 11 else 90)
            row.fit_detail = {
                **row.fit_detail,
                "mode": "fast",
                "assessment": {"qualification": row.fit, "preference_fit": 90},
            }

    async with (
        _make_client_for_user(factory, owner, cfg) as client,
        _make_client_for_user(factory, other, cfg) as second,
    ):

        async def results(**params):
            return (await client.get(LIST, params=params)).raise_for_status().json()["items"]

        legacy = await results()
        assert len(legacy) == 10
        assert all(r["fit"] == 90 for r in legacy)
        for invalid in (
            {"preset": "nope"},
            {"preset": "custom", "weights": {"growth": 0}},
            {"preset": "custom", "weights": {"remote": -1}},
            {"preset": "custom", "weights": {"fake": 90}},
            {"preset": "remote", "weights": {"fit": 100}},
        ):
            assert (await client.put(SAVE, json=invalid)).status_code == 422
        (await client.put(SAVE, json={"preset": "remote"})).raise_for_status()
        assert (await second.get(LIST)).json()["priorities"]["preset"] == "legacy"
        first = (await results())[0]
        assert first["fit"] == 60
        assert first["scores"]["desirability"] > 80
        assert (await results(sort="qualification"))[0]["fit"] == 90
        assert (await results(sort="desirability"))[0]["fit"] == 60
        assert (await results(min_fit=70))[0]["fit"] == 90
        assert (await results(fit="filtered"))[0]["scores"] is None

        async with factory() as db:
            now = datetime.now(UTC)
            report = await digest.summary(
                db, owner.id, mail.Preferences(min_fit=50), now - timedelta(days=1), now
            )
            assert report["top"][0]["title"] == "Software Developer 10"
            assert not await db.scalar(select(LlmRun))

        (
            await client.put(SAVE, json={"preset": "custom", "weights": {"fit": 1}})
        ).raise_for_status()
        assert (await results(sort="desirability"))[0]["scores"] == {
            "priority": 90,
            "desirability": None,
        }
        (await client.put(SAVE, json={"preset": "legacy"})).raise_for_status()
        assert await results() == legacy


async def test_local_factors_tiers_and_legacy_fallback(test_env):
    factory, owner, _, cfg = test_env
    board = CATALOG[0]
    async with _make_client_for_user(factory, owner, cfg) as client:
        (
            await client.put(
                "/api/profile",
                json={
                    "preferences": {"target_roles": ["Developer"], "target_salary_min_cad": 100000},
                    "expanded_roles": {"adjacent": ["Backend Engineer"]},
                },
            )
        ).raise_for_status()
        async with factory.begin() as db:
            await store_board(
                db,
                owner.id,
                board,
                {
                    str(i): ManualJob(
                        title=title,
                        company="Example",
                        description="Build software",
                        location="Canada",
                        work_mode="remote",
                        url=f"{board.url}/jobs/{i}",
                        salary_min=110000,
                        salary_currency="CAD" if i else "USD",
                        salary_period="year",
                    )
                    for i, title in enumerate(["Developer", "Backend Engineer", "New", "Old"])
                },
            )
        await ranking.rank(factory, owner.id)
        async with factory.begin() as db:
            for row in await db.scalars(select(Listing)):
                if row.external_id == "1":
                    row.fit = 75
                    row.fit_detail = {
                        **row.fit_detail,
                        "mode": "opportunity",
                        "opportunity": {"tier": "good"},
                    }
                if row.external_id == "2":
                    row.fit = None
                    row.fit_detail = {"mode": "pending"}
                if row.external_id == "3":
                    row.fit = 60
                    row.fit_detail = {
                        "mode": "provisional",
                        "points": {"role": 45},
                        "rules": 70,
                        "lowered_for": "title",
                    }
        (await client.put(SAVE, json={"preset": "growth"})).raise_for_status()
        items = (await client.get(LIST)).raise_for_status().json()["items"]
        first = items[0]
        assert first["posting"]["title"] == "Backend Engineer"
        assert first["fit_detail"]["factors"]["growth"] == 100
        assert first["fit_detail"]["factors"]["pay"] == 100
        assert first["fit_detail"]["opportunity"]["tier"] == "good"
        assert items[-1]["scores"] is None
        (
            await client.put(SAVE, json={"preset": "custom", "weights": {"remote": 50, "fit": 50}})
        ).raise_for_status()
        items = (await client.get(LIST)).raise_for_status().json()["items"]
        old = next(item for item in items if item["posting"]["title"] == "Old")
        assert old["scores"] == {"priority": 75, "desirability": 100}
        dev = next(item for item in items if item["posting"]["title"] == "Developer")
        assert dev["fit_detail"]["factors"]["pay"] is None
