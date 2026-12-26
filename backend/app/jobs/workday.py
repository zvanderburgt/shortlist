"""Workday public CXS careers API. Bounded list + delta detail ingestion."""

import json
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

from app.jobs.schemas import SourcePosting, plain
from app.jobs.sources import BoardError, posted_date

MAX_TOTAL = 100
PAGE_SIZE = 20
MAX_PAGES = 10
MAX_BOARD_BYTES = 10 * 1024 * 1024
BAD_PATH_ESCAPE = re.compile(r"%(?:2f|5c|2e|00)", re.IGNORECASE)
KEY_PATTERN = re.compile(r"[A-Za-z0-9_.-]{1,160}")


@dataclass
class WorkdayState:
    pending: int = 0
    fetched: int = 0
    complete: bool = False


def parse_board_url(url: str) -> tuple[str, str, str, str]:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    tenant = host.split(".", 1)[0]
    site = parts.path.strip("/")
    query = ""
    for k, v in parse_qsl(parts.query, keep_blank_values=False):
        if k == "q":
            query = v
            break
    return host, tenant, site, query


def _valid_external_path(path) -> tuple[str, str] | None:
    if (
        not isinstance(path, str)
        or not path.startswith("/job/")
        or len(path) > 512
        or ".." in path
        or "?" in path
        or "#" in path
        or BAD_PATH_ESCAPE.search(path)
    ):
        return None
    key = path.rstrip("/").rsplit("/", 1)[-1]
    if not key or ".." in key or not KEY_PATTERN.fullmatch(key):
        return None
    return path, key


def _work_mode(value) -> str | None:
    mode = str(value or "").lower().replace("-", "").replace("_", "").replace(" ", "")
    if mode in {"remote", "hybrid", "onsite"}:
        return mode
    return None


def _safe_link(raw, host: str, fallback: str) -> str:
    if isinstance(raw, str):
        parts = urlsplit(raw)
        if (
            parts.scheme == "https"
            and (parts.hostname or "").lower() == host
            and not parts.username
            and not parts.password
        ):
            return raw
    return fallback


def normalize_detail(board, host: str, site: str, ext_path: str, list_row: dict, detail: dict):
    info = detail.get("jobPostingInfo")
    if not isinstance(info, dict):
        raise ValueError("missing jobPostingInfo")
    title = info.get("title") or list_row.get("title")
    description = info.get("jobDescription")
    if not isinstance(title, str) or not isinstance(description, str):
        raise ValueError("missing title or description")
    labels = [
        info.get("location"),
        *(
            info.get("additionalLocations")
            if isinstance(info.get("additionalLocations"), list)
            else []
        ),
        list_row.get("locationsText"),
    ]
    locations = list(
        dict.fromkeys(p.strip() for p in labels if isinstance(p, str) and p.strip())
    )
    fallback_url = f"https://{host}/{site}{ext_path}"
    link = _safe_link(info.get("externalUrl"), host, fallback_url)
    metadata = {}
    req = info.get("jobReqId")
    if isinstance(req, (str, int)) and str(req).strip():
        metadata["requisition_id"] = plain(str(req))[:160]
    country = info.get("country")
    if isinstance(country, dict):
        code = country.get("alpha2Code")
        if isinstance(code, str) and re.fullmatch(r"[A-Za-z]{2}", code):
            metadata["countries"] = [code.upper()]
    return SourcePosting(
        title=title,
        company=board.name,
        description=description,
        url=link,
        location=locations[0] if locations else None,
        locations=locations[:100],
        work_mode=_work_mode(info.get("remoteType")),
        posted_at=posted_date(info.get("startDate")),
        source_metadata=metadata,
    )


async def preview_board(reader, client, board) -> tuple[int, list[str]]:
    """Fetch list page 1 only (zero detail calls) for interactive board preview."""
    host, tenant, site, query = parse_board_url(board.url)
    cxs = f"https://{host}/wday/cxs/{tenant}/{site}"
    body, _ = await reader.request(
        client,
        f"{cxs}/jobs",
        payload={"appliedFacets": {}, "limit": PAGE_SIZE, "offset": 0, "searchText": query},
    )
    data = json.loads(body)
    if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
        raise BoardError("invalid_response")
    total = data.get("total")
    if type(total) is not int or total < 0:
        raise BoardError("invalid_response")
    titles = []
    for row in data["jobPostings"][:3]:
        if isinstance(row, dict) and isinstance(row.get("title"), str):
            title = plain(row["title"])[:140]
            loc = plain(str(row.get("locationsText") or ""))[:60]
            if title:
                titles.append(f"{title} · {loc}" if loc else title)
    return total, titles


async def fetch_board(reader, client, board, *, known=None, state: WorkdayState | None = None):
    # Reserve time for the final transaction within the 18s per-source budget.
    deadline = time.monotonic() + 14 if state is not None else None
    host, tenant, site, query = parse_board_url(board.url)
    cxs = f"https://{host}/wday/cxs/{tenant}/{site}"
    total_bytes = 0
    total = None
    offset = 0
    ordered: dict[str, tuple[str, dict]] = {}
    skipped = 0
    stable_total = True

    for _ in range(MAX_PAGES):
        body, _ = await reader.request(
            client,
            f"{cxs}/jobs",
            payload={
                "appliedFacets": {},
                "limit": PAGE_SIZE,
                "offset": offset,
                "searchText": query,
            },
        )
        total_bytes += len(body)
        if total_bytes > MAX_BOARD_BYTES:
            raise BoardError("board_too_large")
        data = json.loads(body)
        if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
            raise BoardError("invalid_response")
        if total is None:
            raw_total = data.get("total")
            if type(raw_total) is not int or raw_total < 0:
                raise BoardError("invalid_response")
            if raw_total > MAX_TOTAL:
                raise BoardError("board_too_large")
            total = raw_total
        elif "total" in data and data["total"] != total:
            stable_total = False
        rows = data["jobPostings"]
        if not rows:
            if offset < total and not ordered:
                raise BoardError("incomplete_pagination")
            break
        previous = len(ordered)
        invalid = 0
        for row in rows:
            if not isinstance(row, dict):
                invalid += 1
                continue
            parsed = _valid_external_path(row.get("externalPath"))
            if parsed is None:
                invalid += 1
                continue
            ext_path, key = parsed
            ordered.setdefault(key, (ext_path, row))
        skipped += invalid
        offset += len(rows)
        # Workday repeats the final page when offset >= total; stop on zero new keys.
        if not invalid and len(ordered) == previous:
            break
        if offset >= total:
            break

    # An empty or repeated page can end a scan early. Its valid sightings are useful,
    # but only the advertised number of distinct IDs proves a complete snapshot.
    if state is not None:
        state.complete = stable_total and len(ordered) == total
        if not state.complete:
            skipped = max(skipped, total - len(ordered), 1)

    # shortcut: known Workday jobs skip detail re-fetch; refresh if edits matter.
    known_ids = known or set()
    jobs: dict[str, SourcePosting | None] = {}
    unknown: list[tuple[str, str, dict]] = []
    for key, (ext_path, row) in ordered.items():
        if key in known_ids:
            jobs[key] = None
        else:
            unknown.append((key, ext_path, row))

    for index, (key, ext_path, row) in enumerate(unknown):
        if deadline is not None and time.monotonic() >= deadline:
            state.pending = len(unknown) - index
            break
        body, _ = await reader.request(client, f"{cxs}{ext_path}")
        total_bytes += len(body)
        if total_bytes > MAX_BOARD_BYTES:
            raise BoardError("board_too_large")
        try:
            detail = json.loads(body)
            if not isinstance(detail, dict):
                raise ValueError("invalid detail")
            jobs[key] = normalize_detail(board, host, site, ext_path, row, detail)
            if state is not None:
                state.fetched += 1
        except (ValueError, KeyError, TypeError, AttributeError):
            skipped += 1

    pending = state.pending if state is not None else 0
    if skipped and not jobs and not pending:
        raise BoardError("invalid_postings")
    return jobs, skipped
