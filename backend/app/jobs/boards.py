"""Read-only public ATS APIs. Board and posting URLs are never request targets."""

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

from app.jobs.feeds import Feed, parse_feed
from app.jobs.schemas import ManualJob
from app.jobs.sources import HOSTS, Board

ENDPOINTS = {
    "Greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "Lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "Ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
}
AGENT = "Shortlist/1.0 (+https://github.com/zvanderburgt/shortlist)"
MAX_BYTES = 5 * 1024 * 1024


class BoardError(Exception):
    """Only fixed, safe reason codes are exposed in run history."""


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
            key = str(row["id"])
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", key) or row["id"] is None:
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

    async def read(self, client, url, delay, headers=None, robots=False):
        host = urlsplit(url).hostname
        wait = self.ready.get(host, 0) - time.monotonic()
        if wait > 5:
            raise BoardError("rate_limited")
        if wait > 0:
            await asyncio.sleep(wait)
        await check_host(host)
        self.ready[host] = time.monotonic() + delay
        async with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
            status = response.status_code
            if status == 429 or (status == 503 and "retry-after" in response.headers):
                self.ready[host] = time.monotonic() + retry_delay(
                    response.headers.get("retry-after", "")
                )
                raise BoardError("rate_limited")
            if robots and status in {401, 404, 410}:
                return b"", {}
            if status == 304 and headers:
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

    async def fetch(self, client, owner, board):
        url = (
            board.url
            if isinstance(board, Feed)
            else ENDPOINTS[provider(board)].format(board.url.rsplit("/", 1)[1])
        )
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
        key = (owner, board.url, board.name)
        body, tags = await self.read(
            client, url, max(1, rules.crawl_delay(AGENT) or 1), self.validators.get(key)
        )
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
