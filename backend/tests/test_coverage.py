import json

import httpx
import pytest
from sqlalchemy import select

from app.db.models import Listing
from app.jobs.discovery import store_board
from app.jobs.feeds import FEEDS, parse_feed
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG
from tests.conftest import _make_client_for_user


def test_remote_feeds_sanitize_and_validate_links():
    def rss(title, host):
        return f"""<rss><channel><title>Jobs</title><item><title>{title}</title>
        <region>Worldwide</region><company>Pine</company><location>Canada</location>
        <link>https://{host}/remote-jobs/example</link>
        <description><![CDATA[<script>x</script><p>Plan schedules</p>]]></description>
        </item></channel></rss>""".encode()

    for feed, title, host, location in [
        (FEEDS[0], "Pine: Supervisor", "weworkremotely.com", "Worldwide"),
        (FEEDS[1], "Supervisor", "remotive.com", "Canada"),
    ]:
        jobs, skipped = parse_feed(feed, rss(title, host))
        assert not skipped
        job = next(iter(jobs.values()))
        assert (job.company, job.title, job.location) == ("Pine", "Supervisor", location)
        assert job.description == "Plan schedules" and job.work_mode == "remote"
        with pytest.raises(ValueError):
            parse_feed(feed, rss(title, "localhost"))
        with pytest.raises(ValueError):
            parse_feed(feed, b'<!DOCTYPE rss [<!ENTITY x "text">]><rss>&x;</rss>')

    himalayas_xml = b"""<rss xmlns:himalayasJobs="https://himalayas.app/ns/jobs"
        xmlns:content="http://purl.org/rss/1.0/modules/content/">
        <channel><title>Himalayas</title><item>
        <title>Platform Engineer</title>
        <himalayasJobs:companyName>Northstar</himalayasJobs:companyName>
        <himalayasJobs:locationRestriction>Canada</himalayasJobs:locationRestriction>
        <link>https://himalayas.app/companies/northstar/jobs/platform-engineer</link>
        <content:encoded><![CDATA[<p>Build systems</p><script>bad</script>]]></content:encoded>
        </item></channel></rss>"""
    jobs, skipped = parse_feed(FEEDS[2], himalayas_xml)
    assert not skipped
    job = next(iter(jobs.values()))
    assert (job.company, job.title, job.location) == ("Northstar", "Platform Engineer", "Canada")
    assert job.description == "Build systems" and job.work_mode == "remote"
    with pytest.raises(ValueError):
        parse_feed(FEEDS[2], himalayas_xml.replace(b"himalayas.app", b"localhost"))


async def test_source_groups_and_safe_expiry(test_env):
    factory, owner, other, settings = test_env
    board = CATALOG[0]
    feed = FEEDS[0]

    def posting(url):
        return ManualJob(
            title="Project Manager",
            company="Pine",
            location="Toronto",
            description="Plan projects for clients",
            url=url,
        )

    first = posting(board.url + "/jobs/123")
    second = posting(board.url + "/jobs/456")
    remote = posting("https://weworkremotely.com/remote-jobs/pine")

    async def save(source, jobs, complete=True):
        async with factory.begin() as db:
            return await store_board(db, owner.id, source, jobs, complete=complete)

    async with _make_client_for_user(factory, owner, settings) as client:

        async def inbox():
            return (await client.get("/api/sources/listings")).json()["items"]

        assert await save(board, {"1": first, "2": second}) == (2, 2, 0)
        assert await save(feed, {"3": remote}) == (0, 1, 0)
        items = await inbox()
        assert len(items) == 2 and sorted(len(i["links"]) for i in items) == [1, 2]
        async with factory.begin() as db:
            assert await store_board(db, other.id, feed, {"3": remote}) == (1, 1, 0)
        await save(board, {"2": second})
        await save(board, {}, complete=False)
        assert await save(board, None) == (0, 1, 0)
        assert len(await inbox()) == 2
        assert await save(board, None) == (0, 1, 1)
        async with factory() as db:
            assert await db.scalar(select(Listing.misses).where(Listing.external_id == "1")) == 3
        for _ in range(2):
            await save(feed, {})
        assert await save(feed, {}) == (0, 0, 1)
        assert len(await inbox()) == 1
        await save(board, {"1": first, "2": second})
        assert len(await inbox()) == 2
        await save(feed, {"3": remote})
        await client.put("/api/profile", json={"preferences": {"blocked_companies": ["Pine"]}})
        assert (
            await client.post("/api/jobs/manual", json=remote.model_dump(mode="json"))
        ).is_success
        assert len(await inbox()) == 1


async def test_personal_search_never_returns_snippets_or_keys(test_env, monkeypatch, caplog):
    factory, owner, _, settings = test_env
    body = {"app_id": "demo", "app_key": "privatekey123", "what": "software", "where": "Ontario"}
    row = {
        "title": "Developer",
        "company": {"display_name": "Pine"},
        "description": "truncated",
        "location": {"display_name": "Toronto"},
        "redirect_url": "https://www.adzuna.ca/land/ad/1",
    }

    async def fake(self, request):
        assert request.url.path == "/v1/api/jobs/ca/search/1"
        assert request.url.params["app_id"] == "demo"
        assert request.url.params["where"] == "Ontario"
        if request.url.params["what"] == "error":
            raise httpx.ConnectError(str(request.url))
        data = {"results": [row, dict(row, redirect_url="https://example.org/")]}
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(data).encode()))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake)
    async with _make_client_for_user(factory, owner, settings) as client:
        url = "/api/sources/adzuna"
        result = await client.post(url, json=body)
        assert result.json()["items"] == [
            dict(title="Developer", company="Pine", location="Toronto", url=row["redirect_url"])
        ]
        failed = await client.post(url, json=body | {"what": "error"})
        assert failed.status_code == 502
        assert body["app_key"] not in failed.text + result.text + caplog.text
        assert not (await client.get("/api/sources/listings")).json()["items"]
