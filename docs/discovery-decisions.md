# Discovery decisions and scheduling

**Status** — Finalized implementation plan for the [Phase 2 follow-up](../PLAN.md#phase-2--automated-discovery-and-morning-digest). Steps 1–6 implement the opt-in Dayforce adapter, editable criteria, private presets, discovery decisions, manual scoring confirmations, historical gaps, application package tracking, independent schedules, decision filters, separate Watch digest sections and authenticated read-only access during model setup. Step 7 recommends manual intake for [LinkedIn](linkedin-feasibility.md) and [Trakstar Hire](trakstar-feasibility.md). Step 8 completed [local release checks](discovery-resources.md) and added resumable Dayforce paging. Verify the deployed worker limits before rollout.

Shortlist should explain why a posting is worth pursuing, keep uncertain opportunities available for human review and show which skills recur across eligible jobs. The Hermes scanners supply the reference cases. Shortlist retains its PostgreSQL-backed discovery worker, duplicate groups, verified claims, ranking and human-controlled tailoring.

## What the user sees

1. In **My Profile**, load the software development preset or start with custom criteria. Edit the rules, save a named personal preset and activate the chosen criteria.
2. In **Sources**, follow an employer by entering its supported board URL. Set a schedule for a board or source, or inherit the existing schedule.
3. In **Jobs**, filter by Match, Watch or Reject independently of Inbox, Saved and Dismissed. Inspect the reason, location warnings, stack hits, gaps and existing fit breakdown.
4. Review new matches and a separate Watch section in the morning digest. Watch email is opt-in. Explore historical gaps and filter to skills still missing.
5. Paste a job or select **Score with Fast**. Review any hard-rule warnings and choose whether to continue. The first saved tailoring draft marks the package as built.

Upgrades preserve current source selection, scheduling, fit calculations and digest behaviour for profiles without active criteria. Dayforce requires an explicit follow. Never add it to the default employer catalog or ship personal criteria, application records or vault paths.

## Decision contract

Keep four independent concepts visible throughout the API and UI.

| Concept | Meaning | Owner |
| --- | --- | --- |
| Decision | Match, Watch or Reject with reasons | Local evaluator |
| Fit | Existing numeric discovery estimate, optionally refined by embeddings | Ranking worker |
| Review | Inbox, Saved or Dismissed | User |
| Handling | Already scored, package built, or possible external package | Job, variant and external records |

### Criteria and presets

Store a typed, versioned criteria object under `CandidateProfile.preferences_json`. Use the existing profile fields for blocked employers, blocked terms, dealbreakers, level bounds, work modes and location preferences. Keep `User.matching` dedicated to embeddings and `User.discovery_preferences` dedicated to sources and scheduling.

Provide a built-in software development template plus private named presets. Support create, load, rename, update, duplicate and delete. Loading copies the settings into an editable form. Saving the active profile takes a snapshot. Editing or deleting a preset later leaves that snapshot unchanged. Preserve it through guided and full profile edits. Exclude credentials, claim text, handled jobs and schedules from presets.

Validate pattern groups, named skills, region rules and thresholds on save. Reject invalid expressions, empty core sets and inconsistent thresholds. Bound pattern counts, lengths and execution cost using a restricted or time-limited regex engine. Compile once per evaluation context. Show field-level errors and keep the last valid configuration.

### Evaluation order

Use one local evaluator for discovered postings and manual preflight. Evaluate sanitized text. Record a stable primary reason code, supporting rule IDs, additional applicable reasons and confirmation notes. Avoid parsing English reason strings in queries.

1. **Existing exclusions.** Apply blocked employers, terms, dealbreakers and the existing posting-age rule. Explicit expiry is a listing availability check.
2. **Title discipline.** Require an include match when configured. Exclusions win. Match the title alone, with word boundaries for short tokens such as `intern`, `Sr.`, `III` and `IV`.
3. **Level.** Recognize configured ranges such as “Intermediate to Senior” when they include a permitted level. A range exception applies only to the relevant level check. Preserve unrelated exclusions. A missing model extraction cannot rescue a rejected title. A single inferred senior label must not erase an explicit qualifying range.
4. **Mandatory requirements.** Check title and description for configured requirements such as mandatory Protected B clearance or bilingual French and English. Test preferred, optional and negated wording separately.
5. **Geography and work mode.** Reconcile structured provider facts, explicit restrictions and profile preferences using the rules below.
6. **Gap evidence.** Record requested skills missing from verified evidence for every posting that clears the preceding eligibility gates, including zero-core rejects.
7. **Stack coverage.** Calculate the decision locally. Retain any earlier mandatory rejection or eligibility uncertainty.

### Geography and commute

| Evidence for a Canadian search | Result |
| --- | --- |
| Explicit foreign-only restriction, including Remote US only | Reject even when marked virtual |
| Virtual posting with unclear Canadian eligibility | Watch with an eligibility warning |
| Blank or Canada-only location | Continue with a confirmation flag. Infer neither a local office nor remote work |
| Explicit Canadian or Ontario remote eligibility | Skip commute checks if remote work is allowed |
| Named onsite or hybrid location under strict region rules | Accept an allowed location, reject confirmed out-of-band locations |
| Multiple locations | Evaluate alternatives individually and show which location qualified |

An unclear virtual posting stays Watch even when its stack score qualifies for Match. A blank non-virtual location alone does not force Watch. Keep explicit country restrictions distinct from a list of office countries.

Start with a user-editable, measured city allowlist. Normalize aliases, punctuation and province names. For the Elmira 30-minute reference case, Kitchener (23 minutes) and Fergus (29) qualify, while Guelph (35) and Cambridge (42) fall outside the band. These are reference measurements, not default locations for every user.

For hybrid and onsite discovery, start with the setup locations and hometown, not a remote or virtual tag. A commute radius adds nearby offices in the home province using the offline GeoNames estimate. It does not override a province boundary or exclude a city explicitly selected in setup. An enabled strict city list can narrow that selection further. Manual commute overrides and distance-based scoring remain soft. No routing service receives the user's location.

### Stack decisions and existing ranking

Count each configured skill once across the title and description. The software development reference uses eight core skills (C#, .NET, ASP.NET Core, REST APIs, React, TypeScript, SQL Server and Azure) and 17 adjacent patterns in the supplied configuration. The adjacent contribution saturates at ten hits.

```text
stack_score = round(100 × (0.72 × core_hits / configured_core_count
                          + 0.28 × min(adjacent_hits / 10, 1)))
```

| Eligible posting under the reference preset | Decision |
| --- | --- |
| At least four core hits and score at least 55 | Match |
| At least two core hits below either match threshold | Watch — partial overlap |
| Exactly one core hit | Watch — thin stack signal, human review |
| Zero core hits | Reject — no core overlap |

Apply the one-hit rule regardless of fit or embedding similarity. A D2L-style “C++, C# or Java” posting scores 9 with one core hit and no adjacent hits. It remains Watch. Missing or invalid descriptions are ingestion failures and must not appear as genuine zero-hit results.

Keep discovery's 45/35/12/8 role, evidence, location and mode weights. Preserve the optional top-32 semantic comparison and 75% rules / 25% similarity blend. Store the local decision and rules result before optional model work. Only eligible groups enter semantic matching. Embeddings can reorder results without changing decisions. Keep `fit = -1` for filtered results and null for pending estimates. Preserve the separate manual baseline and immutable JobScore history.

### Manual scoring and overrides

Offer a local preflight for both paste and Score with Fast. Show the specific warnings and **Cancel** or **Score anyway** before spending tokens. Cancellation creates no Job. Recheck supplied facts and extracted facts on the server. If extraction reveals a new conflict, request confirmation before saving, reusing the extraction for that attempt. Bind confirmation to the owner, posting, criteria version and acknowledged reasons.

Save the original reasons, effective outcome and explicit acknowledgement in `JobScore.breakdown_json`. An override allows the manual baseline to run. It leaves discovery decisions, verification requirements, model budgets and export safeguards intact. Return an existing canonical Job snapshot on repeat submission.

### Historical gaps and handled postings

- Compare named gap patterns against verified claim text and aliases grounded in those claims. A configured alias alone proves nothing. Never treat a preset, draft claim or another user's evidence as a skill.
- Capture the original missing skills and date. Count distinct groups per skill over a selected first-observation window, including expired listings. The **Still missing** filter checks current verified evidence without rewriting history. Preserve stable skill identifiers and the original matching definition across preset edits.
- Expose a scoped `GET /api/sources/gaps` with date range, limit, still-missing filter, counts and examples. Include top gaps in the in-app report. Keep personalized details out of default email.
- Reuse the existing owner-scoped canonical Job join across all copies of a group. A scored Job leaves the discovery inbox. Its first persisted draft marks it built. An export retains that status. Neither event establishes submission.
- Support reviewed import and removal of external package records. Suppress exact canonical URLs or posting IDs scoped to the provider and board. Flag company/title phrase matches for review while preserving visibility and assessment. A dismissal is reversible and never marks a package built.

## Dayforce ingestion

Accept a validated HTTPS board root such as `https://jobs.dayforcehcm.com/en-US/mydayforce/alljobs`. Preserve culture, namespace and board code. Start with explicitly supported Dayforce hosts and validate additional hosts before enabling them. Reject unsafe authorities, path traversal and oversized canonical roots. The current board URL column allows 220 characters.

1. Use an isolated, short-lived HTTP session for each board. GET the careers root for cookies, then GET `/api/auth/csrf` for `csrfToken`.
2. POST to `/api/geo/{namespace}/jobposting/search` with `X-CSRF-TOKEN`. Preserve the exact JSON keys `clientNamespace`, `jobBoardCode`, `cultureCode`, `distanceUnit`, `exactLocationOnly` and `paginationStart`.
3. Start at offset zero. Expect batches of 25, advance by the actual returned count and validate progress against `maxCount`. Detect repeated pages, premature empty pages, inconsistent totals and excessive requests. Deduplicate by `jobPostingId`.
4. Build the posting URL from the validated board root and posting ID. Normalize title, description and start date through the existing posting schema. Its `plain()` helper already unescapes HTML before removing markup. Preserve requisition ID, evergreen flag, virtual flag and country codes separately from the manual posting payload.
5. Accept a list or a bounded Python literal in `postingLocations`. Validate size, nesting and item shape before trusting the result. Use `ast.literal_eval` for literal strings. Retain country-only precision and flag missing or malformed evidence.
6. Parse `postingExpiryTimestampUTC` as a UTC instant. A copy is active while it has fewer than three misses and no elapsed explicit expiry. Apply that predicate to ranking, inbox, saved links, digest and matching previews. A group remains available while another copy is active.

Apply robots checks, public-address validation, redirect rejection, cooldowns and response caps to every request, including POST. Keep tokens, cookies and remote bodies out of reports. A 403 can indicate incorrect fields. Allow at most one fresh session retry, then report a safe error. Honour 429 cooldowns.

Fetch complete search snapshots initially. Use conditional requests only if a validator covers the entire search result. A careers-page validator is insufficient. Reuse unchanged evaluations locally. Failed, truncated or skipped snapshots must never advance missing counters. Preserve per-source transactional checkpoints. Measure the current 18-second source budget, 40-second yield point, 90-second worker timeout and 256 MiB worker ceiling. If paging needs multiple attempts, stage progress durably and reconcile missing IDs only after completion.

## Independent schedules and recovery

Support daily and weekday schedules with a local time and IANA zone. Resolve board override, then provider or feed override, then existing daily default. Explicitly disabled sources and followed-only restrictions take priority. Distinguish inheriting a schedule from pausing it. Show the effective schedule and next run in Sources.

Keep PostgreSQL authoritative. Under the owner lock, collect due targets, persist the work and advance their cursors atomically. Deduplicate simultaneous targets by canonical board or feed identity. Record the selected targets in a stable run manifest so retries resume by identity even if catalog order changes. Recheck disabled or removed sources before fetching.

Preserve the one-active-run-per-owner constraint. Persist due work that arrives during a running or ranking-only request for the next dispatch. Never advance a cursor and lose the work through run coalescing. Manual Run now covers enabled selections. Rank existing jobs performs no fetch. Only searched sources can accumulate misses. Preserve DST handling, one catch-up after downtime and interrupted-attempt recovery. Redis delivers identifiers only.

## Storage and upgrades

Additive Alembic sequence after [0012_digests](../backend/alembic/versions/0012_digests.py). Follow [ORM conventions](../backend/app/db/models.py) for UUIDs, timezone-aware timestamps and JSON with a PostgreSQL JSONB variant. Every new owned table has a non-null cascading user foreign key.

| Revision | Change | Constraints and purpose |
| --- | --- | --- |
| 0013 | Add nullable listing fields `expires_at`, `source_metadata`, `decision`, `decision_detail`, `decision_hash`, `evaluated_at` | Restrict decisions to match/watch/reject or null. Index owner, decision and first-seen time. Keep reasons, hits, stack score, warnings and evaluator version in detail. |
| 0014 | Add `criteria_presets` | Unique normalized name per owner, versioned rules JSON, timestamps and revision for concurrent edits. Active criteria use existing profile JSON. |
| 0015 | Add `listing_gaps` and `handled_postings` | Unique owner/group/skill observation with original definition and first/last observation times. Index by owner, skill and date. Constrain external entries by match type and deduplicate imports per owner. |
| 0016 | Add `source_schedules` and durable pending targets | Unique owner/target schedule, recurrence, zone, enabled state and next due time. Index due work. Store queued target identities and due times idempotently. Reuse DiscoveryRun report JSON for the frozen manifest and checkpoints. |
| 0017 | Add nullable `discovery_runs.dayforce_progress` | Keep normalized postings and pagination state separate from the user-visible report. Resume with a fresh session. Clear staging on completion or terminal failure. |

Retain the existing global schedule and cursor as the inherited default. Add the Watch email option to digest preferences with a false default. Older digest snapshots remain readable. No changes are required to embedding credentials, review states or immutable resume variants.

Use the current deterministic group representative order (misses, first seen, ID) for active copies. Reevaluate when the representative changes. Persist consistent results across copies and upsert gap observations transactionally. Fingerprint normalized input, provider facts, effective criteria, evaluator version, aliases and verified evidence. Claim edits can occur without a profile version increment. Recheck age and expiry independently of the fingerprint. Guard against stale writes during profile edits.

Backfill enabled profiles in bounded worker batches. Preserve original first-seen dates, saved decisions and snapshots. Do not invent historical observations for periods before evaluation. Verify backup and restore before rollout. Downgrade removes new tables and fields and loses their new data. Use the documented pre-upgrade backup for full recovery.

## Implementation order and module changes

Paths below are relative to the repository root. Estimates cover this follow-up separately from the original Phase 2 budget.

| Step | Modules and changes | Estimate |
| --- | --- | --- |
| 1. Dayforce | Update `backend/app/db/models.py` and `backend/alembic/versions/` alongside each schema change. Extend `backend/app/jobs/sources.py` (`Source`, `HOSTS`, `Board.board_root`), `boards.py` (`Boards.read`, `fetch`) and new `dayforce.py`. Extend `discovery.store_board()` for metadata and expiry. Preserve `matching.bucket()` and `similar()`. | 5–7 h |
| 2. Criteria | Add `backend/app/jobs/criteria.py` for validation and the editable template. Extend `backend/app/resume/schemas.py` and `backend/app/api/profile.py` for profile and preset CRUD. Add the editor and preset controls in `frontend/src/Profile.tsx` and types in `api.ts`. | 9–13 h |
| 3. Evaluation | Add `backend/app/jobs/decisions.py`. Share gates through `scoring.hard_rules()` and geography through `commute.py`. Update `ranking.context()`, `estimate()` and `rank()`. Add preflight and override handling to `backend/app/api/jobs.py`, `backend/app/jobs/schemas.py` and `frontend/src/Jobs.tsx`. | 6–9 h |
| 4. Gaps and handling | Add `backend/app/jobs/gaps.py` and `handled.py`. Share group exclusions across ranking, workspace and digest. Use draft records created by `backend/app/api/variants.py`. Add owner-scoped reports and external record management in `backend/app/api/sources.py`. | 5–8 h |
| 5. Scheduling | Extend `backend/app/jobs/sources.py` and `discovery.py` (`selected`, `pending`, `queue_run`, `check_sources`). Update `backend/app/api/sources.py` and `frontend/src/Sources.tsx` and `Discovery.tsx`. Fix bulk board-name inference to use the namespace instead of the culture. | 5–8 h |
| 6. Workspace and digest | Update `backend/app/jobs/workspace.py`, `digest.py`, `mail.py`, `backend/app/api/digests.py`, `frontend/src/Inbox.tsx` and `Digest.tsx`. Add decision filters before pagination, Dayforce source selection, warnings, gap reports and separate Watch counts. Address outage access in `backend/app/main.py` and `frontend/src/App.tsx`. | 7–10 h |
| 7. Source feasibility | Review LinkedIn and Trakstar separately against the sourcing constraints in [PLAN.md](../PLAN.md). Document available authorized interfaces, terms and robots restrictions, completeness, rate limits, stable identifiers, maintenance and a go/no-go recommendation for each. | 2–3 h |
| 8. Release | Run integration and ranking regressions, compare synthetic Hermes cases, measure worker resources and document setup, privacy and recovery in [README.md](../README.md). | 4–6 h |

**Total estimate — 43–64 hours.** The estimate covers feasibility reviews only for LinkedIn and Trakstar. Keep LinkedIn manual during review. The reference Trakstar adapter returns titles without descriptions. Require a separate decision before adding either provider. Live routing is deferred.

### Workspace and delivery safeguards

- Preserve the earliest group discovery time for digest windows. Count only eligible Match groups meeting the existing minimum fit in the match section. Show Watch independently of that threshold. Exclude rejected, reviewed and handled groups from new recommendations. A later duplicate must not reannounce a group.
- Let users opt into a separate Watch email section. Handle Watch-only windows when enabled. Preserve delivery deduplication, empty-report preferences, SMTP privacy settings and immutable scheduled snapshots.
- The current API mounts discovery routes behind `configured`, and the frontend redirects to provider setup when model readiness fails. Expose only the authenticated local reads needed for stored results and reports during an outage. Preserve user isolation, setup requirements for model operations and all budget checks. Never require Fast, Deep or embeddings to calculate Watch.

## Verification and release criteria

Use synthetic, sanitized fixtures and mocked network responses. Add tests with each step. The paths in this table are under [backend/tests](../backend/tests/) unless otherwise indicated.

| Test area | Required coverage |
| --- | --- |
| `test_sources.py`, `test_boards.py`, new `test_dayforce.py` | Root and posting URLs, hostile hosts, cookies and CSRF isolation, exact POST body, offsets, duplicate pages, malformed literals, escaped HTML, expiry, 403, 429, robots, redirects, byte caps and partial retrieval. Confirm no default Dayforce requests. |
| New `test_decisions.py`, `test_preferences.py`, `test_jobs.py` | Preset ownership and copy semantics, invalid patterns, title boundaries, seniority bands, mandatory versus optional language, region cases, preflight cancellation, acknowledged overrides and newly extracted conflicts. |
| `test_ranking.py`, `test_workspace.py`, `test_connection.py` | Legacy scores, no hard-filter leaks, existing NDCG@5 ≥ 0.80, Watch during model failures and budget exhaustion, authenticated outage reads, review independence and cross-user denial. |
| `test_coverage.py`, new `test_gaps.py` and `test_handled.py`, `test_variants.py` | One group across boards, separate IDs on one board, expiry and reappearance, stable first seen, evidence revocation, historical gaps, repeated imports, phrase warnings, exact suppression and first-draft status. |
| `test_discovery.py`, `test_digests.py` | Daily and weekday overrides, DST, simultaneous due targets, run overlap, restart and Redis loss, no aging of unsearched sources, Watch-only delivery, duplicate prevention and old snapshot rendering. |
| `test_models.py` and PostgreSQL integration | Update the exact table inventory and Alembic head assertions. Exercise fresh install, populated upgrade from 0012, downgrade, re-upgrade, owner constraints and schema comparison on PostgreSQL with pgvector. SQLite metadata tests alone cannot validate migrations. |

### Reference cases for acceptance

| Input | Expected outcome |
| --- | --- |
| Internal Platforms Engineer Sr. | Reject for level. “Internal” does not match “intern”. |
| Intermediate to Senior Software Developer | Pass the title and level gates |
| French preferred or clearance explicitly unnecessary | No mandatory-requirement rejection |
| Three core hits and ten adjacent hits | Watch at 55 because the core minimum is unmet |
| Four core hits and six adjacent hits | Watch at 53 |
| Four core hits and seven adjacent hits | Match at 56 |
| One core hit with high semantic similarity | Watch, thin stack signal |
| Zero core hits with Kotlin and AWS and no verified evidence | Reject for overlap, record both gaps |
| The same group across two boards and three runs | One observation per gap, one digest appearance |
| Virtual with a foreign office and no explicit eligibility restriction | Watch pending confirmation |
| Remote US only | Reject even if marked virtual |
| External company/title phrase match | Visible with a warning and unchanged assessment |

Extend Vitest coverage under [frontend/src](../frontend/src/) for profile presets, board import, schedules, warning overrides, review filters, digest settings and provider outages. Run backend Ruff and pytest, frontend tests and production build, and the [upgrade helper suite](../tests/test_upgrade.py). Exercise a real PostgreSQL restore using the [restore drill](../scripts/test-restore.sh). Record resource measurements against the existing single-worker limits.

Release only after repeat runs preserve group counts, first-seen dates and historical observations, existing profiles retain their rankings, and a failed board or model cannot erase reviewable results.
