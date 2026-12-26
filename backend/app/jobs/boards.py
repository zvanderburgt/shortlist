"""Read-only public ATS APIs. Only provider-approved endpoints are request targets."""

import asyncio
import ipaddress
import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.jobs.dayforce import fetch_board, timestamp
from app.jobs.feeds import Feed, parse_feed
from app.jobs.schemas import SourcePosting
from app.jobs.search import fetch_search
from app.jobs.sources import (
    Board,
    BoardError,
    SavedSearch,
    posted_date,
    salary_fields,
    source_for_url,
)
from app.jobs.workday import fetch_board as fetch_workday

ENDPOINTS = {
    "job-boards.greenhouse.io": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "job-boards.eu.greenhouse.io": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "jobs.lever.co": "https://api.lever.co/v0/postings/{}?mode=json",
    "jobs.eu.lever.co": "https://api.eu.lever.co/v0/postings/{}?mode=json",
    "jobs.ashbyhq.com": "https://api.ashbyhq.com/posting-api/job-board/{}?includeCompensation=true",
    "apply.workable.com": "https://apply.workable.com/api/v1/widget/accounts/{}?details=true",
}
AGENT = "Shortlist/1.0 (+https://github.com/zvanderburgt/shortlist)"
MAX_BYTES = 10 * 1024 * 1024


def provider(board: Board | Feed | SavedSearch):
    if isinstance(board, Feed):
        return board.name
    if isinstance(board, SavedSearch):
        return "Google Jobs"
    return source_for_url(board.url)


def endpoint_for(board: Board) -> str:
    source = provider(board)
    if source == "Recruitee":
        return f"{board.url}/api/offers/"
    if source == "Pinpoint":
        return f"{board.url}/postings.json"
    return ENDPOINTS[urlsplit(board.url).hostname].format(board.url.rsplit("/", 1)[1])


def _same_host_https(raw, board_url: str) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    parts = urlsplit(raw.strip())
    board_host = (urlsplit(board_url).hostname or "").lower()
    if (
        parts.scheme == "https"
        and (parts.hostname or "").lower() == board_host
        and not parts.username
        and not parts.password
    ):
        return raw.strip()
    return None


def compensation(source, row):
    if source == "Greenhouse":
        ranges = row.get("pay_input_ranges") or []
        if isinstance(ranges, list) and len(ranges) == 1 and isinstance(ranges[0], dict):
            pay = ranges[0]
            return salary_fields(
                pay.get("min_cents"),
                pay.get("max_cents"),
                pay.get("currency_type"),
                pay.get("interval"),
                cents=True,
            )
    if source == "Ashby":
        pay = row.get("compensation") or {}
        components = pay.get("summaryComponents") if isinstance(pay, dict) else None
        if isinstance(components, list):
            salaries = [
                c
                for c in components
                if isinstance(c, dict) and c.get("compensationType") == "Salary"
            ]
            if len(salaries) == 1:
                pay = salaries[0]
                return salary_fields(
                    pay.get("minValue"),
                    pay.get("maxValue"),
                    pay.get("currencyCode"),
                    pay.get("interval"),
                )
    if source == "Pinpoint":
        if row.get("compensation_visible") is False:
            return {}
        return salary_fields(
            row.get("compensation_minimum"),
            row.get("compensation_maximum"),
            row.get("compensation_currency"),
            row.get("compensation_frequency"),
        )
    if source == "Recruitee":
        return salary_fields(
            row.get("min_salary"),
            row.get("max_salary"),
            row.get("currency"),
            row.get("salary_period"),
        )
    pay = row.get("salaryRange") or row.get("salary")
    if isinstance(pay, dict):
        return salary_fields(
            pay.get("min"),
            pay.get("max"),
            pay.get("currency"),
            pay.get("interval") or pay.get("period"),
        )
    return salary_fields(
        row.get("salary_min"),
        row.get("salary_max"),
        row.get("salary_currency"),
        row.get("salary_period"),
    )


def parse(board: Board, data):
    source = provider(board)
    if source == "Lever":
        rows = data
    elif source == "Recruitee":
        rows = data.get("offers") if isinstance(data, dict) else None
    elif source == "Pinpoint":
        rows = data.get("data") if isinstance(data, dict) else None
    else:
        rows = data.get("jobs") if isinstance(data, dict) else None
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
            mode = str(row.get("workplaceType", "")).lower().replace("-", "").replace("_", "")
            extra = []
            expires_at = None
            if source == "Greenhouse":
                posted = row.get("first_published") or row.get("published_at")
                title, description = row["title"], row["content"]
                location = (row.get("location") or {}).get("name")
                extra = (
                    [
                        loc.get("name") if isinstance(loc, dict) else loc
                        for loc in row.get("locations") or []
                    ]
                    if isinstance(row.get("locations"), list)
                    else []
                )
                link = f"{board.url}/jobs/{key}"
            elif source == "Lever":
                title = row["text"]
                posted = row.get("createdAt")
                categories = row.get("categories") or {}
                location = categories.get("location")
                extra = categories.get("allLocations") or []
                sections = [row.get("descriptionPlain") or row.get("description")]
                for section in row.get("lists") or []:
                    sections.extend([section.get("text"), section.get("content")])
                sections.append(row.get("additionalPlain") or row.get("additional"))
                description = " ".join(filter(None, sections))
                link = f"{board.url}/{key}"
            elif source == "Workable":
                title = row["title"]
                description = row.get("description")
                parts = [row.get("city"), row.get("state") or row.get("region"), row.get("country")]
                location = ", ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
                posted = row.get("published_on") or row.get("published_at") or row.get("created_at")
                for loc in row.get("locations") or []:
                    if isinstance(loc, str):
                        extra.append(loc)
                    elif isinstance(loc, dict):
                        parts = [
                            loc.get("city"),
                            loc.get("region") or loc.get("state"),
                            loc.get("country"),
                        ]
                        extra.append(
                            ", ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
                        )
                if mode not in {"hybrid", "onsite"} and row.get("telecommuting") is True:
                    mode = "remote"
                link = f"{board.url}/j/{key}"
            elif source == "Recruitee":
                title = row["title"]
                sections = [row.get("description"), row.get("requirements")]
                description = " ".join(s for s in sections if isinstance(s, str) and s.strip())
                posted = row.get("published_at") or row.get("created_at")
                location = row.get("location")
                parts = [row.get("city"), row.get("state_name"), row.get("country")]
                joined = ", ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
                if joined:
                    extra.append(joined)
                for loc in row.get("locations") or []:
                    if isinstance(loc, str):
                        extra.append(loc)
                    elif isinstance(loc, dict):
                        parts = [
                            loc.get("city"),
                            loc.get("state") or loc.get("state_name"),
                            loc.get("country"),
                        ]
                        extra.append(
                            ", ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
                        )
                if row.get("hybrid") is True:
                    mode = "hybrid"
                elif row.get("remote") is True and row.get("on_site") is not True:
                    mode = "remote"
                elif row.get("on_site") is True and row.get("remote") is not True:
                    mode = "onsite"
                slug = row.get("slug")
                fallback = (
                    f"{board.url}/o/{slug}"
                    if isinstance(slug, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", slug)
                    else None
                )
                link = _same_host_https(row.get("careers_url"), board.url) or fallback
                if not link:
                    raise ValueError
            elif source == "Pinpoint":
                title = row["title"]
                sections = [
                    row.get("description"),
                    row.get("key_responsibilities"),
                    row.get("skills_knowledge_expertise"),
                    row.get("benefits"),
                ]
                description = " ".join(s for s in sections if isinstance(s, str) and s.strip())
                posted = row.get("created_at") or row.get("published_at")
                deadline = row.get("deadline_at")
                if isinstance(deadline, str) and deadline.strip():
                    try:
                        expires_at = timestamp(deadline)
                    except ValueError:
                        expires_at = None
                loc = row.get("location")
                if isinstance(loc, dict):
                    parts = [loc.get("city"), loc.get("province"), loc.get("country")]
                    location = loc.get("name") or ", ".join(
                        p.strip() for p in parts if isinstance(p, str) and p.strip()
                    )
                else:
                    location = loc
                mode = (
                    str(row.get("workplace_type") or "")
                    .lower()
                    .replace("-", "")
                    .replace("_", "")
                    .replace(" ", "")
                )
                link = (
                    _same_host_https(row.get("url"), board.url) or f"{board.url}/en/postings/{key}"
                )
            else:
                title = row["title"]
                posted = row.get("publishedAt")
                location = row.get("location")
                for loc in [row, *(row.get("secondaryLocations") or [])]:
                    if not isinstance(loc, dict):
                        continue
                    label = loc.get("location")
                    extra.append(label)
                    if not label or str(label).strip().lower() == "remote":
                        address = (loc.get("address") or {}).get("postalAddress") or {}
                        extra.append(address.get("addressCountry"))
                if mode not in {"hybrid", "onsite"} and row.get("isRemote") is True:
                    mode = "remote"
                description = row.get("descriptionPlain") or row.get("descriptionHtml")
                link = f"{board.url}/{key}"
            labels = [location, *extra] if isinstance(extra, list) else [location]
            locations = list(
                dict.fromkeys(p.strip() for p in labels if isinstance(p, str) and p.strip())
            )
            model = SourcePosting
            kwargs = {"expires_at": expires_at} if expires_at is not None else {}
            jobs[key] = model(
                posted_at=posted_date(posted),
                locations=locations,
                **compensation(source, row),
                title=title,
                company=board.name,
                location=locations[0] if locations else None,
                description=description,
                url=link,
                work_mode=mode if mode in {"remote", "hybrid", "onsite"} else None,
                **kwargs,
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


@dataclass(frozen=True)
class Snapshot:
    headers: dict[str, str]
    seen_at: datetime
    count: int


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
                tags = {
                    key: headers[key]
                    for key in ("If-None-Match", "If-Modified-Since")
                    if key in headers
                }
                return None, tags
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

    async def fetch(
        self,
        client,
        owner,
        board,
        *,
        progress=None,
        known=None,
        workday_state=None,
        search_key=None,
    ):
        if isinstance(board, SavedSearch):
            if not search_key:
                raise BoardError("missing_search_key")
            return await fetch_search(self, board, search_key)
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
        if provider(board) == "Workday":
            jobs, skipped = await fetch_workday(
                self, client, board, known=known, state=workday_state
            )
            return jobs, skipped, {}

        url = board.url if isinstance(board, Feed) else endpoint_for(board)
        key = (owner, board.url, board.name)
        cached = self.validators.get(key)
        body, tags = await self.request(client, url, cached.headers if cached else None)
        if body is None:
            return None, 0, tags
        jobs, skipped = (
            parse_feed(board, body) if isinstance(board, Feed) else parse(board, json.loads(body))
        )
        return jobs, skipped, tags


def public_client():
    return httpx.AsyncClient(
        timeout=8, trust_env=False, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"}
    )
