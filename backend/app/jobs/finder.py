"""Interactive company-to-board finder. Deterministic ATS detection, no code execution."""

import asyncio
import html
import ipaddress
import json
import re
import socket
from typing import Literal
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.jobs import dayforce, workday
from app.jobs import search as search_api
from app.jobs.boards import AGENT, BoardError, Boards, endpoint_for, parse, provider, public_client
from app.jobs.sources import CATALOG, OPTIONAL_BOARDS, Board, Preferences, Source

FIND_LOCK = asyncio.Semaphore(1)
TOTAL_TIMEOUT = 25
MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_CANDIDATES = 5
EVIDENCE_RANK = {"direct": 0, "catalog": 1, "website": 2, "search": 3, "slug": 4}
CORP_SUFFIXES = {
    "inc",
    "incorporated",
    "llc",
    "ltd",
    "limited",
    "corp",
    "corporation",
    "co",
    "company",
    "technologies",
    "technology",
    "tech",
    "labs",
    "group",
    "software",
}
HOST_PATTERN = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
ATS_URL_PATTERNS = (
    re.compile(
        r"https://(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?!embed(?:/|$|\?))[A-Za-z0-9_-]{1,120}(?:/[^\s\"'<>)]*)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"https://jobs(?:\.eu)?\.lever\.co/[A-Za-z0-9_-]{1,120}(?:/[^\s\"'<>)]*)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"https://jobs\.ashbyhq\.com/[A-Za-z0-9_-]{1,120}(?:/[^\s\"'<>)]*)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"https://apply\.workable\.com/[A-Za-z0-9_-]{1,120}(?:/[^\s\"'<>)]*)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"https://jobs\.dayforcehcm\.com/[A-Za-z]{2}-[A-Za-z]{2}/[A-Za-z0-9_-]{1,120}/[A-Za-z0-9_-]{1,120}(?:/[^\s\"'<>)]*)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"https://[a-z0-9-]{1,63}\.wd[0-9]{1,3}\.myworkdayjobs\.com/(?:[A-Za-z]{2}[-_][A-Za-z]{2}/)?[A-Za-z0-9_-]{1,120}(?:/[^\s\"'<>)]*)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"https://[a-z0-9-]{1,63}\.recruitee\.com(?:/[^\s\"'<>)]*)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"https://[a-z0-9-]{1,63}\.pinpointhq\.com(?:/[^\s\"'<>)]*)?",
        re.IGNORECASE,
    ),
)
GREENHOUSE_EMBED = re.compile(
    r"https://(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io(?::443)?"
    r"/embed/job_(?:board|app)(?:/js)?/?\?[^\s\"'<>)]+",
    re.IGNORECASE,
)


class FindRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    company: str = Field(min_length=1, max_length=120)
    website: str = Field(default="", max_length=2048)
    use_search: bool = False


class BoardCandidate(BaseModel):
    name: str
    url: str
    provider: Source
    evidence: Literal["catalog", "direct", "website", "search", "slug"]
    count: int | None = None
    sample_titles: list[str] = Field(default_factory=list)
    already_followed: bool = False
    source_disabled: bool = False
    note: str = ""


class FindResponse(BaseModel):
    candidates: list[BoardCandidate]
    reason: str = ""


def _normalize_name(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def slugs_for(company: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", company.casefold())
    if not words:
        return []
    variants = []
    joined = "".join(words)
    hyphen = "-".join(words)
    for item in (joined, hyphen):
        if 2 <= len(item) <= 60 and item not in variants:
            variants.append(item)
    trimmed = [w for w in words if w not in CORP_SUFFIXES]
    if trimmed and trimmed != words:
        short = "".join(trimmed)
        if 2 <= len(short) <= 60 and short not in variants:
            variants.append(short)
        short_hyphen = "-".join(trimmed)
        if 2 <= len(short_hyphen) <= 60 and short_hyphen not in variants:
            variants.append(short_hyphen)
    return variants[:3]


def _validate_public_url(raw: str) -> tuple[str, str]:
    url = raw.strip()
    if "://" not in url and re.match(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:/|$)", url):
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.username or parts.password:
        raise BoardError("unsafe_address")
    try:
        port = parts.port
    except ValueError:
        raise BoardError("unsafe_address") from None
    if port not in (None, 443):
        raise BoardError("unsafe_address")
    host = (parts.hostname or "").lower()
    if not host or not HOST_PATTERN.fullmatch(host):
        raise BoardError("unsafe_address")
    try:
        ipaddress.ip_address(host)
        raise BoardError("unsafe_address")
    except ValueError:
        pass
    path = parts.path or "/"
    normalized = f"https://{host}{path}" + (f"?{parts.query}" if parts.query else "")
    return normalized, host


async def resolve_public_ip(host: str) -> str:
    addresses = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses:
        raise BoardError("unsafe_address")
    ips = [a[4][0] for a in addresses]
    if any(not ipaddress.ip_address(ip).is_global for ip in ips):
        raise BoardError("unsafe_address")
    return ips[0]


def _pinned_url(ip: str, url: str) -> str:
    parts = urlsplit(url)
    host_ip = f"[{ip}]" if ":" in ip else ip
    path = parts.path or "/"
    return f"https://{host_ip}{path}" + (f"?{parts.query}" if parts.query else "")


async def _pinned_get(
    client: httpx.AsyncClient,
    url: str,
    host: str,
    *,
    accept: str,
    max_bytes: int,
    require_html: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    ip = await resolve_public_ip(host)
    target = _pinned_url(ip, url)
    headers = {"Host": host, "User-Agent": AGENT, "Accept": accept}
    async with client.stream(
        "GET",
        target,
        headers=headers,
        extensions={"sni_hostname": host},
        follow_redirects=False,
    ) as response:
        status = response.status_code
        resp_headers = {k.lower(): v for k, v in response.headers.items()}
        if response.is_redirect:
            return status, resp_headers, b""
        if status != 200:
            return status, resp_headers, b""
        if require_html:
            ctype = resp_headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if ctype not in {"text/html", "application/xhtml+xml"}:
                raise BoardError("invalid_response")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > max_bytes:
                raise BoardError("response_too_large")
        return status, resp_headers, bytes(body)


async def _robots_allowed(
    client: httpx.AsyncClient, host: str, url: str, cache: dict[str, RobotFileParser]
) -> bool:
    if host not in cache:
        rules = RobotFileParser()
        try:
            status, _, body = await _pinned_get(
                client,
                f"https://{host}/robots.txt",
                host,
                accept="text/plain,*/*",
                max_bytes=256 * 1024,
            )
            if status == 200:
                rules.parse(body.decode("utf-8-sig", errors="replace").splitlines())
            elif status in {401, 404, 410}:
                rules.parse([])
            else:
                return False
        except BoardError as exc:
            if str(exc) == "unsafe_address":
                raise
            return False
        except (httpx.HTTPError, OSError):
            return False
        cache[host] = rules
    return cache[host].can_fetch(AGENT, url)


def try_board(company: str, raw_url: str, *, strip_query: bool = False) -> Board | None:
    cleaned = html.unescape(raw_url).rstrip("),.;:'\"")
    try:
        board = Board(name=company, url=cleaned.partition("?")[0] if strip_query else cleaned)
        if board.url.casefold().endswith("/embed") and provider(board) == "Greenhouse":
            if not GREENHOUSE_EMBED.match(cleaned):
                return None
            parts = urlsplit(cleaned)
            slug = parse_qs(parts.query).get("for", [""])[0]
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", slug) or slug.casefold() == "embed":
                return None
            return Board(name=company, url=f"https://{parts.hostname}/{slug}")
        return board
    except ValueError:
        return None


def extract_ats_boards(company: str, page_html: str) -> list[Board]:
    text = html.unescape(page_html)
    found: dict[str, Board] = {}
    for pattern in (GREENHOUSE_EMBED, *ATS_URL_PATTERNS):
        for match in pattern.finditer(text):
            board = try_board(company, match.group(0))
            if board:
                found.setdefault(board.url, board)
    return list(found.values())


async def fetch_html(
    client: httpx.AsyncClient,
    company: str,
    start_url: str,
    robots_cache: dict[str, RobotFileParser],
) -> tuple[str, list[Board]]:
    """Fetch HTML via DNS-pinned HTTPS with manual redirect validation."""
    current, host = _validate_public_url(start_url)
    ats_hits: list[Board] = []
    for _ in range(MAX_REDIRECTS + 1):
        if not await _robots_allowed(client, host, current, robots_cache):
            return "", ats_hits
        status, headers, body = await _pinned_get(
            client,
            current,
            host,
            accept="text/html,application/xhtml+xml",
            max_bytes=MAX_HTML_BYTES,
            require_html=True,
        )
        if 300 <= status < 400 and "location" in headers:
            nxt = urljoin(current, headers["location"])
            board = try_board(company, nxt)
            if board:
                ats_hits.append(board)
                return "", ats_hits
            current, host = _validate_public_url(nxt)
            continue
        if status == 200:
            return body.decode("utf-8", errors="replace"), ats_hits
        return "", ats_hits
    return "", ats_hits


async def scan_website(
    company: str, website: str
) -> list[tuple[Board, Literal["direct", "website"]]]:
    normalized, host = _validate_public_url(website)
    direct = try_board(company, normalized)
    if direct:
        return [(direct, "direct")]
    parts = urlsplit(normalized)
    origin = f"https://{host}"
    pages = [normalized]
    path_low = parts.path.rstrip("/").lower()
    if path_low not in {"/careers", "/jobs"}:
        for suffix in ("/careers", "/jobs"):
            candidate = origin + suffix
            if candidate not in pages:
                pages.append(candidate)
    robots_cache: dict[str, RobotFileParser] = {}
    hits: dict[str, Board] = {}
    async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
        for page_url in pages[:3]:
            try:
                page_html, redirect_boards = await fetch_html(
                    client, company, page_url, robots_cache
                )
            except (BoardError, httpx.HTTPError, OSError):
                continue
            for board in redirect_boards:
                hits.setdefault(board.url, board)
            if page_html:
                for board in extract_ats_boards(company, page_html):
                    hits.setdefault(board.url, board)
            if hits:
                break
    return [(board, "website") for board in hits.values()]


async def _preview_standard(reader: Boards, client, board: Board) -> tuple[int, list[str]]:
    body, _ = await reader.request(client, endpoint_for(board))
    jobs, _ = parse(board, json.loads(body))
    titles = []
    for job in list(jobs.values())[:3]:
        titles.append(f"{job.title} · {job.location}" if job.location else job.title)
    return len(jobs), titles


async def preview_board(
    reader: Boards, client: httpx.AsyncClient, board: Board
) -> tuple[int, list[str]]:
    source = provider(board)
    if source == "Workday":
        return await workday.preview_board(reader, client, board)
    if source == "Dayforce":
        async with public_client() as session:
            return await dayforce.preview_board(reader, session, board)
    return await _preview_standard(reader, client, board)


async def _probe_provider(
    reader: Boards,
    client: httpx.AsyncClient,
    company: str,
    templates: list[str],
    slugs: list[str],
) -> list[tuple[Board, tuple[int, list[str]]]]:
    hits = []
    for slug in slugs:
        for template in templates:
            board = try_board(company, template.format(slug=slug))
            if not board:
                continue
            try:
                count, titles = await _preview_standard(reader, client, board)
                if count > 0:
                    hits.append((board, (count, titles)))
                    return hits
            except (BoardError, httpx.HTTPError, OSError, ValueError):
                continue
    return hits


async def probe_slugs(
    reader: Boards, client: httpx.AsyncClient, company: str
) -> list[tuple[Board, tuple[int, list[str]]]]:
    slugs = slugs_for(company)
    if not slugs:
        return []
    groups = [
        ["https://job-boards.greenhouse.io/{slug}"],
        ["https://jobs.lever.co/{slug}"],
        ["https://jobs.ashbyhq.com/{slug}"],
        ["https://apply.workable.com/{slug}"],
        ["https://{slug}.recruitee.com"],
        ["https://{slug}.pinpointhq.com"],
    ]
    results = await asyncio.gather(
        *(_probe_provider(reader, client, company, templates, slugs) for templates in groups)
    )
    return [item for batch in results for item in batch]


async def find_boards(
    req: FindRequest,
    prefs: Preferences,
    *,
    search_key: str | None = None,
) -> FindResponse:
    """Find candidate supported boards for a company without saving anything."""
    followed_urls = {b.url for b in prefs.followed}
    disabled = set(prefs.disabled)
    needle = _normalize_name(req.company)
    Evidence = Literal["catalog", "direct", "website", "search", "slug"]
    raw_candidates: dict[str, tuple[Board, Evidence]] = {}
    previews: dict[str, tuple[int, list[str]]] = {}

    def record(board: Board, evidence: Literal["catalog", "direct", "website", "search", "slug"]):
        existing = raw_candidates.get(board.url)
        if existing is None or EVIDENCE_RANK[evidence] < EVIDENCE_RANK[existing[1]]:
            raw_candidates[board.url] = (board, evidence)

    # 1. Local catalog & followed boards (zero network).
    if needle:
        for board in [*prefs.followed, *CATALOG]:
            norm = _normalize_name(board.name)
            if norm == needle or (len(needle) >= 3 and (needle in norm or norm in needle)):
                record(board, "catalog")
        # A partial match on a generic optional name (e.g. Block) must not
        # prevent discovery of a different employer's board.
        for board in OPTIONAL_BOARDS:
            if _normalize_name(board.name) == needle:
                record(board, "catalog")

    reader = Boards()
    async with public_client() as client:
        # 2. Website or direct ATS URL scan.
        if req.website:
            try:
                for board, evidence in await scan_website(req.company, req.website):
                    record(board, evidence)
            except BoardError:
                if not raw_candidates:
                    return FindResponse(
                        candidates=[],
                        reason="Enter a public HTTPS company website or supported board URL.",
                    )

        # 3. Slug probes when no direct/website/catalog hit was found yet.
        if not raw_candidates:
            for board, preview in await probe_slugs(reader, client, req.company):
                record(board, "slug")
                previews[board.url] = preview

        # 4. Optional single-request JSearch lookup for ATS apply links.
        if req.use_search and search_key and len(raw_candidates) < MAX_CANDIDATES:
            try:
                for link in await search_api.search_company_links(reader, req.company, search_key):
                    board = try_board(req.company, link)
                    if board:
                        record(board, "search")
            except (BoardError, httpx.HTTPError, OSError):
                pass

        ordered = sorted(
            raw_candidates.values(), key=lambda pair: (EVIDENCE_RANK[pair[1]], pair[0].url)
        )[:MAX_CANDIDATES]

        # 5. Sequential preview so memory stays bounded inside the 256 MiB API process.
        candidates: list[BoardCandidate] = []
        for board, evidence in ordered:
            prov = provider(board)
            count = None
            titles: list[str] = []
            note = ""
            if board.url in previews:
                count, titles = previews[board.url]
            elif evidence == "catalog":
                note = "In Shortlist's verified employer catalog."
            else:
                try:
                    count, titles = await preview_board(reader, client, board)
                except (BoardError, httpx.HTTPError, OSError, ValueError):
                    if evidence == "slug":
                        continue
                    note = "Live preview unavailable; verify the board URL before following."
            if prov == "Workday" and count is not None and count > workday.MAX_TOTAL:
                note = (
                    f"Large Workday board ({count} jobs). Add a keyword filter (?q=...) "
                    "to narrow below 100 jobs before following."
                )
            elif evidence == "slug":
                note = "Guessed from company name — check sample titles to confirm the employer."
            candidates.append(
                BoardCandidate(
                    name=board.name,
                    url=board.url,
                    provider=prov,
                    evidence=evidence,
                    count=count,
                    sample_titles=titles,
                    already_followed=board.url in followed_urls,
                    source_disabled=prov in disabled,
                    note=note,
                )
            )

    reason = ""
    if not candidates:
        reason = (
            "No supported public ATS board found. Try adding the company's careers URL, "
            "pasting a job description manually, or adding a Google Jobs search."
        )
    return FindResponse(candidates=candidates, reason=reason)
