from unittest.mock import AsyncMock

import pytest
import respx

from app.db.models import CandidateProfile
from app.jobs.feeds import FEEDS
from app.jobs.sources import CATALOG, Board, Preferences, SavedSearch, source_of
from tests.conftest import _make_client_for_user


def test_catalog_is_sorted_and_unique():
    assert len(CATALOG) >= 25
    names = [b.name.casefold() for b in CATALOG]
    assert names == sorted(names)
    assert len({b.url for b in CATALOG}) == len(CATALOG)


async def test_private_source_preferences_and_safe_board_links(test_env):
    factory, owner, other, settings = test_env
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, other, settings) as second,
        respx.mock() as requests,
    ):
        url = "/api/sources"
        initial = (await client.get(url)).json()
        assert initial["catalog"] and initial["preferences"]["disabled"] == []
        prefs = {
            "disabled": ["Lever"],
            "followed_only": True,
            "followed": [
                {
                    "name": "Sample",
                    "url": "https://boards.greenhouse.io/sample/jobs/123?utm_source=test",
                },
                {
                    "name": "Euro",
                    "url": "https://boards.eu.greenhouse.io/euro/jobs/456",
                },
                {
                    "name": "EuroLever",
                    "url": "https://jobs.eu.lever.co/eurolever/abc",
                },
                {
                    "name": "Studio",
                    "url": "https://apply.workable.com/studio/j/AB12CD/",
                },
            ],
        }
        saved = await client.put(url, json=prefs)
        assert saved.status_code == 200
        result = saved.json()["preferences"]
        assert [b["url"] for b in result["followed"]] == [
            "https://job-boards.greenhouse.io/sample",
            "https://job-boards.eu.greenhouse.io/euro",
            "https://jobs.eu.lever.co/eurolever",
            "https://apply.workable.com/studio",
        ]
        assert result["followed_only"] and result["version"] == 1
        assert (await client.put(url, json=prefs)).status_code == 409
        for bad in [
            "http://jobs.lever.co/test",
            "https://jobs.lever.co.example.org/o",
            "https://jobs.lever.co@localhost/test",
            "https://jobs.ashbyhq.com/../test",
            "https://jobs.lever.co/",
        ]:
            body = result | {"followed": [{"name": "Test", "url": bad}]}
            assert (await client.put(url, json=body)).status_code == 422
        assert (
            await client.put(url, json=result | {"followed": result["followed"] * 2})
        ).status_code == 422
        assert (await client.get(url)).json()["preferences"] == result
        assert (await second.get(url)).json() == initial
        assert not requests.calls


async def test_profile_scope_and_catalog_overlap(test_env, monkeypatch):
    factory, owner, other, settings = test_env
    monkeypatch.setattr("app.api.sources.worker_status", AsyncMock(return_value="offline"))
    profile = dict(
        target_roles=["Engineer"],
        target_locations=["Ottawa"],
        hometown="Kanata",
        work_modes=["remote", "hybrid"],
        canada_remote_ok=False,
        commute_radius=25.5,
        commute_unit="km",
    )
    async with factory.begin() as db:
        db.add(
            CandidateProfile(
                user_id=owner.id, version=1, preferences_json={"work_modes": ["remote"]}
            )
        )
        db.add(
            CandidateProfile(
                user_id=owner.id, version=2, preferences_json=profile | {"notes": "private"}
            )
        )
        db.add(
            CandidateProfile(
                user_id=other.id, version=3, preferences_json={"target_roles": ["Writer"]}
            )
        )
    url = "/api/sources"
    board = CATALOG[0]
    search = SavedSearch(query="python")
    prefs = Preferences(followed=[board], searches=[search], disabled=[FEEDS[0].name])
    async with _make_client_for_user(factory, owner, settings) as client:
        saved = (await client.put(url, json=prefs.model_dump())).raise_for_status().json()
        assert saved == (await client.get(url)).json()
        assert saved["target_profile"] == profile
        assert saved["preferences"]["searches"] == [search.model_dump()]
        assert (await client.get(url + "/runs")).json()["scope"] == saved["scope"]
        targets = saved["scope"]["targets"]
        by_url = {t["url"]: t for t in targets}
        assert len(by_url) == len(targets) == len(CATALOG) + len(FEEDS) + 1
        assert by_url[board.url] == dict(
            url=board.url, name=board.name, origin="catalog", reason=None
        )
        assert by_url[FEEDS[0].url]["reason"] == "disabled"
        assert by_url[FEEDS[1].url]["reason"] == "remote_off"
        assert by_url[search.url] == dict(
            url=search.url, name=search.name, origin="search", reason="needs_key"
        )

        changed = saved["preferences"] | {"followed_only": True, "disabled": ["Google Jobs"]}
        saved = (await client.put(url, json=changed)).raise_for_status().json()
        by_url = {t["url"]: t for t in saved["scope"]["targets"]}
        assert by_url[board.url] == dict(
            url=board.url, name=board.name, origin="followed", reason=None
        )
        assert by_url[search.url]["reason"] == "disabled"
        assert by_url[FEEDS[1].url]["reason"] == "followed_only"
        assert by_url[CATALOG[1].url]["reason"] == "followed_only"


def test_tenant_boards_and_saved_search_validation():
    assert source_of("acme.wd5.myworkdayjobs.com") == "Workday"
    assert source_of("acme.recruitee.com") == "Recruitee"
    assert source_of("acme.pinpointhq.com") == "Pinpoint"
    assert source_of("jsearch.p.rapidapi.com") == "Google Jobs"
    for bad_host in [
        "wd5.myworkdayjobs.com",
        "acme.wd5.myworkdayjobs.com.evil.com",
        "a.b.recruitee.com",
        "www.recruitee.com",
        "api.pinpointhq.com",
        "pinpointhq.com",
    ]:
        assert source_of(bad_host) is None

    assert (
        Board(
            name="Nvidia",
            url="https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/Toronto/Dev_JR1?q=software+Toronto&utm_source=x",
        ).url
        == "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite?q=software+Toronto"
    )
    assert (
        Board(name="Acme", url="https://acme.recruitee.com/o/senior-dev").url
        == "https://acme.recruitee.com"
    )
    assert (
        Board(name="Pin", url="https://pin.pinpointhq.com/en/postings/123").url
        == "https://pin.pinpointhq.com"
    )
    for bad_url in [
        "https://nvidia.wd5.myworkdayjobs.com/",
        "https://nvidia.wd5.myworkdayjobs.com/External/admin/secret",
        "https://nvidia.wd5.myworkdayjobs.com/en-US/../External",
        "https://nvidia.wd5.myworkdayjobs.com:8443/External",
        "https://user:pass@nvidia.wd5.myworkdayjobs.com/External",
        "https://wd5.myworkdayjobs.com/External",
        "https://acme.myworkdayjobs.com.evil.com/External",
        "https://nvidia.wd5.myworkdayjobs.com/" + "a" * 200,
        "https://www.recruitee.com/o/test",
        "https://acme.recruitee.com/admin",
        "https://api.pinpointhq.com/postings",
        "https://pin.pinpointhq.com/other/path",
    ]:
        with pytest.raises(ValueError):
            Board(name="Bad", url=bad_url)

    # All 12 sources can be disabled without hitting the old max_length=10 cap.
    all_sources = [
        "Greenhouse",
        "Lever",
        "Ashby",
        "Workable",
        "Dayforce",
        "Workday",
        "Recruitee",
        "Pinpoint",
        "Google Jobs",
        "We Work Remotely",
        "Remotive",
        "Himalayas",
    ]
    prefs = Preferences(
        disabled=all_sources,
        searches=[SavedSearch(query="  full stack   Toronto ", country="CA")],
    )
    assert len(prefs.disabled) == 12
    assert prefs.searches[0].query == "full stack Toronto"
    assert prefs.searches[0].country == "ca"
    assert len(prefs.searches[0].url) <= 220

    with pytest.raises(ValueError):
        SavedSearch(query="C# / .NET + " * 8, country="ca")
    with pytest.raises(ValueError):
        Preferences(
            searches=[
                SavedSearch(query="python", country="ca"),
                SavedSearch(query="python", country="ca"),
            ]
        )
