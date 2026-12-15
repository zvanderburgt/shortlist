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

- **Backend (`backend/`):** Python 3.12+, FastAPI, async SQLAlchemy 2, Alembic, Pydantic v2, `structlog`.
- **Database:** PostgreSQL 16 + `pgvector` tuned for low RAM (`shared_buffers=96MB`, `max_connections=30`).
- **Frontend (`frontend/`):** React + TypeScript + Vite + Tailwind CSS served by Caddy.
- **Auth:** Tailscale-first `AUTH_MODE=trusted_network` (auto-seeds `default@local`), with optional `.env` `AUTH_MODE=passcode` support (Argon2id login arrives in Phase 2).
- **Coming in Phase 2:** Redis + ARQ overnight discovery worker, PDF/DOCX parsing, `pgvector` embeddings, and morning Discord digests.

## Quickstart (Docker Compose)

```bash
cp .env.example .env
# Edit .env with your LLM_BASE_URL, LLM_API_KEY, and model IDs
docker compose up -d --build
```

By default `web` binds to `127.0.0.1:${WEB_PORT:-8080}` (ready for `tailscale serve` or a local reverse proxy). Verify health:

```bash
curl http://127.0.0.1:8080/api/healthz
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
