# Shortlist

**Self-hosted, low-footprint job-search copilot** with verified source-of-truth resume claims, explainable fit scoring, and claim-traced resume tailoring.

Designed to run quietly on a modest Proxmox homelab server alongside existing services (under `~600 MB` RAM in Phase 1, `<= 1 GB` RAM with the Phase 2 overnight worker), accessed privately over Tailscale.

> **Full architecture, roadmap, data model, and tradeoffs:** see [`PLAN.md`](./PLAN.md).

## Phase 1 Architecture

```text
Browser (Tailscale / LAN)
  └─► web (Caddy 2, 48 MB cap) ──► static React + TS + Tailwind SPA
        └─► /api/* ──► api (FastAPI, --workers 1, 256 MB cap)
                         └─► postgres (pgvector/pgvector:pg16, 384 MB cap)
```

- **Backend (`backend/`):** Python 3.12+, FastAPI, async SQLAlchemy 2, Alembic, Pydantic v2, `structlog` (with secret/PII log scrubbing).
- **Database:** PostgreSQL 16 + `pgvector` tuned for low RAM (`shared_buffers=96MB`, `max_connections=30`).
- **LLM Gateway (`backend/app/llm/`):** Configurable `httpx` OpenAI-compatible client (OpenCode Console/Go, OpenAI API, OpenRouter, external Ollama), bounded retries, JSON Schema + Pydantic validation with at most one targeted repair, versioned hashed YAML prompts (`backend/app/prompts/`), per-attempt `llm_runs` accounting, and fail-closed daily/monthly request/token/USD caps.
- **Privacy-Safe Resume Intake (`backend/app/resume/`, `backend/app/api/`):** Paste-first intake with deterministic local PII scrubbing (full name, email, phone, Canadian postal codes, URLs), local-only contact header storage, explicit SHA-256 confirmation of reviewed redacted text before any model call, source-linked unverified draft claims, and user-scoped profile/claims CRUD.
- **Frontend (`frontend/`):** React + TypeScript + Vite + Tailwind CSS served by Caddy with a responsive profile, job ranking, review, export and usage workflow.
- **Auth:** Tailscale-first `AUTH_MODE=trusted_network` (auto-seeds `default@local`), with optional `.env` `AUTH_MODE=passcode` support (Argon2id login arrives in Phase 2).
- **Coming in Phase 2:** Redis + ARQ overnight discovery worker, PDF/DOCX parsing, `pgvector` embeddings, and morning Discord digests.

## Start Shortlist

On the intended private host, install Docker with Compose v2 and OpenSSL.
From this checkout, run one command.

```sh
./start.sh
```

Open http://127.0.0.1:8080. The script builds the three services, runs the
migrations through the API entrypoint and waits for healthy containers. On a
fresh checkout it creates a private `.env` with a random PostgreSQL password,
an empty model key and `MAX_DAILY_REQUESTS=0`. This allows local onboarding
without provider charges. It preserves an existing `.env`. Keep this file with
your private backups. A populated database volume retains its original password.

Set your provider URL, key, model IDs, rates and caps in `.env` and rerun
`./start.sh` to enable model calls. Use `docker compose down` to stop the stack
and preserve the named data volume. The database contains private resume text,
contact information and exports.

### Use the workspace

1. **Profile & claims** — Set roles, locations, work arrangements and pay.
   Expand More preferences for seniority, aliases and exclusions. Paste a resume
   and check the local contact header. Edit the preview and confirm the exact
   text before extraction. Every edit clears consent.
2. Verify individual facts. Saving edits returns a claim to draft. Use Add claim
   to enter facts locally without a model call.
3. **Jobs** — Paste a job posting, score it and open its matches, missing skills
   and filtering reasons. The optional reference URL is never fetched.
4. **Tailor** — Generate a draft or reopen one from history. Compare originals
   and proposals and approve each desired item. Blocked items stay excluded.
   If supporting evidence changes, generate a new draft. Optionally select
   a local header, create the export and download Markdown or print to PDF.
5. **Ops** — Review requests, token totals, estimated USD costs, caps and recent
   runs. Costs depend on configured rates. Unknown models with zero default
   rates show zero estimated spend. Use request and token limits as well.

### Private deployment and live checks

Compose publishes only Caddy on `127.0.0.1:${WEB_PORT:-8080}`. The API and
database stay internal. In `AUTH_MODE=trusted_network`, everyone with access
shares the same account. Restrict tailnet access to the intended users.
For an extra gate set `AUTH_MODE=passcode` and a nonempty `APP_PASSCODE` in
`.env`, then restart with the script. The browser keeps the header in memory
until Lock or reload. Use HTTPS outside loopback.

On the authorized Shortlist host, inspect existing Serve routes before
assigning the HTTPS endpoint. Use a dedicated host or route to avoid replacing
an existing service. Adjust 8080 if you changed `WEB_PORT`.

```sh
docker compose config --quiet
docker compose ps
curl -fsS http://127.0.0.1:8080/api/healthz
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT extname, extversion FROM pg_extension"'
tailscale serve status
# Only on a dedicated, authorized endpoint
tailscale serve --bg http://127.0.0.1:8080
tailscale serve status
docker stats --no-stream $(docker compose ps -q)
```

Keep Funnel disabled and leave public ports closed. Test the private HTTPS
address on a tailnet phone and desktop. Check the profile-to-PDF flow, inspect
page breaks, restart and confirm history persists. Repeat memory and CPU
measurements at idle and during tailoring. The Phase 1 target is under 600 MB
combined. In particular, check for restarts under Caddy's 48 MiB cap.

### Session 5 verification scope

- Local PostgreSQL 16.10 with pgvector 0.8.1 passed upgrade, downgrade,
  re-upgrade and Alembic schema comparison. The Compose file passed Compose
  2.39.4 configuration validation. The image uses the published `pg16` tag.
- Headless Chromium exercised synthetic intake through export with FastAPI,
  PostgreSQL and a loopback model fixture. The production build ran behind
  loopback Caddy with local upstream and port substitutions. Checks included
  desktop and mobile widths, both auth modes, budget refusal, Markdown
  download, the iframe print event and headless PDF generation.
- A single post-flow Linux proportional set size (PSS) sample measured
  PostgreSQL 41.90 MiB, API 91.67 MiB and Caddy 45.15 MiB, totaling 178.73 MiB.
  This excludes the browser and mock provider. Peak load, container memory
  accounting, Docker boot, Proxmox, Tailscale and physical devices remain
  live checks. No provider was charged.

### OpenCode / OpenAI-Compatible Provider Setup

Set these variables in `.env` before calling `/api/intake/extract-claims`:

```env
LLM_BASE_URL=https://opencode.ai/inference
LLM_API_KEY=your-provider-key
LLM_FAST_MODEL=gpt-4o-mini
LLM_DEEP_MODEL=gpt-4o
LLM_CUSTOM_HEADERS_JSON={"User-Agent":"shortlist/0.1","x-opencode-session":"shortlist"}
LLM_MODEL_PRICING_JSON={"gpt-4o-mini":{"input_per_1m":"0.15","output_per_1m":"0.60"}}
MAX_DAILY_TOKENS=500000
MAX_DAILY_REQUESTS=300
DAILY_USD_CAP=2.00
MONTHLY_USD_CAP=25.00
```

> Note: `LLM_BASE_URL` preserves custom path prefixes (such as `/inference` or `/inference/go/openai/v1`) when joining `/chat/completions`. Per `PLAN.md`, OpenCode Go text endpoints are monitored for coding-agent traffic—prefer pay-as-you-go endpoints (OpenCode Console, OpenAI API, OpenRouter) or Phase 3 Sign in with ChatGPT for batch workflows.

## Demo: Privacy-Safe Resume Claim Intake API (Session 2)

1. **Paste resume text for deterministic local PII scrub preview (zero LLM calls):**

```bash
curl -sS -X POST http://127.0.0.1:8000/api/intake/scrub-preview \
  -H "Content-Type: application/json" \
  -d '{
    "full_name": "Jordan Vance",
    "filename": "resume.txt",
    "raw_text": "Jordan Vance\nToronto, ON M5V 2T6 | +1 (416) 555-0199 | jordan@example.test\nlinkedin.com/in/jordan-vance\n\nSenior Developer — Northstar (2021-2024)\n- Cut p95 API latency from 800ms to 200ms on PostgreSQL 16."
  }' | jq .
```

Inspect `redacted_text` and `contact_header` (stored locally only). Optional manual edits via `PATCH /api/intake/documents/{source_doc_id}/redaction` return a fresh `redacted_sha256` and require re-confirmation.

2. **Explicitly confirm reviewed redacted text & extract unverified draft claims:**

```bash
curl -sS -X POST http://127.0.0.1:8000/api/intake/extract-claims \
  -H "Content-Type: application/json" \
  -d '{
    "source_doc_id": "<SOURCE_DOC_ID>",
    "redacted_sha256": "<REDACTED_SHA256>",
    "confirm_redaction_reviewed": true
  }' | jq .
```

Only `redacted_text` is transmitted to the configured LLM using the versioned, SHA-256-hashed `extract_claims/v1.yaml` prompt. Draft claims are stored with `verified_by_user: false` and linked to `source_doc_id`.

3. **Review, edit, verify claims, set search preferences, and inspect spend telemetry:**

```bash
# List unverified draft claims
curl -sS "http://127.0.0.1:8000/api/claims?verified=false" | jq .

# Edit and verify a claim
curl -sS -X PATCH "http://127.0.0.1:8000/api/claims/<CLAIM_ID>" \
  -H "Content-Type: application/json" \
  -d '{"verified_by_user": true}' | jq .

# Update search preferences
curl -sS -X PUT http://127.0.0.1:8000/api/profile \
  -H "Content-Type: application/json" \
  -d '{
    "preferences": {
      "target_roles": ["Backend Software Engineer", "Full-Stack Developer"],
      "target_locations": ["Toronto, ON", "Remote Canada"],
      "canada_remote_ok": true,
      "work_modes": ["remote", "hybrid"],
      "min_salary_cad": 115000
    }
  }' | jq .

# Check daily/monthly usage vs fail-closed caps
curl -sS http://127.0.0.1:8000/api/ops/llm-usage | jq .
```

## Manual job ranking demo (Session 3)

For an offline demo, run `cd backend && uv run pytest -q tests/test_jobs.py`.
The synthetic profile has verified Python, Postgres and React evidence. The tests
rank a Toronto full-stack opening first, an adjacent Ottawa backend role second,
and a Waterloo embedded role third. A draft Rust claim and another user's Java
claim provide no evidence. All provider responses are mocked.

For a live API demo, verify claims and save preferences as above. A new posting
that passes local checks uses the configured fast model and may incur charges.
Use `http://127.0.0.1:8080/api` through Caddy or port 8000 for local Uvicorn.

```bash
api=http://127.0.0.1:8080/api
job=$(curl -fsS "$api/jobs/manual" -H 'Content-Type: application/json' -d '{
  "title": "Full-Stack Developer",
  "company": "Example Lake Labs",
  "url": "https://example.test/jobs/42",
  "description": "<p>Toronto, ON. Intermediate hybrid role open to Canadian residents. Python and PostgreSQL required. React preferred. CAD 115000 to 130000 annually.</p>"
}')
id=$(echo "$job" | jq -r .id)
curl -fsS "$api/jobs" | jq '.[] | [.title,.score.final_score,.score.filter_reason]'
curl -fsS "$api/jobs/$id" | jq '{description_plain, extracted_json, score}'
```

- The optional HTTP(S) URL stays local and is never fetched. Only plain title,
  company and description go into the delimited `extract_jd/v1` prompt. Remove
  personal information from the pasted text before submitting it.
- Each user gets one snapshot per normalized URL (ignoring fragments, common
  tracking parameters and trailing slashes). Without a URL, identity uses title,
  company, description and supplied location. A repeat returns HTTP 200 and the
  original snapshot. A new job returns 201. Preference and claim edits do not
  rescore past jobs.
- Optional `location`, `work_mode`, `seniority`, `canada_eligible` and ISO
  `posted_at` fields take precedence over extraction. The gate checks supplied
  facts, blocked companies, blocked terms and dealbreakers before spending
  tokens, then checks extracted facts. Explicit conflicts with allowed work
  modes, geography, Canadian eligibility, seniority bounds or the 30-day age
  limit appear last with null scores and saved reasons. Missing facts pass.
  Use comma-separated locations such as `Toronto, ON`. Matching recognizes
  ON/Ontario and does not calculate commuting distances.
- In `PUT /api/profile`, set `preferences.min_seniority` and
  `preferences.max_seniority` using intern, junior, intermediate, senior, lead,
  principal or executive. Add top-level `"expanded_roles":{"adjacent":["Backend Developer"]}`
  and `"skill_aliases":{"Postgres":["PostgreSQL","PG"]}` alongside preferences.
- With embeddings off, proportional weights are 46.67 required, 20 preferred,
  20 alignment and 13.33 practical. Skill coverage counts distinct matches in
  verified claim text, with required skills taking precedence. Alignment gives
  two-thirds to role (75% credit for adjacent) and one-third to level. Practical
  fit averages location, eligibility, mode and whether annual CAD pay can reach
  the requested minimum. Unknown factors and empty skill lists get half credit.
  Inspect `score.breakdown_json` for evidence IDs, gaps, unknowns and points.

## Review and export a tailored resume (Session 4)

Run `cd backend && uv run --offline pytest -q tests/test_variants.py` with the
dev environment installed for a synthetic demo. The live example below uses
the previous job's `$api` and `$id`. Tailoring can incur provider charges through
`LLM_DEEP_MODEL`. Reviewing and rendering are local.

1. Verify claims and remove personal information from their text and context.
   The server omits claims with detected contact details, scrubs the job and
   sends only the posting and eligible verified claims to `tailor_resume/v1`.
   The scrubber is heuristic. Check unusual identifiers yourself.
2. Request a draft and inspect every proposed change alongside its evidence.

```bash
draft=$(curl -fsS -X POST "$api/jobs/$id/tailor")
variant=$(printf '%s' "$draft" | jq -r .id)
printf '%s' "$draft" | jq '{profile_version, prompt_hash, gap_flags_json,
  suggestions: .validation_report_json.bullets}'
curl -fsS "$api/jobs/$id/variants" | jq .
curl -fsS "$api/variants/$variant" | jq .
```

3. Compare `originals` with `proposed_text`. Check responsibility, scope and
   the meaning of each metric. An eligible suggestion still needs your approval.
   The optional summary has ID `summary` and follows the same rules. Choose
   IDs in the desired order. The renderer groups bullets by employer or context.
4. To include contact details, select your own document ID from
   `GET /api/intake/documents` and add `contact_source_doc_id` to the JSON.
   Omitting it produces a contact-free export. Replace the example selection
   with the specific IDs you reviewed. Keep the output files private.

```bash
exported=$(curl -fsS -X POST "$api/variants/$variant/render" \
  -H 'Content-Type: application/json' -d '{"approved_bullet_ids":["b1"]}')
printf '%s' "$exported" | jq -er .rendered_markdown > resume.md
printf '%s' "$exported" | jq -er .rendered_html > resume.html
```

Open the HTML locally and use Print → Save as PDF. Each successful render adds
a new immutable version with the chosen IDs and rendered content, including any
selected contact details. The draft and previous exports stay unchanged.

Missing, unverified or cross-context citations block a proposal. The guard
compares numbers and units, checks for new terms, and honors explicit skill
aliases. Derived percentages or multipliers require math review. A flagged
suggestion cannot be forced through with an approval ID. Correct and verify the
underlying evidence, then generate a new draft. Empty, duplicate, unknown or
blocked selections return 422. Changed or revoked evidence returns 409.
Conservative text matching can reject valid paraphrases and miss changes in
meaning. The full skill gazetteer remains planned for Phase 3.

## Local Development (Without Docker)

### Backend

```bash
cd backend
uv sync --dev
uv run ruff check .
uv run pytest
uv run uvicorn app.main:app --reload --port 8000
```

Run database migrations against a running PostgreSQL instance:

```bash
cd backend
uv run alembic upgrade head
```

### Frontend

```bash
cd frontend
npm ci
npm test
npm run build
npm run dev -- --host 127.0.0.1
```

Vite proxies `/api/*` to `http://127.0.0.1:8000` during local development.

### Synthetic connected smoke test

Use an isolated development database with pgvector, migrated to head. Run the
following in separate terminals in `backend/` alongside the Vite dev server.
Set `DATABASE_URL` to that database. Use synthetic inputs only and leave custom
provider headers empty.

```sh
uv run uvicorn tests.demo_provider:app --host 127.0.0.1 --port 18461
```

```sh
LLM_BASE_URL=http://127.0.0.1:18461/v1 LLM_API_KEY=synthetic \
LLM_CUSTOM_HEADERS_JSON='{}' MAX_DAILY_REQUESTS=10 \
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Enter Alex Maple and paste `Alex Maple alex@example.test` followed by
`Lake Labs — Built Python APIs serving 1,500 users.` Review, extract and verify.
Paste a Toronto hybrid backend developer job requiring Python and preferring
Rust. Generate a draft. The 1.5k-user proposal should be selectable, while
the invented Rust and 9,000-user proposal stays blocked. Approve only the
supported change, select the synthetic header and check both exports.

## License

MIT — see [`LICENSE`](./LICENSE).
