"""Dayforce public careers search. Only reconcile complete, bounded snapshots."""

import ast
import json
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from urllib.parse import urlsplit

from pydantic import HttpUrl

from app.jobs.schemas import SourcePosting, plain
from app.jobs.sources import BoardError, salary_fields

MAX_PAGES = 100
MAX_BOARD_BYTES = 24 * 1024 * 1024
DayforcePosting = SourcePosting


def locations(raw):
    if isinstance(raw, str):
        # Bound parser work before interpreting Python-repr arrays from the board.
        if len(raw) > 32768 or sum(raw.count(c) for c in "[{(") > 256:
            return []
        try:
            raw = ast.literal_eval(raw)
        except (SyntaxError, ValueError, RecursionError, TypeError):
            return []
    if not isinstance(raw, list) or len(raw) > 128:
        return []
    return [item for item in raw if isinstance(item, dict)]


def timestamp(value):
    if value is None or value == "":
        return None
    instant = datetime.fromisoformat(value)
    return instant.astimezone(UTC) if instant.tzinfo else instant.replace(tzinfo=UTC)


def normalize(board, row):
    key = str(row["jobPostingId"])
    if not re.fullmatch(r"[0-9]{1,160}", key):
        raise ValueError
    countries = set()
    cities = []
    for item in locations(row.get("postingLocations")):
        country = item.get("isoCountryCode")
        if isinstance(country, str) and re.fullmatch("[a-zA-Z]{2}", country):
            countries.add(country.upper())
        city = item.get("city")
        if isinstance(city, str) and city.strip() and city.strip() not in cities:
            cities.append(city.strip())
    posted = timestamp(row.get("postingStartTimestampUTC"))
    names = ["Canada" if c == "CA" else c for c in sorted(countries)]
    places = cities or names
    label = " | ".join(places)
    # Never truncate a list of cities into a misleading single destination.
    if len(label) > 255:
        label = " | ".join(names)
        cities = []
    req = row.get("jobReqId")
    return key, DayforcePosting(
        title=row["jobTitle"],
        company=board.name,
        description=row["jobDescription"],
        url=f"{board.url}/jobs/{key}",
        location=label or None,
        locations=places if len(places) <= 100 else names,
        **salary_fields(
            row.get("salaryMin"),
            row.get("salaryMax"),
            row.get("salaryCurrency"),
            row.get("salaryPeriod"),
        ),
        posted_at=posted.date() if posted else None,
        expires_at=timestamp(row.get("postingExpiryTimestampUTC")),
        source_metadata={
            "countries": sorted(countries),
            "virtual": row.get("hasVirtualLocation") is True,
            "evergreen": row.get("isEvergreen") is True,
            "requisition_id": plain(str(req)[:160]) if isinstance(req, (str, int)) else "",
            "confirm_location": not cities,
        },
    )


class YieldBoard(Exception):
    """The worker should checkpoint this source and resume with a fresh session."""


@dataclass
class Progress:
    jobs: dict[str, DayforcePosting] = field(default_factory=dict)
    offset: int = 0
    total: int | None = None
    skipped: int = 0
    size: int = 0
    pages: int = 0
    renewed: bool = False

    def snapshot(self, board):
        # Store only normalized fields, never cookies, CSRF tokens or raw responses.
        jobs = {
            key: dict(
                job.model_dump(mode="json"),
                source_metadata=job.source_metadata,
                description_blocks=job.description_blocks,
                expires_at=job.expires_at.isoformat() if job.expires_at else None,
            )
            for key, job in self.jobs.items()
        }
        return dict(
            target=board.url,
            jobs=jobs,
            offset=self.offset,
            total=self.total,
            skipped=self.skipped,
            size=self.size,
            pages=self.pages,
            renewed=self.renewed,
        )

    @classmethod
    def restore(cls, board, saved):
        if not saved or saved["target"] != board.url:
            return cls()
        jobs = {}
        for key, row in saved["jobs"].items():
            # Already sanitized during ingestion. Never unescape posting HTML twice.
            values = dict(
                row,
                company=board.name,
                url=HttpUrl(row["url"]),
                posted_at=date.fromisoformat(row["posted_at"]) if row["posted_at"] else None,
                expires_at=timestamp(row["expires_at"]),
            )
            jobs[key] = DayforcePosting.model_construct(**values)
        return cls(
            jobs=jobs,
            **{k: saved[k] for k in ("offset", "total", "skipped", "size", "pages", "renewed")},
        )


async def preview_board(reader, client, board) -> tuple[int, list[str]]:
    """Fetch page 1 only for interactive board preview."""
    culture, namespace, code = urlsplit(board.url).path.strip("/").split("/")
    base = "https://jobs.dayforcehcm.com"
    await reader.request(client, board.url)
    body, _ = await reader.request(client, base + "/api/auth/csrf")
    auth = json.loads(body)
    token = auth.get("csrfToken") if isinstance(auth, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,4096}", token):
        raise BoardError("invalid_csrf")
    body, _ = await reader.request(
        client,
        f"{base}/api/geo/{namespace}/jobposting/search",
        headers={"X-CSRF-TOKEN": token},
        payload={
            "clientNamespace": namespace,
            "jobBoardCode": code,
            "cultureCode": culture,
            "distanceUnit": 0,
            "exactLocationOnly": False,
            "paginationStart": 0,
        },
    )
    data = json.loads(body)
    if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
        raise BoardError("invalid_response")
    count = data.get("maxCount")
    if isinstance(count, str) and re.fullmatch("[0-9]{1,9}", count):
        count = int(count)
    if type(count) is not int or count < 0:
        raise BoardError("invalid_response")
    titles = []
    for row in data["jobPostings"][:3]:
        if isinstance(row, dict) and isinstance(row.get("jobTitle"), str):
            title = plain(row["jobTitle"])[:140]
            if title:
                titles.append(title)
    return count, titles


async def fetch_board(reader, client, board, progress=None):
    # Reserve time for the final page and transaction within the worker budget.
    deadline = time.monotonic() + 14 if progress is not None else None
    state = progress or Progress()
    culture, namespace, code = urlsplit(board.url).path.strip("/").split("/")
    base = "https://jobs.dayforcehcm.com"
    await reader.request(client, board.url)
    body, _ = await reader.request(client, base + "/api/auth/csrf")
    auth = json.loads(body)
    token = auth.get("csrfToken") if isinstance(auth, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,4096}", token):
        raise BoardError("invalid_csrf")

    jobs = state.jobs
    for _ in range(state.pages, MAX_PAGES):
        body, _ = await reader.request(
            client,
            f"{base}/api/geo/{namespace}/jobposting/search",
            headers={"X-CSRF-TOKEN": token},
            payload={
                "clientNamespace": namespace,
                "jobBoardCode": code,
                "cultureCode": culture,
                "distanceUnit": 0,
                "exactLocationOnly": False,
                "paginationStart": state.offset,
            },
        )
        state.size += len(body)
        if state.size > MAX_BOARD_BYTES:
            raise BoardError("board_too_large")
        data = json.loads(body)
        if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
            raise BoardError("invalid_response")
        count = data.get("maxCount")
        if isinstance(count, str) and re.fullmatch("[0-9]{1,9}", count):
            count = int(count)
        rows = data["jobPostings"]
        if type(count) is not int or count < 0:
            raise BoardError("invalid_response")
        if state.total is None:
            state.total = count
        state.offset += len(rows)
        if (
            count != state.total
            or state.offset > state.total
            or (not rows and state.offset < state.total)
        ):
            raise BoardError("incomplete_pagination")
        previous = len(jobs)
        invalid = 0
        for row in rows:
            try:
                key, job = normalize(board, row)
            except (KeyError, TypeError, ValueError, OverflowError):
                invalid += 1
                continue
            if key in jobs:
                # Moving page boundaries can hide another row. Suppress miss aging.
                state.skipped += 1
            else:
                jobs[key] = job
        state.skipped += invalid
        if rows and not invalid and len(jobs) == previous:
            raise BoardError("incomplete_pagination")
        state.pages += 1
        if state.offset == state.total:
            if state.skipped and not jobs:
                raise BoardError("invalid_postings")
            return jobs, state.skipped
        if deadline is not None and time.monotonic() >= deadline and state.pages < MAX_PAGES:
            raise YieldBoard
    raise BoardError("incomplete_pagination")
