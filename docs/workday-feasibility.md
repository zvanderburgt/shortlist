# Workday CXS discovery notes

Workday public career sites expose an unauthenticated JSON interface at:

- List: `POST https://{tenant}.wd{N}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs`
- Detail: `GET https://{tenant}.wd{N}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{externalPath}`

## Observed constraints

- **Page size:** `limit` caps at 20 (larger values such as `limit: 50` return HTTP 400).
- **Repeated trailing pages:** Requests at `offset >= total` can return the final page again; deduplication by posting key is required to detect termination.
- **No descriptions in list responses:** Full job descriptions (`jobDescription`) and `startDate` require per-posting detail requests.
- **Aggressive rate limiting:** Rapid requests return HTTP 429; `Boards` enforces per-host crawl spacing and `Retry-After` cooldowns.

## Shortlist ingestion safeguards (`backend/app/jobs/workday.py`)

1. **Opt-in follow only:** Never add Workday boards to `employers.json`. Users follow explicit `*.wd{N}.myworkdayjobs.com/{site}` boards and can scope large boards with `?q=...` (mapped to `searchText`).
2. **Board size cap (`MAX_TOTAL = 100`):** Page 1 rejects `total > 100` with `board_too_large` so a 2,000-job tenant cannot monopolize the single-concurrency worker.
3. **Known-ID skip & durable continuation:** `discovery.py` passes stored `external_id`s for the board; known IDs refresh `last_seen_at` without re-fetching details. Unknown jobs fetch details up to an internal 14-second deadline, commit fetched rows with `complete=False`, and requeue until complete.
4. **No detail fetches during discovery preview:** `finder.py` calls `workday.preview_board()`, which reads list page 1 only.
