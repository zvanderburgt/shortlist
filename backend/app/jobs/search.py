"""BYOK Google Jobs aggregator via RapidAPI JSearch. Header auth only, never cached."""

import asyncio
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr

from app.jobs.schemas import SourcePosting, plain
from app.jobs.sources import SEARCH_HOST, BoardError, SavedSearch, posted_date, salary_fields
from app.llm.vault import cipher

SEARCH_ENDPOINT = f"https://{SEARCH_HOST}/search-v2"
MIN_DESCRIPTION_CHARS = 400
EXPIRY_DAYS = 14


class SearchKeyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr
    version: int = 0


def validate_key(secret: SecretStr) -> str:
    value = secret.get_secret_value().strip()
    if not (1 <= len(value) <= 512 and value.isascii() and value.isprintable()):
        raise ValueError("Enter a valid RapidAPI key.")
    return value


def seal(settings, owner, api_key: str) -> str:
    raw = json.dumps({"owner": str(owner), "provider": "jsearch", "api_key": api_key})
    return cipher(settings, create=True).encrypt(raw.encode()).decode()


def unseal(settings, user) -> str | None:
    if not user.search_secret:
        return None
    data = json.loads(cipher(settings).decrypt(user.search_secret.encode()))
    if data.get("owner") != str(user.id) or data.get("provider") != "jsearch":
        raise ValueError("Wrong owner")
    key = data.get("api_key", "")
    if not isinstance(key, str) or not key.strip():
        raise ValueError("Missing search key")
    return key


def _safe_https_url(value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    parts = urlsplit(value.strip())
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return None
    return value.strip()


def _job_rows(response: dict) -> list:
    data = response.get("data") if isinstance(response, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise BoardError("invalid_response")
    return data["jobs"]


def parse_search(search: SavedSearch, data, *, now: datetime | None = None):
    rows = _job_rows(data)
    expiry = (now or datetime.now(UTC)) + timedelta(days=EXPIRY_DAYS)
    jobs: dict[str, SourcePosting] = {}
    skipped = incomplete = 0
    for row in rows:
        if not isinstance(row, dict):
            skipped += 1
            continue
        raw_desc = row.get("job_description")
        if not isinstance(raw_desc, str) or len(plain(raw_desc)) < MIN_DESCRIPTION_CHARS:
            # Expected snippets aren't malformed postings and don't make a run partial.
            incomplete += 1
            continue
        try:
            raw_id = row.get("job_id")
            if not isinstance(raw_id, str) or not raw_id.strip():
                raise ValueError("missing job_id")
            key = hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:40]
            link = _safe_https_url(row.get("job_apply_link")) or _safe_https_url(
                row.get("job_google_link")
            )
            if not link:
                raise ValueError("missing https link")
            parts = [row.get("job_city"), row.get("job_state"), row.get("job_country")]
            joined = ", ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
            loc_raw = row.get("job_location")
            labels = [joined or (loc_raw.strip() if isinstance(loc_raw, str) else "")]
            locations = [p for p in labels if p]
            publisher = plain(str(row.get("job_publisher") or ""))[:80]
            meta = {"search_query": search.query}
            if publisher:
                meta["publisher"] = publisher
            jobs[key] = SourcePosting(
                title=row["job_title"],
                company=row["employer_name"],
                description=raw_desc,
                url=link,
                location=locations[0] if locations else None,
                locations=locations,
                work_mode="remote" if row.get("job_is_remote") is True else None,
                posted_at=posted_date(row.get("job_posted_at_datetime_utc")),
                **salary_fields(
                    row.get("job_min_salary"),
                    row.get("job_max_salary"),
                    row.get("job_salary_currency"),
                    row.get("job_salary_period"),
                ),
                expires_at=expiry,
                source_metadata=meta,
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            skipped += 1
    if skipped and not jobs:
        raise BoardError("invalid_postings")
    return jobs, skipped, {"incomplete": incomplete}


async def _get_json(reader, url: str, api_key: str) -> dict:
    """Call JSearch directly on the fixed host. Keyed APIs skip robots.txt."""
    from app.jobs.boards import AGENT, MAX_BYTES, check_host, retry_delay

    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").lower() != SEARCH_HOST:
        raise BoardError("unsafe_address")
    wait = reader.ready.get(SEARCH_HOST, 0) - time.monotonic()
    if wait > 5:
        raise BoardError("rate_limited")
    if wait > 0:
        await asyncio.sleep(wait)
    await check_host(SEARCH_HOST)
    reader.ready[SEARCH_HOST] = time.monotonic() + 1
    headers = {
        "X-RapidAPI-Key": api_key,
        "X-RapidAPI-Host": SEARCH_HOST,
        "Accept": "application/json",
        "Accept-Encoding": "identity",
        "User-Agent": AGENT,
    }
    async with (
        httpx.AsyncClient(
            timeout=12,
            trust_env=False,
            follow_redirects=False,
        ) as client,
        client.stream("GET", url, headers=headers) as response,
    ):
        status = response.status_code
        if status in {401, 403}:
            raise BoardError("auth_failed")
        if status == 429 or (status == 503 and "retry-after" in response.headers):
            reader.ready[SEARCH_HOST] = time.monotonic() + retry_delay(
                response.headers.get("retry-after", "")
            )
            raise BoardError("rate_limited")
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
    try:
        return json.loads(body)
    except ValueError:
        raise BoardError("invalid_response") from None


async def fetch_search(reader, search: SavedSearch, api_key: str, *, now: datetime | None = None):
    # Keep search.url stable as the stored schedule, queue and listing identifier.
    url = f"{SEARCH_ENDPOINT}?{urlsplit(search.url).query}"
    data = await _get_json(reader, url, api_key)
    return parse_search(search, data, now=now)


async def search_company_links(reader, company: str, api_key: str) -> list[str]:
    """Run one bounded query to surface direct employer ATS apply links."""
    params = urlencode({"query": company, "num_pages": "1"})
    url = f"{SEARCH_ENDPOINT}?{params}"
    data = await _get_json(reader, url, api_key)
    rows = _job_rows(data)
    links = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        link = _safe_https_url(row.get("job_apply_link"))
        if link and link not in links:
            links.append(link)
    return links
