"""Suggestions use local records and never change who is monitored."""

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
            {"query": "Engineer", "reason": "Adjacent role"},
            {"query": "Manager", "reason": "Target role"},
        ]
        employers = {item["name"]: item for item in data["employers"]}
        assert set(employers) == {"Pine", "Another"}
        assert employers["Pine"]["count"] == 1
        assert employers["Pine"]["url"] == board.url
        assert employers["Another"]["url"] is None
        assert data["boards"] == [b.model_dump() for b in OPTIONAL_BOARDS]
        found = await client.post("/api/sources/find", json={"company": "Geotab"})
        assert found.json()["candidates"][0]["url"] == "https://job-boards.greenhouse.io/geotab"
        assert (await client.get("/api/sources")).json() == initial
        assert not calls.calls
        updated = dict(initial["preferences"], followed=[board.model_dump()], followed_only=True)
        await client.put("/api/sources", json=updated)
        assert (await client.get(PATH)).json()["employers"] == []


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
