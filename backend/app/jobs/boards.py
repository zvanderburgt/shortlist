"""Read-only public ATS APIs. Only provider-approved endpoints are request targets."""

import asyncio
import ipaddress
import json
import re
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.jobs.dayforce import fetch_board
from app.jobs.feeds import Feed, parse_feed
from app.jobs.schemas import ManualJob
from app.jobs.sources import HOSTS, Board, BoardError

ENDPOINTS = {
    "job-boards.greenhouse.io": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "job-boards.eu.greenhouse.io": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "jobs.lever.co": "https://api.lever.co/v0/postings/{}?mode=json",
    "jobs.eu.lever.co": "https://api.eu.lever.co/v0/postings/{}?mode=json",
    "jobs.ashbyhq.com": "https://api.ashbyhq.com/posting-api/job-board/{}",
    "apply.workable.com": "https://apply.workable.com/api/v1/widget/accounts/{}?details=true",
}
AGENT = "Shortlist/1.0 (+https://github.com/zvanderburgt/shortlist)"
MAX_BYTES = 10 * 1024 * 1024


def provider(board: Board | Feed):
    if isinstance(board, Feed):
        return board.name
    return HOSTS[urlsplit(board.url).hostname]


def parse(board: Board, data):
    source = provider(board)
    rows = data if source == "Lever" else data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise BoardError("invalid_response")
    jobs = {}
    skipped = 0
    for row in rows:
        try:
            if source == "Ashby" and row.get("isListed") is not True:
                continue
            raw_id = row["shortcode"] if source == "Workable" else row["id"]
            key = str(raw_id)
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", key) or raw_id is None:
                raise ValueError
            mode = str(row.get("workplaceType", "")).lower().replace("-", "")
            if source == "Greenhouse":
                title, description = row["title"], row["content"]
                location = (row.get("location") or {}).get("name")
                link = f"{board.url}/jobs/{key}"
            elif source == "Lever":
                title = row["text"]
                location = (row.get("categories") or {}).get("location")
                sections = [row.get("descriptionPlain") or row.get("description")]
                for section in row.get("lists") or []:
                    sections.extend([section.get("text"), section.get("content")])
                sections.append(row.get("additionalPlain") or row.get("additional"))
                description = " ".join(filter(None, sections))
                link = f"{board.url}/{key}"
            elif source == "Workable":
                title = row["title"]
                description = row.get("description")
                parts = [row.get("city"), row.get("state"), row.get("country")]
                location = ", ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
                if not location:
                    locs = row.get("locations") or []
                    if locs and isinstance(locs[0], dict):
                        first = locs[0]
                        location = ", ".join(
                            p.strip()
                            for p in (first.get("city"), first.get("region"), first.get("country"))
                            if isinstance(p, str) and p.strip()
                        )
                if mode not in {"hybrid", "onsite"} and row.get("telecommuting") is True:
                    mode = "remote"
                link = f"{board.url}/j/{key}"
            else:
                title = row["title"]
                location = row.get("location")
                description = row.get("descriptionPlain") or row.get("descriptionHtml")
                link = f"{board.url}/{key}"
            jobs[key] = ManualJob(
                title=title,
                company=board.name,
                location=location or None,
                description=description,
                url=link,
                work_mode=mode if mode in {"remote", "hybrid", "onsite"} else None,
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            skipped += 1
    if skipped and not jobs:
        raise BoardError("invalid_postings")
    return jobs, skipped


def retry_delay(value):
    try:
        if value.isdigit():
            return max(60, int(value))
        return max(60, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return 60


async def check_host(host):
    addresses = await asyncio.get_running_loop().getaddrinfo(host, 443)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise BoardError("unsafe_address")


class Boards:
    """One instance per serial worker. Keep limits and robots rules across runs."""

    def __init__(self):
        self.rules = {}
        self.ready = {}
        self.validators = {}

    async def read(self, client, url, delay, headers=None, robots=False, *, payload=None):
        host = urlsplit(url).hostname
        wait = self.ready.get(host, 0) - time.monotonic()
        if wait > 5:
            raise BoardError("rate_limited")
        if wait > 0:
            await asyncio.sleep(wait)
        await check_host(host)
        self.ready[host] = time.monotonic() + delay
        method = "POST" if payload is not None else "GET"
        async with client.stream(
            method, url, headers=headers, json=payload, follow_redirects=False
        ) as response:
            status = response.status_code
            if status == 429 or (status == 503 and "retry-after" in response.headers):
                self.ready[host] = time.monotonic() + retry_delay(
                    response.headers.get("retry-after", "")
                )
                raise BoardError("rate_limited")
            if robots and status in {401, 404, 410}:
                return b"", {}
            if status == 304 and headers and payload is None:
                return None, headers
            if response.is_redirect:
                raise BoardError("redirect_blocked")
            if status != 200:
                raise BoardError(f"http_{status}")
            if response.headers.get("content-encoding", "identity") != "identity":
                raise BoardError("unsupported_encoding")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_BYTES:
                    raise BoardError("response_too_large")
            tags = {
                key: response.headers[name]
                for key, name in [("If-None-Match", "etag"), ("If-Modified-Since", "last-modified")]
                if name in response.headers
            }
            return body, tags

    async def request(self, client, url, headers=None, *, payload=None):
        host = urlsplit(url).hostname
        if host not in self.rules or self.rules[host][0] < time.monotonic():
            body, _ = await self.read(client, f"https://{host}/robots.txt", 1, robots=True)
            rules = RobotFileParser()
            rules.parse(body.decode("utf-8-sig").splitlines())
            self.rules[host] = (time.monotonic() + 86400, rules)
            self.ready[host] = time.monotonic() + max(1, rules.crawl_delay(AGENT) or 1)
        rules = self.rules[host][1]
        if not rules.can_fetch(AGENT, url):
            raise BoardError("robots_disallowed")
        return await self.read(
            client, url, max(1, rules.crawl_delay(AGENT) or 1), headers, payload=payload
        )

    async def fetch(self, client, owner, board, *, progress=None):
        if provider(board) == "Dayforce":
            for attempt in range(2):
                # Never share board session cookies with another tenant or a retry.
                async with public_client() as session:
                    try:
                        jobs, skipped = await fetch_board(self, session, board, progress)
                        return jobs, skipped, {}
                    except BoardError as exc:
                        if attempt or str(exc) != "http_403" or (progress and progress.renewed):
                            raise
                        if progress:
                            progress.renewed = True

        url = (
            board.url
            if isinstance(board, Feed)
            else ENDPOINTS[urlsplit(board.url).hostname].format(board.url.rsplit("/", 1)[1])
        )
        key = (owner, board.url, board.name)
        body, tags = await self.request(client, url, self.validators.get(key))
        if body is None:
            return None, 0, tags
        jobs, skipped = (
            parse_feed(board, body) if isinstance(board, Feed) else parse(board, json.loads(body))
        )
        return jobs, skipped, tags


def public_client():
    return httpx.AsyncClient(
        timeout=8, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"}
    )
