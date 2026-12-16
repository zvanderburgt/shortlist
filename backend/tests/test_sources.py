import respx

from tests.conftest import _make_client_for_user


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
                }
            ],
        }
        saved = await client.put(url, json=prefs)
        assert saved.status_code == 200
        result = saved.json()["preferences"]
        assert result["followed"][0]["url"] == "https://job-boards.greenhouse.io/sample"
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
