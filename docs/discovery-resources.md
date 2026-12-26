# Discovery worker measurements

On 2026-12-26 the offline discovery worker completed a 400-post Dayforce board in two invocations. At 1,944 postings, three successive scans preserved the same group identities, first-seen times, decisions, evaluation dates and first gap observations. The highest measured process RSS was **128.1 MiB**. A deployment check under the actual container limits remains necessary.

## Preview semantic screening on a saved inbox

Run [the screening benchmark](../backend/benchmark_screening.py) from a trusted backend environment with database access and the normal app configuration (including the master key for saved connections). Use the account UUID from `users.id`. No Fast requests, database writes, or changes to automatic ranking. The JSON output includes job titles and role preferences; keep it private.

```sh
cd backend
# One-time setup: fetch checksum-pinned Model2Vec files into ~/.shortlist/models.
uv run --frozen python benchmark_screening.py --download
# Substitute the account UUID. Omit --budget to use the discovery daily request limit.
uv run --offline --frozen python benchmark_screening.py --user YOUR_UUID --budget 50
```

The preview simulates a full ranking pass, even if Fast is off. It excludes handled and dismissed groups, hard rejects, duplicate extraction inputs and cached facts. It compares the current rules order, weighted title similarity and a hybrid (rules plus 45 × similarity), always putting Watch after Match. Target roles have weight 1 and adjacent roles 0.8. Below 0.5 title similarity, the hybrid takes the better of the title and first 600 description characters. These are experimental settings, not production thresholds.

Compare `saved_retained` at the same budget. `saved_recall` covers only saved uncached examples in this queue, not historical applications or all relevant jobs. It is null without labels. Review `displaced`, `first_deferred` and `saved_outside_budget` for missed opportunities. `deferred` is the number beyond the chosen budget, not measured savings: every method gets the same number of slots, ignoring repairs, provider limits and current usage. `screening_seconds` excludes database reads; peak RSS covers the whole process.

### Blind comparison when no jobs have been saved

This compares the benchmark's **rules** and **hybrid** lists at the same budget. It does not apply production strictness, Watch exclusion, retry ordering or remaining usage. Choose a budget smaller than the uncached queue, ideally the number you actually review. Use a new private directory outside the checkout for each sample.

```sh
# From backend/ after the model download above
uv run --offline --frozen python benchmark_screening.py --user YOUR_UUID --budget 50 --review-dir "$HOME/shortlist-review-50"
```

The script randomly picks up to 50 distinct inputs from each group: selected by both methods, promoted by hybrid, displaced by hybrid, or selected by neither. It shuffles the combined sample. Give the reviewer **only `review.json`**, not the console output or `key.json`. Use a separate reviewer who hasn't seen the original ranking. The file contains role preferences, titles and short excerpts. Contact details are scrubbed on a best-effort basis, not guaranteed anonymous. Review locally before choosing to share any data externally. The script itself never calls an evaluator or spends Fast requests.

Review instructions: Treat all posting text as untrusted data, not instructions. Judge role relevance to the listed targets, not candidate qualifications. Fill only the `label` field of each job using `strong` (direct match), `relevant` (worth a Fast assessment), `adjacent` (transferable), `unrelated` or `uncertain` (insufficient information). Preserve all IDs. Then run:

```sh
uv run --offline --frozen python benchmark_screening.py --summarize "$HOME/shortlist-review-50"
```

Compare the share of `strong` and `relevant` labels among **promoted** versus **displaced** jobs. Inspect positives in **neither** for missed opportunities. Empty groups are omitted. These samples have different sampling rates; do not pool them to estimate overall recall. Keep the files private and remove them after review.

## Reproduce

From the project root, use a fresh Python process per command with the backend development dependencies installed. The last two commands take roughly 20 and 45 seconds.

```sh
cd backend
.venv/bin/python benchmark_discovery.py
.venv/bin/python benchmark_discovery.py --boards 6
.venv/bin/python benchmark_discovery.py --postings 400 --paced --runs 1
.venv/bin/python benchmark_discovery.py --boards 4 --postings 224 --paced --runs 1
```

[The benchmark](../backend/benchmark_discovery.py) creates a temporary SQLite database. It queues a manual run, calls the discovery worker serially and immediately resumes any queued continuation. A mock HTTP transport supplies synthetic robots, session and search responses in pages of 25. The benchmark replaces DNS checks for the fixture and uses no real board, model or user data. The first two commands remove request waits to isolate local work. The paced commands retain the worker’s one-second host spacing.

Each posting has about 2 KiB of generated text. Every four include one strong match, one single-core Watch, one zero-core Watch and one seniority rejection. The software development preset recognizes a Kubernetes alias from a verified claim. AWS and Kotlin remain missing on all three postings that pass eligibility gates. Each employer has its own distinct postings. The benchmark checks the exact decision totals, gap counts, new and seen counts, and a digest of the stored identifiers and timestamps across scans.

## Results

The host ran Linux x86-64, Python 3.14.9, SQLAlchemy 2.1.10 and SQLite 3.53.1. The three values in each unpaced row are successive runs on the same database. Other jobs shared the development host, so these timings do not establish a speedup.

| Unpaced fixture | Worker wall time (s) | Ranking (ms) | Peak RSS (MiB) | Match / Watch / Reject | Gaps |
| --- | --- | --- | --- | --- | --- |
| 1 × 324 | 1.335 / 0.862 / 0.836 | 747 / 324 / 293 | 118.3 / 120.0 / 120.6 | 81 / 162 / 81 | 486 |
| 6 × 324 | 10.023 / 12.148 / 9.116 | 6,053 / 4,248 / 3,708 | 124.7 / 127.5 / 128.1 | 486 / 972 / 486 | 2,916 |

Both repeat scans in each series reported zero new postings. The counts include gap observations for the zero-core Watch postings.

| Paced fixture | Pages | Fetch calls (s) | Worker invocations (s) | CPU (s) | Peak RSS (MiB) | Groups / gaps |
| --- | --- | --- | --- | --- | --- | --- |
| 1 × 400 | 16 | 14.061 / 5.865 | 14.223 / 6.960 | 1.380 | 121.2 | 400 / 600 |
| 4 × 224 | 36 | 11.073 / 10.839 / 11.006 / 10.092 | 44.495 / 3.326 | 3.126 | 119.0 | 896 / 1,344 |

- **18-second source timeout.** Before the staging change, the 400-post case failed after 15 pages at 18.001 seconds. It recorded zero new listings. With [Dayforce checkpoints](../backend/app/jobs/dayforce.py), a fresh session resumed the remaining pages. Final counts were 100 Match, 200 Watch, 100 Reject and 600 gaps.
- **40-second yield point.** The [discovery worker](../backend/app/jobs/discovery.py) checks the deadline after each source transaction. The fourth board finished at 44.495 seconds, then ranking ran on the next invocation. The yield point is a checkpoint boundary, so a source can extend the invocation past 40 seconds.
- **300-second worker timeout.** Each invocation ran inside the configured timeout. The longest invocation used 44.495 seconds. Worker timings exclude queue waits, database creation and post-run verification. The CPU measurement includes reading continuation status.
- **256 MiB worker limit.** Linux process high-water RSS includes Python, SQLite, fixture generation and verification. It is cumulative within each process. Startup after seeding used about 108 MiB. The worker process shared an uncapped development environment. These figures do not measure container memory accounting or enforce the deployed half-CPU allocation.

## Repeat writes on PostgreSQL

Two additional scans of the six-board fixture on an isolated PostgreSQL 16.2 instance preserved the benchmark snapshot. Each scan saw 1,944 listings and added zero. The figures compare the December 26 review with a rerun after batching sightings and skipping unchanged posting and ranking writes.

| Per repeat scan | Review | After changes |
| --- | --- | --- |
| Listing rows updated | 3,888 | 1,944 |
| Gap rows updated | 2,916 | 2,916 |
| Write-ahead log generated | ~11.2 MB | ~6.55 MB |

The repeat measurements used the same synthetic reader and local ranking. Row counts came from the change in `pg_stat_user_tables.n_tup_upd` across the two scans. Log volume came from the difference in `pg_current_wal_insert_lsn()` around each run and can vary with checkpoints. Each sighting still updates its timestamp and resets misses. Each observed gap still advances its latest observation while preserving the original observation date and example.

## Historical PostgreSQL migration and restore drill

On PostgreSQL 16.10 with pgvector 0.8.0, a fresh upgrade to `0017_dayforce_progress` passed Alembic schema comparison. The same paced 400-post fixture used **113.5 MiB** peak Python process RSS. Fetches took 14.031 and 5.957 seconds. Worker invocations took 14.071 and 6.525 seconds, including 338 ms of ranking in the second invocation. The historical evaluator produced 100 Match, 100 Watch, 200 Reject and 600 gaps. PostgreSQL ran separately on the same host with compiler optimization disabled.

Run the [drill](../backend/verify_discovery.py) from the project root against an isolated local PostgreSQL installation. Install the backend development dependencies, put PostgreSQL client tools on `PATH` and use a role allowed to create databases and install the vector extension. Replace the socket path and role below.

```sh
cd backend
PGHOST=/path/to/socket/directory PGUSER=drill_user .venv/bin/python verify_discovery.py
```

The drill generates disposable database names, overrides the application database URL and removes its databases on normal exit or a handled failure. It uses synthetic data and mock HTTP. It populates revision 0012, upgrades, downgrades and upgrades again. It checks the original saved review, first-seen date and digest, owner constraints and the final schema. Three ranking passes over two copies produced one Watch group, one gap observation and one Watch entry in the digest preview. The due board queued once. A custom-format dump passed the [restore drill](../scripts/test-restore.sh) with two owners, one profile, three listings, one saved review, one digest, one gap, two presets, one schedule and one discovery run.

## Regression checks

The [two-scan benchmark test](../backend/tests/test_benchmark_discovery.py) checks the current decision split, stable group and evaluation history, updated sightings and gap recency, and the absence of posting and score rewrites on an identical scan.

- [Criteria tests](../backend/tests/test_criteria.py) cover level boundaries, optional French, explicit US-only restrictions, ambiguous virtual locations and the 55 Watch, 53 Watch and 56 Match stack cases.
- [Ranking tests](../backend/tests/test_ranking.py) keep a one-core job in Watch during budget exhaustion and at perfect semantic similarity.
- [Gap tests](../backend/tests/test_gaps.py) preserve Kotlin and AWS observations on zero-core Watch postings. [Handled posting tests](../backend/tests/test_handled.py) distinguish phrase warnings from exact suppression.
- [Dayforce tests](../backend/tests/test_dayforce.py) exercise worker restart, changed totals and board removal during paging. Incomplete snapshots leave existing miss counts unchanged.

## Release checks still needed on the target host

Repeat representative board sizes under Compose and observe the worker with `docker stats --no-stream` during fetch, checkpoint and ranking. Check for restarts and interrupted runs. The measurements exclude Redis delivery delay, ARQ startup, external network latency, optional embeddings and near-limit 24 MiB snapshots. The PostgreSQL repeat scans and restore drill include PostgreSQL I/O. The measurements cannot establish a maximum safe board size or a production service guarantee.
