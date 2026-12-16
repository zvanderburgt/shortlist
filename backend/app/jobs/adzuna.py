"""Interactive Canada searches only. Never enqueue queries or retain credentials."""

import asyncio
import json
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field, SecretStr

from app.jobs.schemas import plain


class Search(BaseModel):
    app_id: SecretStr
    app_key: SecretStr
    what: str = Field(min_length=1, max_length=120)
    where: str = Field(default="", max_length=120)


class SearchError(Exception):
    pass


def results(data):
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise ValueError
    items = []
    for row in data["results"][:20]:
        try:
            url = row["redirect_url"]
            parts = urlsplit(url)
            if parts.scheme != "https" or parts.netloc not in {"www.adzuna.ca", "adzuna.ca"}:
                continue
            title = plain(row["title"])[:300]
            company = plain(row["company"]["display_name"])[:255]
            if not title or not company:
                continue
            items.append(
                dict(
                    title=title,
                    company=company,
                    url=url,
                    location=plain(row["location"]["display_name"])[:255],
                )
            )
        except (TypeError, AttributeError, KeyError, ValueError):
            continue
    if data["results"] and not items:
        raise ValueError
    return items


async def search(body: Search):
    app_id = body.app_id.get_secret_value().strip()
    key = body.app_key.get_secret_value().strip()
    if not body.what.strip() or not all(
        0 < len(s) <= 256 and s.isalnum() and s.isascii() for s in [app_id, key]
    ):
        raise SearchError("Check your search, Adzuna app ID and key.")
    params = {
        "app_id": app_id,
        "app_key": key,
        "what": body.what.strip(),
        "results_per_page": 20,
        "content-type": "application/json",
    }
    if body.where.strip():
        params["where"] = body.where.strip()
    # Adzuna requires query credentials. Use the transport directly to avoid
    # httpx client request URL logging, redirects, cookies and proxy inheritance.
    req = httpx.Request(
        "GET",
        "https://api.adzuna.com/v1/api/jobs/ca/search/1",
        params=params,
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
    )
    try:
        async with asyncio.timeout(12), httpx.AsyncHTTPTransport(trust_env=False) as transport:
            response = await transport.handle_async_request(req)
            try:
                if response.status_code == 429:
                    raise SearchError("Adzuna rate limit reached. Try again later.")
                if response.status_code in {400, 401, 403}:
                    raise SearchError(
                        "Adzuna rejected this search. Check your credentials and query."
                    )
                if response.status_code != 200:
                    raise ValueError
                raw = bytearray()
                async for chunk in response.aiter_raw():
                    raw.extend(chunk)
                    if len(raw) > 1024 * 1024:
                        raise ValueError
                return results(json.loads(raw))
            finally:
                await response.aclose()
    except (httpx.HTTPError, TimeoutError, OSError, ValueError, RecursionError):
        raise SearchError("Adzuna search unavailable. Try again later.") from None
