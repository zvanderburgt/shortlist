from sqlalchemy import func, select

from app.db.models import DiscoveryRun, Listing, ListingGap, LlmRun
from app.jobs import simulation
from app.jobs.discovery import store_board
from app.jobs.ranking import rank
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG
from tests.conftest import _make_client_for_user

URL = "/api/profile/simulate"


async def test_simulation_is_local_grouped_and_does_not_change_rankings(test_env, monkeypatch):
    factory, owner, other, cfg = test_env

    def posting(i, **fields):
        return ManualJob(
            company=f"Team {i}",
            title="Developer",
            description="Maintain services",
            url=f"{CATALOG[0].url}/jobs/{i}",
            **fields,
        )

    jobs = {
        "1": posting(1, work_mode="onsite"),
        "2": posting(2, work_mode="remote", canada_eligible=False),
        "3": posting(3, work_mode="remote", canada_eligible=True),
        "4": posting(4, work_mode="remote"),
    }
    async with factory.begin() as db:
        await store_board(db, owner.id, CATALOG[0], jobs)
        await db.flush()
        await store_board(db, owner.id, CATALOG[1], {"copy": jobs["1"]})
    async with (
        _make_client_for_user(factory, owner, cfg) as client,
        _make_client_for_user(factory, other, cfg) as stranger,
    ):
        profile = (await client.get("/api/profile")).json()
        assert (await stranger.post(URL, json={})).json()["total"] == 0
        assert (await client.post(URL, json={"changes": ["country"]})).status_code == 422
        report = (await client.post(URL, json={"changes": ["work_mode"]})).raise_for_status().json()
        assert report["total"] == 4
        assert report["before"] == {"reject": 2, "match": 1, "watch": 1}
        assert report["after"] == {"reject": 1, "match": 2, "watch": 1}
        assert report["transitions"] == {"reject_to_match": 1}
        assert report["examples"] == [
            dict(
                company="Team 1",
                title="Developer",
                previous="reject",
                current="match",
                reason="work_mode_conflict",
            )
        ]
        assert (await client.get("/api/profile")).json() == profile
        async with factory() as db:
            assert not await db.scalar(select(Listing.id).where(Listing.fit_detail.is_not(None)))
            for model in (DiscoveryRun, ListingGap, LlmRun):
                assert not await db.scalar(select(func.count()).select_from(model))
        await client.put("/api/profile", json={"preferences": {"canada_remote_ok": False}})
        preview = (await client.post(URL, json={"changes": ["work_mode"]})).json()
        assert preview["before"] == {"reject": 4}
        assert preview["after"] == report["after"]
        monkeypatch.setattr(simulation, "LIMIT", 2)
        limited = (await client.post(URL, json={})).json()
        assert limited["truncated"] and limited["total"] == 2
        await client.put("/api/profile", json={"preferences": {"work_modes": []}})
        await rank(factory, owner.id)
        items = (await client.get("/api/sources/listings?fit=filtered")).json()
        assert items["total"] == report["after"]["reject"]
        async with factory() as db:
            states = {
                row.posting["company"]: row.decision or ("reject" if row.fit == -1 else "match")
                for row in await db.scalars(select(Listing))
            }
        assert states == {
            "Team 1": "match",
            "Team 2": "reject",
            "Team 3": "match",
            "Team 4": "watch",
        }


async def test_removing_minimum_can_move_matches_and_watches_to_excluded_level(test_env):
    factory, owner, _, cfg = test_env
    jobs = {
        str(i): ManualJob(
            title="Mid-level to Senior Developer",
            company=f"Team {i}",
            description=skills,
            url=f"{CATALOG[0].url}/jobs/{i}",
        )
        for i, skills in enumerate(["SQL and Go", "SQL"])
    }
    async with factory.begin() as db:
        await store_board(db, owner.id, CATALOG[0], jobs)
    prefs = dict(
        min_seniority="senior",
        criteria=dict(
            level_bands=["mid-level to senior"],
            level_reject=["intermediate"],
            core=[dict(name=s, pattern=s) for s in ["SQL", "Go"]],
            match_min_core_hits=2,
        ),
    )
    async with _make_client_for_user(factory, owner, cfg) as client:
        (await client.put("/api/profile", json={"preferences": prefs})).raise_for_status()
        report = (await client.post(URL, json={"changes": ["seniority"]})).raise_for_status().json()
    assert report["before"] == {"match": 1, "watch": 1}
    assert report["after"] == {"reject": 2}
    assert report["transitions"] == {"match_to_reject": 1, "watch_to_reject": 1}
    assert {
        item["company"]: (item["previous"], item["current"], item["reason"])
        for item in report["examples"]
    } == {
        "Team 0": ("match", "reject", "level_excluded"),
        "Team 1": ("watch", "reject", "level_excluded"),
    }


async def test_combined_changes_preserve_explicit_exclusions(test_env):
    factory, owner, _, cfg = test_env
    async with factory.begin() as db:
        await store_board(
            db,
            owner.id,
            CATALOG[0],
            {
                str(i): ManualJob(
                    title=title,
                    company="Company",
                    description="SQL and Go",
                    location="Montreal, QC",
                    work_mode="onsite",
                    seniority="senior",
                    salary_max=60000,
                    salary_period="year",
                    salary_currency="CAD",
                    url=f"{CATALOG[0].url}/jobs/{i}",
                )
                for i, title in enumerate(["Specialist", "Manager"])
            },
        )
    async with _make_client_for_user(factory, owner, cfg) as client:
        prefs = dict(
            max_seniority="junior",
            min_salary_cad=80000,
            target_locations=["Toronto, ON"],
            criteria=dict(
                title_include=["Developer"],
                title_exclude=["Manager"],
                core=[dict(name=s, pattern=s) for s in ["SQL", "Go"]],
                match_min_core_hits=2,
                allow_cities=["Toronto, ON"],
            ),
        )
        (await client.put("/api/profile", json={"preferences": prefs})).raise_for_status()
        changes = ["location", "salary", "seniority", "work_mode"]
        assert (await client.post(URL, json={"changes": changes})).json()["after"] == {"reject": 2}
        report = (await client.post(URL, json={"changes": [*changes, "titles"]})).json()
        assert report["after"] == {"reject": 1, "match": 1}
        assert report["examples"][0]["title"] == "Specialist"
