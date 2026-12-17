import respx

from app.jobs.sources import CATALOG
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
