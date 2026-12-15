# Shortlist

**Self-hosted, low-footprint job-search copilot** with verified source-of-truth resume claims, explainable fit scoring, and zero-fabrication resume tailoring.

Designed to run quietly on a modest Proxmox homelab server alongside existing services (under `~600 MB` RAM in Phase 1, `<= 1 GB` RAM with the Phase 2 overnight worker), accessed privately over Tailscale.

> **Full architecture, roadmap, data model, and tradeoffs:** see [`PLAN.md`](./PLAN.md).

## Phase 1 Architecture

```text
Browser (Tailscale / LAN)
  └─► web (Caddy 2, 48 MB cap) ──► static React + TS + Tailwind SPA
        └─► /api/* ──► api (FastAPI, --workers 1, 256 MB cap)
                         └─► postgres (pgvector/pgvector:pg16-alpine, 384 MB cap)
```

- **Backend (`backend/`):** Python 3.12+, FastAPI, async SQLAlchemy 2, Alembic, Pydantic v2, `structlog` (with secret/PII log scrubbing).
- **Database:** PostgreSQL 16 + `pgvector` tuned for low RAM (`shared_buffers=96MB`, `max_connections=30`).
- **LLM Gateway (`backend/app/llm/`):** Configurable `httpx` OpenAI-compatible client (OpenCode Console/Go, OpenAI API, OpenRouter, external Ollama), bounded retries, JSON Schema + Pydantic validation with at most one targeted repair, versioned hashed YAML prompts (`backend/app/prompts/`), per-attempt `llm_runs` accounting, and fail-closed daily/monthly request/token/USD caps.
- **Privacy-Safe Resume Intake (`backend/app/resume/`, `backend/app/api/`):** Paste-first intake with deterministic local PII scrubbing (full name, email, phone, Canadian postal codes, URLs), local-only contact header storage, explicit SHA-256 confirmation of reviewed redacted text before any model call, source-linked unverified draft claims, and user-scoped profile/claims CRUD.
- **Frontend (`frontend/`):** React + TypeScript + Vite + Tailwind CSS served by Caddy (UI wiring for intake/jobs/tailor arrives in later Phase 1 sessions).
- **Auth:** Tailscale-first `AUTH_MODE=trusted_network` (auto-seeds `default@local`), with optional `.env` `AUTH_MODE=passcode` support (Argon2id login arrives in Phase 2).
- **Coming in Phase 2:** Redis + ARQ overnight discovery worker, PDF/DOCX parsing, `pgvector` embeddings, and morning Discord digests.

## Quickstart (Docker Compose)

```bash
cp .env.example .env
# Edit .env with your LLM_BASE_URL, LLM_API_KEY, model IDs, and spend caps
docker compose up -d --build
```

By default `web` binds to `127.0.0.1:${WEB_PORT:-8080}` (ready for `tailscale serve` or a local reverse proxy). Verify health:

```bash
curl http://127.0.0.1:8080/api/healthz
```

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
npm install
npm run dev
```

Vite proxies `/api/*` to `http://127.0.0.1:8000` during local development.

## License

MIT — see [`LICENSE`](./LICENSE).
