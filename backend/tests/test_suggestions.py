"""Suggestions use local records and never change who is monitored."""

import pytest
import respx
from sqlalchemy import select

from app.db.models import Listing, ListingReview
from app.jobs.discovery import selected, store_board
from app.jobs.feeds import FEEDS
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG, OPTIONAL_BOARDS, Board, Preferences, SavedSearch
from tests.conftest import _make_client_for_user

PATH = "/api/sources/suggestions"


async def test_local_suggestions_are_scoped_grouped_and_opt_in(test_env):
    factory, owner, other, settings = test_env
    searches = [SavedSearch(query="Developer"), SavedSearch(query="Engineering")]
    board = Board(name="Pine", url="https://jobs.lever.co/pine")
    job = ManualJob(
        title="Developer",
        company="Pine",
        description="private job description",
        url=board.url + "/jobs/123?tracking=private",
    )
    async with factory.begin() as db:
        for search in searches:
            await store_board(db, owner.id, search, {"pine": job})
            await db.flush()
        await store_board(
            db,
            other.id,
            FEEDS[0],
            {"other": job.model_copy(update={"company": "Private employer"})},
        )
        await store_board(
            db,
            owner.id,
            FEEDS[0],
            {
                "1": ManualJob(
                    company="Another",
                    title="Writer",
                    url="https://weworkremotely.com/remote-jobs/another",
                    description="Write manuals",
                )
            },
        )
    prefs = Preferences(searches=searches)
    assert not set(b.url for b in OPTIONAL_BOARDS).intersection(b.url for b in selected(prefs))
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as calls:
        initial = (
            (await client.put("/api/sources", json=prefs.model_dump())).raise_for_status().json()
        )
        await client.put(
            "/api/profile",
            json={
                "preferences": {"target_roles": ["developer", "Manager"]},
                "expanded_roles": {"adjacent": ["Engineer", "engineer", "a" * 110, 42]},
            },
        )
        response = (await client.get(PATH)).raise_for_status()
        data = response.json()
        assert "private" not in response.text.lower()
        assert data["searches"] == [
            {"query": "Manager", "reason": "Target role"},
            {"query": "Engineer", "reason": "Adjacent role"},
        ]
        employers = {item["name"]: item for item in data["employers"]}
        assert set(employers) == {"Pine", "Another"}
        assert employers["Pine"]["count"] == 1
        assert employers["Pine"]["url"] == board.url
        assert employers["Another"]["url"] is None
        assert data["boards"] == [b.model_dump() for b in OPTIONAL_BOARDS]
        found = await client.post("/api/sources/find", json={"company": "Geotab"})
        assert found.json()["candidates"][0]["url"] == "https://job-boards.greenhouse.io/geotab"
        assert (await client.get("/api/sources")).json()["preferences"] == initial["preferences"]
        assert not calls.calls
        updated = dict(initial["preferences"], followed=[board.model_dump()], followed_only=True)
        await client.put("/api/sources", json=updated)
        assert (await client.get(PATH)).json()["employers"] == []


async def test_search_drafts_use_profile_context_without_saving_or_calling_jsearch(test_env):
    factory, owner, _, settings = test_env
    prefs = Preferences(searches=[SavedSearch(query="writer hybrid Ottawa")])
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as calls:
        (await client.put("/api/sources", json=prefs.model_dump())).raise_for_status()
        for context, suffix in [
            (
                {"work_modes": ["hybrid"], "target_locations": ["Remote Canada", "Ottawa"]},
                "hybrid Ottawa",
            ),
            ({"work_modes": ["remote"], "target_locations": ["Remote Canada"]}, "Remote Canada"),
            ({"work_modes": ["onsite"], "hometown": "Toronto"}, "onsite Toronto"),
        ]:
            profile = {
                "preferences": {"target_roles": ["Editor", "Writer"], **context},
                "expanded_roles": {"adjacent": ["EDITOR", "Reporter"]},
            }
            (await client.put("/api/profile", json=profile)).raise_for_status()
            drafts = (await client.get(PATH)).raise_for_status().json()["searches"]
            assert drafts[0] == {"query": f"Editor {suffix}", "reason": "Target role"}
            assert drafts[-1] == {"query": f"Reporter {suffix}", "reason": "Adjacent role"}
            assert len(drafts) == (2 if suffix == "hybrid Ottawa" else 3)
        assert not calls.calls
        assert (await client.get("/api/sources")).json()["preferences"]["searches"] == [
            prefs.searches[0].model_dump()
        ]


async def test_followed_only_search_suggests_inactive_boards_without_queries(test_env):
    factory, owner, _, settings = test_env
    search = SavedSearch(query="Developer")
    links = {
        "Pine": "https://boards.greenhouse.io/embed/job_board?tracking=private&for=pine",
        "Birch": "https://boards.greenhouse.io/embed/job_app?for=birch&token=12345",
        "Another name": "https://boards.greenhouse.io/embed/job_app?for=affirm&token=42",
        "Oak": "https://oak.wd1.myworkdayjobs.com/External/job/123?q=private",
        "1Password": "https://example.org/1",
        "Affirm": "https://example.org/2",
        "Hugging Face": "https://example.org/3",
    }
    async with factory.begin() as db:
        await store_board(
            db,
            owner.id,
            search,
            {
                name: ManualJob(company=name, title="Developer", description="Build apps", url=url)
                for name, url in links.items()
            },
        )
    prefs = Preferences(
        searches=[search],
        followed_only=True,
        followed=[Board(name="Custom label", url="https://boards.greenhouse.io/affirm")],
        disabled=["Workable"],
    )
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as calls:
        (await client.put("/api/sources", json=prefs.model_dump())).raise_for_status()
        result = (await client.get(PATH)).raise_for_status().json()
        assert {item["name"]: item["url"] for item in result["employers"]} == {
            "Pine": "https://job-boards.greenhouse.io/pine",
            "Birch": "https://job-boards.greenhouse.io/birch",
            "Oak": "https://oak.wd1.myworkdayjobs.com/External",
            "1Password": "https://jobs.ashbyhq.com/1password",
        }
        assert not calls.calls


@pytest.mark.parametrize("ats_first", [True, False])
async def test_mixed_links_do_not_bypass_followed_or_disabled_boards(test_env, ats_first):
    factory, owner, _, settings = test_env
    followed = Board(name="Custom label", url="https://jobs.lever.co/pine")
    jobs = {}
    for name, url in [
        ("Pine", followed.url + "/jobs/1"),
        ("Oak", "https://boards.greenhouse.io/oak/jobs/1"),
        ("Birch", "https://boards.greenhouse.io/embed/job_app?token=12345"),
    ]:
        for kind, link in [("ats", url), ("generic", f"https://example.org/{name}")]:
            jobs[f"{kind}-{name}"] = ManualJob(
                company=name, title="Developer", description="Build apps", url=link
            )
    async with factory.begin() as db:
        await store_board(db, owner.id, FEEDS[0], jobs)
        await db.flush()
        for row in await db.scalars(select(Listing)):
            row.fit = 90 if row.external_id.startswith("ats") == ats_first else 80
    prefs = Preferences(followed=[followed], disabled=["Greenhouse"])
    async with _make_client_for_user(factory, owner, settings) as client:
        (await client.put("/api/sources", json=prefs.model_dump())).raise_for_status()
        assert not (await client.get(PATH)).raise_for_status().json()["employers"]


async def test_suggestions_omit_disabled_followed_expired_and_dismissed(test_env):
    factory, owner, _, settings = test_env
    async with factory.begin() as db:
        jobs = {
            label: ManualJob(
                title="Support",
                company=label,
                description="Help with installations",
                url="https://remotive.com/remote-jobs/" + label,
            )
            for label in [
                "expired",
                "dismissed",
                "blocked",
                "rejected",
                "eligible",
                CATALOG[0].name,
            ]
        }
        await store_board(db, owner.id, FEEDS[1], jobs)
        await db.flush()
        for row in await db.scalars(select(Listing)):
            if row.external_id == "expired":
                row.misses = 3
            elif row.external_id == "dismissed":
                db.add(ListingReview(user_id=owner.id, group_id=row.group_id, state="dismissed"))
            elif row.external_id == "rejected":
                row.fit = -1
    async with _make_client_for_user(factory, owner, settings) as client:
        await client.put(
            "/api/profile",
            json={"preferences": {"target_roles": ["Support"], "blocked_companies": ["Blocked"]}},
        )
        prefs = Preferences(disabled=["Google Jobs", "Greenhouse"])
        (await client.put("/api/sources", json=prefs.model_dump())).raise_for_status()
        result = (await client.get(PATH)).raise_for_status().json()
        assert not result["searches"] and not result["boards"]
        assert [item["name"] for item in result["employers"]] == ["eligible"]
