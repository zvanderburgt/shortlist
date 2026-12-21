"""Offline tests for Find Company Board discovery and DNS-pinned redirect safety."""

from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from app.jobs import finder
from app.jobs.sources import Preferences
from tests.conftest import _make_client_for_user


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr("app.jobs.boards.check_host", AsyncMock())
    monkeypatch.setattr("app.jobs.boards.asyncio.sleep", AsyncMock())


def test_greenhouse_embed_requires_a_valid_board_slug():
    embed = "https://boards.eu.greenhouse.io/embed/job_board/js?tracking=private"
    assert finder.try_board("Pine", embed) is None
    assert finder.try_board("Pine", embed + "&for=pine%2Fjobs") is None
    board = finder.try_board("Pine", embed + "&amp;for=pine")
    assert board.url == "https://job-boards.eu.greenhouse.io/pine"


async def test_catalog_match_uses_zero_network():
    async with respx.mock() as mock:
        res = await finder.find_boards(finder.FindRequest(company="1Password"), Preferences())
        assert len(res.candidates) == 1
        assert res.candidates[0].url == "https://jobs.ashbyhq.com/1password"
        assert res.candidates[0].evidence == "catalog"
        assert not mock.calls


async def test_website_scan_extracts_embeds_pins_ip_and_blocks_unsafe_hops(offline, monkeypatch):
    async def fake_resolve(host: str) -> str:
        if host == "private.example.test":
            raise finder.BoardError("unsafe_address")
        return "93.184.216.34"

    monkeypatch.setattr(finder, "resolve_public_ip", fake_resolve)
    async with respx.mock() as mock:
        mock.get("https://93.184.216.34/robots.txt").respond(200, text="User-agent: *\nAllow: /")
        page = mock.get("https://93.184.216.34/careers").respond(
            200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            text=(
                '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>'
                '<a href="https://acme.recruitee.com/o/role">Jobs</a>'
            ),
        )
        mock.get("https://boards-api.greenhouse.io/robots.txt").respond(404)
        mock.get("https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true").respond(
            200,
            json={
                "jobs": [
                    {"id": 1, "title": "Engineer", "location": {"name": "Toronto"}, "content": "Hi"}
                ]
            },
        )
        mock.get("https://acme.recruitee.com/robots.txt").respond(404)
        mock.get("https://acme.recruitee.com/api/offers/").respond(
            200,
            json={
                "offers": [
                    {
                        "id": 2,
                        "slug": "dev",
                        "title": "Dev",
                        "description": "Code",
                        "careers_url": "https://acme.recruitee.com/o/dev",
                    }
                ]
            },
        )
        res = await finder.find_boards(
            finder.FindRequest(company="Acme", website="https://acme.example/careers"),
            Preferences(),
        )
        assert page.call_count == 1
        req = page.calls.last.request
        assert req.headers["host"] == "acme.example"
        assert req.extensions["sni_hostname"] == "acme.example"
        urls = {c.url for c in res.candidates}
        assert urls == {
            "https://job-boards.greenhouse.io/acme",
            "https://acme.recruitee.com",
        }
        assert all(c.evidence == "website" and c.count == 1 for c in res.candidates)

    # Redirect to private IP, HTTP downgrade, non-HTML and oversized HTML are rejected.
    async with respx.mock() as mock:
        mock.get("https://93.184.216.34/robots.txt").respond(404)
        mock.get("https://93.184.216.34/redir-private").respond(
            302, headers={"Location": "https://private.example.test/careers"}
        )
        mock.get("https://93.184.216.34/redir-http").respond(
            302, headers={"Location": "http://acme.example/careers"}
        )
        mock.get("https://93.184.216.34/pdf").respond(
            200, headers={"Content-Type": "application/pdf"}, content=b"%PDF-1.4"
        )
        mock.get("https://93.184.216.34/huge").respond(
            200, headers={"Content-Type": "text/html"}, text="x" * 100
        )
        async with httpx.AsyncClient(trust_env=False) as client:
            for path in ("/redir-private", "/redir-http", "/pdf"):
                with pytest.raises(finder.BoardError):
                    await finder.fetch_html(client, "Acme", f"https://acme.example{path}", {})
            monkeypatch.setattr(finder, "MAX_HTML_BYTES", 50)
            with pytest.raises(finder.BoardError, match="response_too_large"):
                await finder.fetch_html(client, "Acme", "https://acme.example/huge", {})


async def test_workday_preview_skips_detail_calls_and_warns_when_large(offline):
    async with respx.mock() as mock:
        mock.get("https://bigco.wd5.myworkdayjobs.com/robots.txt").respond(404)
        mock.post("https://bigco.wd5.myworkdayjobs.com/wday/cxs/bigco/Careers/jobs").respond(
            200,
            json={
                "total": 450,
                "jobPostings": [
                    {
                        "title": "Senior Backend Developer",
                        "externalPath": "/job/Toronto/Senior_1",
                        "locationsText": "Toronto, ON",
                    }
                ],
            },
        )
        res = await finder.find_boards(
            finder.FindRequest(
                company="BigCo",
                website="https://bigco.wd5.myworkdayjobs.com/en-US/Careers",
            ),
            Preferences(),
        )
        assert len(res.candidates) == 1
        cand = res.candidates[0]
        assert cand.provider == "Workday"
        assert cand.count == 450
        assert cand.sample_titles == ["Senior Backend Developer · Toronto, ON"]
        assert "450 jobs" in cand.note
        # Only robots.txt + list page 1 called — zero detail calls!
        assert len(mock.calls) == 2


async def test_slug_probe_search_fallback_and_api_endpoint(test_env, offline):
    factory, owner, _, settings = test_env
    async with _make_client_for_user(factory, owner, settings) as client, respx.mock() as mock:
        assert (
            await client.put("/api/sources/search-key", json={"api_key": "rapid-key-1"})
        ).is_success
        for host in (
            "boards-api.greenhouse.io",
            "api.lever.co",
            "api.ashbyhq.com",
            "apply.workable.com",
            "maple.recruitee.com",
            "maple.pinpointhq.com",
        ):
            mock.get(f"https://{host}/robots.txt").respond(404)
        mock.get("https://boards-api.greenhouse.io/v1/boards/maple/jobs?content=true").respond(404)
        mock.get("https://api.lever.co/v0/postings/maple?mode=json").respond(404)
        mock.get(
            "https://api.ashbyhq.com/posting-api/job-board/maple?includeCompensation=true"
        ).respond(404)
        mock.get("https://apply.workable.com/api/v1/widget/accounts/maple?details=true").respond(
            404
        )
        mock.get("https://maple.recruitee.com/api/offers/").respond(
            200,
            json={
                "offers": [
                    {
                        "id": 5,
                        "slug": "eng",
                        "title": "Software Engineer",
                        "description": "Build web apps.",
                        "careers_url": "https://maple.recruitee.com/o/eng",
                    }
                ]
            },
        )
        mock.get("https://maple.pinpointhq.com/postings.json").respond(404)
        mock.get("https://jsearch.p.rapidapi.com/search-v2?query=Maple&num_pages=1").respond(
            200,
            json={
                "data": {
                    "jobs": [
                        {
                            "job_apply_link": "https://maple.wd3.myworkdayjobs.com/External/job/Toronto/Dev_1"
                        }
                    ]
                }
            },
        )
        mock.get("https://maple.wd3.myworkdayjobs.com/robots.txt").respond(404)
        mock.post("https://maple.wd3.myworkdayjobs.com/wday/cxs/maple/External/jobs").respond(
            200,
            json={"total": 12, "jobPostings": [{"title": "Backend Eng", "locationsText": "ON"}]},
        )

        resp = await client.post("/api/sources/find", json={"company": "Maple", "use_search": True})
        assert resp.status_code == 200
        cands = resp.json()["candidates"]
        by_url = {c["url"]: c for c in cands}
        assert by_url["https://maple.recruitee.com"]["evidence"] == "slug"
        assert by_url["https://maple.wd3.myworkdayjobs.com/External"]["evidence"] == "search"
        assert by_url["https://maple.wd3.myworkdayjobs.com/External"]["count"] == 12
        # Never auto-saves anything.
        assert (await client.get("/api/sources")).json()["preferences"]["followed"] == []
