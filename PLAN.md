# PLAN.md — **Shortlist** (Self-Hosted Job-Search Assistant)

> **Status:** Roadmap (Phase 1 implementation underway; MIT license, Tailscale-first homelab access, official Sign in with ChatGPT support)
> **Target build window:** 8–10 weeks at ~6 hrs/week (~55–65 hours total, ruthlessly scoped)  
> **Primary goal:** Ship a genuinely useful, low-footprint, self-hosted job-search copilot for daily use on a homelab server, with a clean public GitHub repo anyone can deploy via `docker compose up`.  
> **Secondary goal:** Naturally and defensibly close 4–5 high-signal resume gaps outside C#/.NET/Azure/SQL Server without building resume theatre.

---

## (a) One-Page Project Brief

### Problem
Job hunting as an intermediate full-stack developer involves hours of repetitive triage across fragmented boards, manual keyword comparison against job descriptions (JDs), and painstaking resume/cover-letter tailoring. Generic LLM chat sessions fail in two ways: they silently fabricate or exaggerate candidate experience, and their "fit scores" are uncalibrated vibes that cannot be audited or repeated. Meanwhile, SaaS job-search tools lock personal resumes behind subscriptions and opaque data policies.

### Solution
**Shortlist** is a self-hosted, single-command Docker web application (responsive on desktop and mobile) built around two workflows:
1. **Overnight discovery & morning summary:** A throttled background worker crawls legitimate public job feeds overnight on a modest home server, deduplicates and scores new matches with an explainable hybrid rubric, and delivers a **morning digest** (in-app + optional SMTP email).
2. **Evening tailoring & apply workspace:** A fast, human-in-the-loop web UI where you paste JDs from any board (including LinkedIn, Indeed, and Workday), inspect explainable fit breakdowns, generate **claim-traced, zero-fabrication** resume bullet diffs and ATS-optimized print-to-PDF exports, draft cover letters, and track applications.

During onboarding, Shortlist ingests your resume into an editable, verified **Source-of-Truth Claims ledger**, asks targeted preference questions, and builds a **Role & Skill Expansion Profile** so matching aligns on capability (e.g., matching a full-stack developer to backend engineer or AI application developer roles) rather than rigid job titles.

### Users & Deployment Model
- **Primary user (v1):** Single self-hosted user on a private Proxmox homelab host (Intel i5-4690K, 16 GB RAM shared with Immich, Home Assistant, Hermes, and Cockpit NAS). Peak memory ceiling: **~1 GB RAM**.
- **Public distribution:** Open-source GitHub repo with a strong README, architecture diagram, ADRs, offline fixture-backed CI, and one-command `docker compose up` for self-hosters bringing their own LLM provider.
- **Multi-user readiness:** Every user-scoped table—including `jobs` and `embeddings`—carries `user_id` so private pasted JDs and per-user BYOK embeddings stay cleanly isolated without a future schema rewrite.

### Non-Negotiable Constraints
1. **Grounded, zero-fabrication tailoring:** Every proposed bullet cites specific `claim_id`s from the *same* employer/project context (preventing cross-role citation laundering). A deterministic Python Grounding Guard checks cited IDs, normalized numbers, and tech tokens, flags unverified claims, and pairs with a mandatory side-by-side original-vs-proposed human diff before export.
2. **Human in the loop & ToS clean:** No auto-submitting applications, no logged-in scraping, no CAPTCHA/paywall bypassing. Respect `robots.txt`, redirect-safe SSRF rules, and per-host rate limits. LinkedIn/Indeed/Workday postings enter via first-class **manual paste-JD** intake.
3. **Provider selection and shared limits.** Fast and Deep each support an OpenAI-compatible API key or local service, direct Sign in with ChatGPT over the Responses API, or the private Codex App Server. Device login and inference use the same isolated Codex runtime. All routes share request, token and USD limits.
4. **Quiet homelab citizen:** Single-worker API (`--workers 1`), bounded overnight worker concurrency (`concurrency=1` for large ATS payloads), hard container memory/CPU caps, and cron offset from Immich maintenance windows.

### Honest Assessment of the Nine Resume Gaps

| Rank | Resume Gap | Verdict | How This Project Closes It (and Required Depth) |
| :--- | :--- | :--- | :--- |
| **1** | **Real backend service in Python (or Go)** | **Closes deeply** | Production async **FastAPI** API + separate async **ARQ worker** with typed Pydantic schemas, SQLAlchemy 2 + Alembic migrations, structured error handling, and offline contract tests—upgrading Python from scripts to a real service. |
| **2** | **Data stores beyond SQL Server** | **Closes deeply** | **PostgreSQL 16 + `pgvector`** (relational + vector similarity + JSONB) paired with **Redis** (ARQ job queue & cron locks). |
| **3** | **Distributed / event-driven architecture** | **Closes credibly (deliberate, right-sized bet)** | Decoupled **Redis/ARQ queue-backed worker** with retries, backoff, overnight cron scheduling, and webhook delivery. *(Transparent tradeoff: Postgres `SKIP LOCKED` would suffice at 1-user scale; Redis + ARQ is an explicit, low-RAM portfolio investment documented in an ADR.)* |
| **4** | **Quantified outcomes & Public portfolio** | **Closes deeply** | Built-in `llm_runs` ledger + golden eval harness produce real, auditable metrics (cost/100 jobs, NDCG@5, grounding pass rate, triage latency) backed by a flagship repo with README, diagrams, ADRs, and CI. |
| **5** | **Containers & ops / Observability** | **Closes partially (Docker Compose + lightweight ops)** | Multi-container Docker Compose with healthchecks, strict resource caps, encrypted `pg_dump` backups, structured JSON logs (`structlog`), and built-in Postgres Ops dashboard. *(Does NOT close Kubernetes.)* |
| **6** | **Cloud breadth (AWS) & IaC (Terraform)** | **Drop (resume theatre)** | Single Proxmox host doesn't justify AWS or Terraform; forcing them burns 15+ hours of a ~55 hr budget without interview credibility. |
| **7** | **Kubernetes (k3s)** | **Drop (resume theatre)** | Adds 500–800 MB idle RAM on a 16 GB box shared with Immich for zero HA benefit. Document why Compose beat k3s in ADR-004. |
| **8** | **Mentoring & leadership** | **Cannot close directly** | Solo repos cannot prove mentoring. Strong ADRs and `CONTRIBUTING.md` show design communication—never overclaim mentoring from solo code. |

---

## (b) MVP Definition & Explicit Out-of-Scope List

### MVP ("Genuinely Useful by End of Week 2", ~12–15 hrs)
Ruthlessly stripped to the smallest vertical slice that lets you tailor a real Ontario job application in Week 2:
1. **Minimal Docker Compose boot:** `api` (`--workers 1`), `postgres` (`pgvector/pgvector:pg16-alpine`), the private `codex` launcher and static `web` (React/TS/Vite/Tailwind), protected by a simple `.env` single-user passcode cookie (or Tailscale-only access).
2. **Five core tables:** `profile_claims`, `jobs`, `job_scores`, `resume_variants`, `llm_runs`.
3. **Fast resume intake (paste-text first):** Paste resume text -> preview/confirm deterministic PII contact-header scrub -> extract editable `profile_claims` + quick preference form (target roles, Ontario/Canada-remote rules, dealbreakers). *(Binary PDF/DOCX upload moves to Phase 2 so parser quirks don't stall Week 1.)*
4. **Tier-1 Manual Paste-JD intake:** Paste any LinkedIn, Indeed, Workday, or ATS job description -> plain-text sanitization -> synchronous Stage 1–2 explainable fit score.
5. **Independent Fast and Deep connections.** Choose a shared provider or separate API, local or official ChatGPT plan connections. Fast handles claims and jobs. Deep handles tailoring. The browser receives validated JSON after the backend completes any upstream stream.
6. **Grounded tailoring & ATS export:** Claim-traced bullet diff (side-by-side original claim vs. proposed bullet + gap flags) and clean **ATS-optimized single-column HTML/Markdown -> browser print-to-PDF** export rendered from auto-escaped templates.

### Full v1 Shape (Weeks 3–8, ~40–45 hrs additional)
- **Full Onboarding & Document Parsing:** PDF (`pymupdf` block/column-aware extraction) + DOCX (`python-docx` including tables, headers, and XML text boxes) + 6-question onboarding wizard with editable **Role & Skill Expansion Profile** + Argon2id user login + `MultiFernet`-encrypted provider settings UI.
- **Overnight Automation & Multi-Source Discovery:** Redis + ARQ `worker` running overnight cron across **Greenhouse/Lever/Ashby public ATS boards** (with curated Ontario/Canadian & remote tech starter list), **Remotive / WeWorkRemotely** public feeds, **Adzuna Canada** *(audited for snippet vs. full-JD length; discovery-alert mode if snippet-only)*, and **Manual Paste-JD** (+ optional 10-line browser bookmarklet). Cross-source dedupe, 3-crawl expiration sweep, `pgvector` semantic similarity, Stage 3 bounded LLM rubric, in-app **Morning Digest**, and optional SMTP email.
- **Deterministic Grounding Guard & Apply Workspace:** Same-context claim binding, normalized numeric/skill-gazetteer validator, versioned `resume_variants`, application Kanban tracker, human-in-the-loop checklist, tailored cover-letter prompt pack + grounded draft, and screening-question Q&A.
- **Embeddings** use an independent API provider or keyword scoring. Phase 1 ChatGPT access covers text generation.
- **Reliability, Evals & Portfolio Polish:** Exponential backoff, fail-closed token/request/USD caps, offline `respx` contract tests, 12–15 JD golden eval harness, built-in Ops UI, encrypted `pg_dump` backup + restore drill, ADRs, and *(Phase 4 stretch, Cut #1)* declarative JSON/RSS feed mapper.

### Explicit Out-of-Scope for v1
- **Auto-submitting applications or browser autofill extensions.**
- **Logged-in scraping of LinkedIn, Indeed, Glassdoor, or Workday portals** (and no arbitrary HTML/SPA CSS-selector scraping—JS-rendered sites fail static `httpx` fetches). Public unauthenticated Workday CXS boards (`*.wd{N}.myworkdayjobs.com`, opt-in and capped) and BYOK keyed aggregator APIs (e.g. user-supplied RapidAPI JSearch key for Google Jobs, where the user accepts the provider's terms) remain supported within Shortlist's SSRF and budget bounds.
- **Bundling Ollama or running local LLMs on the i5-4690K** (external Ollama URLs remain supported).
- **In-place `.docx` / `.pdf` visual template editing.**
- **Unofficial ChatGPT web cookie/session scraping** (replaced by OpenAI's official **Sign in with ChatGPT** OSS/self-hosted OAuth flow; commercial/multi-tenant hosted SIWC requires OpenAI's partner program and is explicitly out of scope).
- **Bespoke native Anthropic/Gemini HTTP drivers** (both providers expose OpenAI-compatible endpoints, and OpenRouter/OpenCode Console proxy them through our `openai_compat` driver).
- **Browser-side SSE streaming for structured JSON `TailoringPlan`** (cannot validate partial JSON; when `openai_siwc_responses` requires `stream: true` upstream, the backend accumulates the SSE stream before running Pydantic + Grounding Guard validation and returns clean validated JSON to the UI).
- **Always-on or optional Prometheus/Grafana stack, Job Bank Canada RSS (no clean public query feed), LLM-generated `exec()` scraper code, Kubernetes (k3s), Terraform, and AWS.**

---

## (c) Architecture: Concrete Choices & Alternatives Considered

### High-Level Topology (Modular Monolith + Async Worker)

```text
                 [ Desktop / Mobile Browser ]
                              │ HTTPS (Tailscale / existing Proxmox reverse proxy)
                              ▼
                  ┌───────────────────────┐
                  │  web (Caddy static)   │  React 19 + TypeScript + Vite + Tailwind
                  │  ~48 MB RAM cap       │  Serves SPA + proxies /api/*
                  └───────────┬───────────┘
                              │ /api/* (REST JSON)
                              ▼
                  ┌───────────────────────┐
                  │   api (FastAPI)       │  --workers 1 (~256 MB RAM cap)
                  │   Modular monolith    │  Auth, profile, jobs, scoring, tailoring, ops
                  └─────┬───────────┬─────┘
                        │           │ enqueue (ARQ)
                        │           ▼
                        │   ┌───────────────┐
                        │   │ Redis (96 MB) │  Queue & cron locks ONLY (no AOF, no caches)
                        │   └───────┬───────┘
                        │           │ dequeue (overnight cron, crawl concurrency=1)
                        │           ▼
                        │   ┌───────────────────────┐
                        │   │ worker (ARQ Python)   │  Shared app/ domain package (~256 MB cap)
                        │   │ In-memory rate limits │  Crawl, dedupe, embed, batch score, notify
                        │   └───────────┬───────────┘
                        ▼               ▼
                  ┌───────────────────────────┐
                  │ PostgreSQL 16 + pgvector  │  ~384 MB RAM cap (tuned for low RAM, no HNSW)
                  │ Relational + vectors      │  Claims, jobs, embeddings, scores, variants, logs
                  └───────────────────────────┘
```

### Concrete Component Choices & Rejected Alternatives

| Layer | Concrete Choice | Alternative Considered | Why the Alternative Is Wrong Here |
| :--- | :--- | :--- | :--- |
| **Service split** | **Modular monolith (`api`) + separate `worker` process** sharing one `app/` package | 4–5 microservices | On a 4-core i5-4690K for 1 user, microservices add network hops, duplicated schemas, and container RAM overhead for zero scaling benefit. |
| **Backend API** | **Python 3.12 + FastAPI + Pydantic v2 + SQLAlchemy 2 (async)** | **C# / ASP.NET Core** or **Go** | C# doesn't close the non-.NET gap. Go uses less RAM (~40 MB) but slows down a 6 hr/wk build on document extraction, structured LLM schema validation, and eval tooling. FastAPI (`--workers 1`) fits in ~256 MB RAM and turns Python scripts into a real backend service. |
| **Queue & Scheduler** | **Redis + ARQ** (pure-asyncio queue + cron, queue-only—no AOF, no caches) | **Celery + RabbitMQ**, **Kafka**, or **Postgres `SKIP LOCKED`** | Celery/RabbitMQ (~300+ MB) and Kafka are overkill. Postgres `SKIP LOCKED` is technically sufficient at 1-user scale; **Redis + ARQ (~20–40 MB actual RSS)** is chosen explicitly as a lightweight, honest way to close the Redis + async-worker gap without bloat (documented in ADR-002). |
| **Database & Vectors** | **PostgreSQL 16 + `pgvector` (untyped `vector`, exact scan, no HNSW)** | **SQL Server**, **SQLite**, **Postgres + Qdrant**, or **HNSW index** | SQL Server is already on the resume; SQLite lacks concurrent write ergonomics and Postgres resume signal; Qdrant adds another stateful DB. Dropping HNSW saves RAM and supports provider-agnostic embedding dimensions—exact scan over <20k rows takes `<5 ms`. |
| **Frontend** | **React 19 + TypeScript + Vite + Tailwind CSS** (static build) | **Next.js SSR** or **Blazor WASM** | Next.js adds a persistent ~200 MB Node SSR server with zero SEO need. Static React/Vite uses ~0 MB backend RAM and leverages existing React skill. |
| **LLM Gateway** | **Private Codex stdio plus two typed HTTP drivers** `openai_compat` (BYOK API keys) + `openai_siwc_responses` (official Sign in with ChatGPT OAuth -> `/v1/responses`) | **LangChain**, **LiteLLM**, or **unofficial cookie scrapers** | LangChain adds leaky bloat; LiteLLM adds heavy deps/RAM; unofficial session scrapers violate ToS. `openai_compat` covers OpenCode, OpenAI API, Anthropic/Gemini OpenAI-compat, OpenRouter, and external Ollama; `openai_siwc_responses` gives a clean, official, ToS-compliant path for ChatGPT Plus / Codex subscriptions on self-hosted OSS installs. |
| **Observability** | **Structured JSON logs (`structlog`) + Postgres `llm_runs`/`crawl_runs` + built-in Ops UI** | Always-on **Prometheus + Grafana + Loki + Jaeger** | An LGTM stack eats 1–2 GB RAM on a 16 GB host shared with Immich, and `prometheus_client` breaks across multi-worker processes and headless ARQ workers. Postgres run tables + structured logs cost ~0 extra RAM and power immediate cost/latency visibility. |

### Queue vs. Plain HTTP Boundary
- **Queue-backed (`worker` via Redis/ARQ):** Overnight source crawls (02:30 local, offset from Immich maintenance), batch embedding generation, batch Stage 2 extraction & Stage 3 rubric scoring, stale-job expiration sweeps, and SMTP morning digest delivery (with retries & backoff).
- **Plain HTTP (`api`):** Onboarding & claim editing, browsing jobs/digests, Kanban status updates, manual paste-JD instant deterministic score, and synchronous JSON resume tailoring + Grounding Guard validation (plain async request—no half-streamed JSON).

### LLM Layer Design (Deep, Not a Thin Wrapper)
1. **Two Clean `httpx` Drivers Behind One `LLMClient` Protocol (`app/llm/`):**
   - **`openai_compat` (`app/llm/openai_compat.py`):**
     - `complete_structured(messages, response_schema, model, timeout, session_id)` -> Pydantic model + `UsageMetrics`.
     - `embed(texts, model, dimensions=None)` -> `list[list[float]]` + `UsageMetrics`.
     - Per-provider presets (OpenCode Console `/inference`, OpenCode Go `/inference/go/openai/v1`, OpenAI API, Anthropic OpenAI-compat, Gemini OpenAI-compat, OpenRouter, external Ollama `/v1`) with arbitrary user-entered model IDs (e.g., `deepseek-v4.1-flash`, `gpt-6.3-astra`, `gpt-6.2-sol`) and custom headers (`User-Agent: shortlist/0.1`, `x-opencode-session`).
   - **`openai_siwc_responses` (`app/llm/siwc.py + app/llm/plan.py` — Official Sign in with ChatGPT / ChatGPT Plan Usage):**
     - Implements OpenAI's documented **Sign in with ChatGPT (ChatGPT plan usage for open-source & locally/self-hosted apps)** (`developers.openai.com/siwc/token-sharing-open-source`):
       - Generates and persists an opaque **`ext_agent_host_id`** (`urn:ietf:params:oauth:jwk-thumbprint:...` via RFC 9278, or `urn:uuid:...`) once per server instance.
       - Dynamic OAuth registration and PKCE use a loopback callback. Remote Docker installs forward it through SSH.
       - Stores renewable credentials in owner-bound Fernet files on the persistent key volume, with serialized refresh and revocation on disconnect.
     - Calls `https://api.openai.com/v1/responses` respecting all documented SIWC preview requirements:
       - Sends **`store: false`** and **`stream: true`** (backend accumulates the upstream SSE events into the final JSON response before Pydantic + Grounding Guard validation).
       - Maps system prompts to developer messages and supplies the JSON schema through `instructions`.
       - Strips unsupported parameters (`temperature`, `max_output_tokens`, `top_p`, `metadata`, `user`, `previous_response_id`, etc.).
       - Explicitly reports `supports_embeddings = False` so the `embedding` slot routes to another provider (e.g., OpenCode Go `/openai/v1/embeddings`) or degrades gracefully to keyword/BM25 scoring.
   - **Verified provider policy notes (surfaced in UI & README):**
     - *Sign in with ChatGPT (SIWC):* Officially permitted by OpenAI for **open-source and locally/self-hosted apps** without partner approval; paid/commercial or remotely hosted multi-tenant services require OpenAI's partner program (documented clearly in README).
     - *OpenCode Go:* Official docs confirm OpenAI-compatible endpoints (`/openai/v1/chat/completions`, `/openai/v1/embeddings`, `/v1/usage`), and embedding/decision calls allow any client. Because Go text endpoints state they are intended for coding-agent traffic and monitored for abuse, Shortlist surfaces a clear note recommending pay-as-you-go endpoints (e.g., OpenCode Console `/inference`, OpenAI API, OpenRouter) or SIWC for non-coding batch workflows while keeping custom base URLs/headers configurable.
2. **Task-Based Model Routing:** Configurable slots for `fast_triage` (e.g., `deepseek-v4.1-flash`), `deep_writing` (e.g., `gpt-6.3-astra` or `gpt-6.2-sol` via SIWC or API key), `rubric_judge`, and `embedding` (e.g., `text-embedding-3-small` / `qwen3-embedding-8b` via OpenCode Go `/openai/v1/embeddings`, degrading gracefully to keyword/BM25-only if unset).
3. **Reliability & Fail-Closed Cost Guardrails:**
   - **Structured output repair:** JSON Schema mode + Pydantic validation; on validation error, 1 targeted repair retry including the exact Pydantic error, then clean failure.
   - **Retries** use bounded backoff for transient failures on the selected route. Plan limits stop the request. No automatic provider or billing fallback.
   - **Prompt versioning:** Versioned YAML prompt files (`app/prompts/<task>/v1.yaml`) with SHA-256 content hash stored on every `llm_runs` row.
   - **Triple hard budget caps (fail closed):** Enforce **`max_daily_tokens`**, **`max_daily_requests`**, AND **`daily_usd_cap` / `monthly_usd_cap`** (backed by a user-editable per-model price table). Unknown/custom model IDs can never silently bypass spend protection by logging `$0.00`.

### Job Sourcing & Adapter Design
- **Legal / ToS & Security Boundary (`SafeHttpClient`):**
  - Strictly public JSON APIs, public ATS endpoints, public RSS/Atom feeds, and user-initiated manual paste-JD.
  - Checks `robots.txt` per host (cached 24h in Postgres/memory) and honors `Crawl-Delay`.
  - **Redirect-safe SSRF protection:** `follow_redirects=False`; resolve DNS and block loopback, RFC1918, link-local, and cloud-metadata IPs on **every** redirect hop (max 3 hops) before issuing each request.
  - In-memory per-host rate limiter (`dict[host, float]` + `asyncio.Lock` inside the single worker), polite `User-Agent`, conditional `ETag`/`If-Modified-Since`, 5 MB response cap.
- **Concrete v1 Intake Sources:**
  1. **`manual_ingest` (Tier-1 for Ontario):** First-class mobile/desktop paste-JD text flow (plus an optional 10-line browser bookmarklet to copy clean JD text from LinkedIn, Indeed, and Workday—where automated URL fetching hits authwalls/Cloudflare ~80% of the time).
  2. **`ats_boards`:** Greenhouse (`boards-api.greenhouse.io/v1/boards/{slug}/jobs`), Lever (`api.lever.co/v0/postings/{slug}`), and Ashby public board JSON, seeded with a curated, user-editable YAML list of Ontario/Canadian & remote-friendly tech employers (plus 1-click add-by-slug). Streams/filters non-eligible postings early to avoid RAM spikes on large boards.
  3. **`remote_tech_feeds`:** Remotive public API and/or WeWorkRemotely RSS for remote-Canada/North-America engineering roles.
  4. **`adzuna_ca` (conditional on Day-1 Phase 2 audit):** Free-tier Adzuna `ca` API. *Explicit check:* if descriptions are truncated (~500-char snippets), run Adzuna strictly in **Discovery-Alert mode** (surface title/company/link with a 1-click "Paste full JD to score & tailor" prompt) rather than scoring incomplete snippets.
  5. *(Phase 4 stretch — Cut #1)* **`declarative_feed` (JSON/RSS only, NO HTML/SPA scraping):** User-configured JSONB field-mapping spec (`format: json | rss`, `endpoint_url`, `items_path`, field mappings) with an optional LLM-assisted mapper that inspects one sample feed response, shows 5 dry-run parsed postings for approval, and saves without code execution or recompiling.
- **Deduplication & Expiration:**
  - Strip tracking params (`utm_*`, `ref`, `gh_src`) -> `canonical_url_hash`.
  - Two-tier dedupe scoped per `user_id`: (1) exact `canonical_url_hash`, (2) cross-source fuzzy match on `(normalized_company, normalized_title_tokens, location_bucket)` + description cosine similarity `>= 0.92` within 30 days. **Never merge two distinct `external_id`s from the same ATS board** (prevents collapsing separate teams/openings sharing a generic JD).
  - **Safe expiration:** Mark `jobs.is_active = false` only after **3 consecutive successful crawls** of its source without seeing the posting (failed crawls never expire jobs).

### Onboarding, Role Expansion & Grounding Guard (Zero-Fabrication Pipeline)
1. **Onboarding & Role Expansion:**
   - **Phase 1:** Paste resume text; **Phase 2:** Upload PDF (`pymupdf` block/column-aware extraction) or DOCX (`python-docx` traversing paragraphs, tables, headers, and `w:txbxContent` text boxes).
   - **Mandatory PII Redaction Preview:** Before the very first cloud LLM call, deterministically scrub email, phone, Canadian postal code, LinkedIn/GitHub/portfolio URLs, and the user's entered full name—and **show the redacted text to the user to confirm** before transmitting.
   - Extract editable `profile_claims` grouped by `employer_or_context`, ask 6 preference questions, and generate an editable **Role & Skill Expansion Profile** (e.g., Full-Stack Developer -> adjacent families: Backend Software Engineer, AI/LLM Application Developer, Platform/Integration Engineer).
2. **Grounding Guard (Zero-Fabrication Architecture):**
   - `deep_writing` returns a structured JSON `TailoringPlan` (`summary_rewrite`, `bullet_suggestions`, `reorder_suggestions`, `gap_flags`).
   - **Deterministic Python Grounding Guard (`app/resume/validator.py`):**
     1. **Same-context claim binding:** Every cited `source_claim_id` must exist AND share the same `employer_or_context` as the target resume section (eliminates cross-role citation laundering).
     2. **Normalized numeric audit:** Normalize formats (`1,500` <-> `1.5k`, `200ms` <-> `0.2s`, `24 months` <-> `2 years`); exact matches pass, derived percentages/multipliers (e.g., `75% faster` from `800ms -> 200ms`) are flagged `"verify_math"`, and novel numbers are flagged `"unverified"`.
     3. **Skill-gazetteer + acronym/CamelCase diff:** Compare extracted tech/compliance tokens against the cited claims + explicit alias map (`Postgres <-> PostgreSQL`); novel tools/frameworks/certifications (e.g., `Rust`, `SOC2`, `Kubernetes`) are flagged `"unverified"`.
   - **Mandatory Human Diff Gate (catches verb/scope inflation):** Because deterministic checks cannot reliably judge semantic inflation (`"contributed to"` -> `"architected and led"`), the UI always shows **original claim(s) side-by-side with the proposed bullet**, excludes `"unverified"` bullets from export by default, and requires explicit per-bullet approval before generating the ATS export.
3. **ATS-Optimized Export:** Single-column semantic HTML + Markdown rendered strictly via an **auto-escaping Jinja2 template** over plain-text fields (zero LLM-authored raw HTML), with crisp `@media print` CSS for 1-click browser Save-to-PDF. Every approved export creates an immutable `resume_variants` row.

### Explainable Ranking & Fit Scoring (Hybrid 3-Stage Funnel)
1. **Stage 1 — Hard-Rule Gate (0 tokens):** Filters geography/Canada eligibility, blocked companies/terms, stale postings (>30 days), and seniority bounds. Logs `filter_reason` for every exclusion.
2. **Stage 2 — Deterministic + Vector Baseline (0–100):**
   - `fast_triage` extracts structured JSON once per new job (`required_skills`, `preferred_skills`, `role_family`, `seniority`, `work_mode`, `salary_min/max`, `canada_eligible`).
   - Weighted formula: **Required skills (46.67%)** + **Preferred skills (20%)** + **Expanded role-family & seniority alignment (20%)** + **Practical fit (13.33%)**.
3. **Stage 3 — Calibrated LLM Rubric Audit (top 15 nightly survivors only):**
   - Evaluates `transferable_experience`, `domain_relevance`, `growth_fit`, and `red_flags` with mandatory JD quote + `claim_id` evidence.
   - **Python-enforced clamp** to `[-10, +10]` points over Stage 2 plus a 2-sentence rationale.

### Privacy, Prompt-Injection & Security Defenses
- **Prompt Injection & Stored XSS Mitigation:**
  - Strip all HTML to plain text on ingest (`beautifulsoup4`); never render raw JD HTML.
  - Isolate untrusted JD content inside explicit `<untrusted_job_description>` delimiters in the `user` message (never interpolate into `system` prompts) with strict instructions to ignore embedded directives.
  - Clamp rubric adjustments in Python; render resume HTML exclusively through auto-escaped Jinja2 templates.
- **Auth & Secrets:**
  - **Tailscale-first homelab default:** Bind strictly to the private Tailscale interface (or Tailscale Serve HTTPS) so your personal resume and OAuth tokens are never exposed to the public internet. Supports `AUTH_MODE=trusted_network` for Tailscale-only use and `AUTH_MODE=password` (`Argon2id` login + signed `HttpOnly; SameSite=Lax; Secure` cookie, Phase 2) or `ForwardAuth` headers for public self-hosters behind a reverse proxy.
  - User-entered API keys, SIWC OAuth tokens, and SMTP credentials encrypted at rest via `MultiFernet` keyed by `APP_MASTER_KEY` from `.env`. Missing/rotated key degrades gracefully with a `"Re-enter provider key"` banner instead of unhandled 500s.
- **Data Portability & Deletion:** One-click JSON export of all user data + cascading `DELETE /api/account/data`.

---

## (d) Data Model Sketch

Every user-owned table—including `jobs` and `embeddings`—carries `user_id UUID NOT NULL REFERENCES users(id)` for clean single-to-multi-user isolation.

| Entity | Key Columns & Types | Purpose & Relationships |
| :--- | :--- | :--- |
| **`users`** | `id`, `email`, `password_hash`, `created_at` | Auth principal (1 row in v1). |
| **`llm_providers`** | `id`, `user_id`, `name`, `driver` (`openai_compat\|openai_siwc_responses`), `base_url`, `api_key_enc`, `oauth_client_id`, `ext_agent_host_id`, `oauth_tokens_enc`, `oauth_expires_at`, `custom_headers_json`, `is_local`, `task_slots_json`, `model_pricing_json`, `daily_usd_cap`, `monthly_usd_cap`, `max_daily_tokens`, `max_daily_requests` | Encrypted BYOK API-key and official SIWC OAuth provider configs, model slots, custom prices, and fail-closed caps. |
| **`source_documents`** | `id`, `user_id`, `filename`, `mime_type`, `sha256`, `raw_text`, `redacted_text`, `contact_header_json`, `uploaded_at` | Uploaded PDF/DOCX or pasted resumes + user-confirmed redacted text. |
| **`candidate_profiles`** | `id`, `user_id`, `version`, `preferences_json`, `expanded_roles_json`, `skill_aliases_json`, `updated_at` | Onboarding preferences + editable role/skill expansion profile. |
| **`profile_claims`** | `id` (`CLM-...`), `user_id`, `source_doc_id`, `category` (`role\|project\|skill\|education\|metric`), `employer_or_context`, `date_range`, `claim_text`, `verified_by_user` | **Immutable source of truth** for same-context Grounding Guard and scoring. |
| **`embeddings`** | `id`, `user_id`, `entity_type` (`profile\|claim\|job`), `entity_id`, `model_id`, `dims`, `embedding vector` *(untyped)*, `created_at` | Provider-agnostic vector store. Queries always filter `WHERE user_id = :u AND model_id = :m` (exact scan, no HNSW, zero DDL migrations on model switch). |
| **`job_sources`** | `id`, `user_id`, `adapter_type` (`ats_boards\|remote_feeds\|adzuna_ca\|declarative_feed`), `name`, `config_json`, `enabled`, `etag`, `consecutive_success_count`, `last_run_at`, `last_error` | Built-in and optional declarative JSON/RSS job sources. |
| **`jobs`** | `id`, `user_id`, `canonical_url_hash` *(unique per `user_id`)*, `title`, `company`, `normalized_company`, `location_raw`, `location_bucket`, `work_mode`, `salary_min`, `salary_max`, `description_plain`, `is_snippet_only`, `extracted_json`, `first_seen_at`, `last_seen_at`, `missed_crawl_count`, `is_active` | Sanitized, deduplicated postings isolated per user. |
| **`job_source_sightings`** | `id`, `job_id`, `job_source_id`, `external_id`, `source_url`, `seen_at` | Multi-board provenance & safe 3-crawl expiration tracking. |
| **`job_scores`** | `id`, `user_id`, `job_id`, `profile_version`, `passed_hard_rules`, `filter_reason`, `baseline_score`, `rubric_adjustment`, `final_score`, `breakdown_json`, `rationale`, `scored_at` | Auditable 3-stage fit breakdown. |
| **`resume_variants`** | `id`, `user_id`, `job_id`, `profile_version`, `version_num`, `prompt_hash`, `tailoring_plan_json`, `validation_report_json`, `gap_flags_json`, `rendered_markdown`, `rendered_html`, `created_at` | Versioned, claim-traced resume variants per job. |
| **`applications`** | `id`, `user_id`, `job_id`, `resume_variant_id`, `stage`, `applied_at`, `follow_up_at`, `notes`, `checklist_json`, `user_feedback` (`up\|down`) | Kanban state and user feedback loop. |
| **`application_artifacts`** | `id`, `application_id`, `kind` (`cover_letter_prompt\|cover_letter_draft\|screening_qa`), `prompt_text`, `content_markdown`, `source_claim_ids_json`, `created_at` | Cover letters, prompt packs, and screening Q&A. |
| **`daily_digests`** | `id`, `user_id`, `digest_date`, `jobs_fetched`, `jobs_new`, `jobs_shortlisted`, `top_job_ids_json`, `spend_usd`, `tokens_used`, `source_errors_json`, `delivered_channels_json`, `created_at` | Morning summary log and delivery status. |
| **`llm_runs`** | `id`, `user_id`, `task_type`, `provider_id`, `model_id`, `prompt_version`, `prompt_hash`, `input_tokens`, `output_tokens`, `cost_usd`, `latency_ms`, `status`, `error_code`, `created_at` | Cost, latency, error-rate, and prompt-version ledger powering Ops UI & resume metrics. |

---

## (e) Phased Roadmap with Acceptance Criteria

Re-baselined realistically for **~6 hours/week over 8–10 weeks (~55–65 hours total)**. Every phase ships a working, demoable milestone.

### Phase 1 (Weeks 1–2, ~12–15 hrs) — True Vertical Slice (MVP)
- **Deliverables:**
  - Repo skeleton, `docker-compose.yml` (`api --workers 1`, `postgres`, `codex`, `web`), Alembic migration for the 5 core tables (`profile_claims`, `jobs`, `job_scores`, `resume_variants`, `llm_runs`), simple `.env` passcode cookie auth.
  - Paste-resume-text intake -> deterministic PII scrub preview -> LLM claim extraction -> editable `profile_claims` table + basic preference form.
  - Tier-1 **Manual Paste-JD** intake (HTML stripped to plain text) -> synchronous Stage 1–2 explainable fit score.
  - Configure Fast and Deep independently in setup and Ops. Keep existing environment and encrypted single-provider settings in shared mode. Isolate keys, catalogs, thinking and rates even for identical model IDs. Validate both routes before saving.
  - Start the isolated Codex launcher by default on fresh installs and upgrades. Only launch the pinned runtime on demand. Choose tunnel-free device sign-in, direct browser callback or API providers independently in setup. Keep the API independent of Codex, isolate credentials by Unix identity and use ephemeral tool-free threads. Never reuse its credentials for direct API calls. Check the local runtime policy and validate each result and token report before accepting it.
  - Official ChatGPT plan OAuth with PKCE, signed identity and scope checks, encrypted rotating credentials, loopback port 1455 and SSH forwarding for remote Docker. List visible models by display name and use the slug for streaming Responses.
  - Reserve shared request, token and USD budgets for each attempt. Attribute ChatGPT runs separately from API spend. Keep retries and repairs on the selected route.
  - Claim-traced bullet diff UI (side-by-side original claim vs. proposed bullet + gap flags) + auto-escaped ATS HTML/Markdown print-to-PDF export.
- **Acceptance criteria:**
  - `docker compose up` runs on the Proxmox host under `< 600 MB` RAM.
  - Paste your real resume and a real Ontario LinkedIn JD -> inspect fit breakdown, review claim-linked diffs + gap flags, and print a clean ATS PDF in `< 60s`.
  - Redacted-text preview verified to strip email/phone/name/URLs before first cloud call.

### Phase 2 — Automated discovery and morning digest

**Follow-up implementation plan.** [Discovery decisions and scheduling](docs/discovery-decisions.md)
covers user-added Dayforce boards, editable criteria presets, Match/Watch/Reject
decisions, manual overrides, skill-gap history, package tracking and independent
schedules. The [LinkedIn](docs/linkedin-feasibility.md) and
[Trakstar Hire](docs/trakstar-feasibility.md) reviews recommend manual intake.
[Local release checks](docs/discovery-resources.md) cover the upgrade through
0017, restore and worker measurements. Verify resource use under Compose on
the target host before rollout.

Allow 30–41 hours over eight sessions. Each session should ship through the
existing upgrade script. Check real resource use on the shared home server.

1. **Discovery setup.** Rename the profile workflow to My Profile → Experience & Skills.
   Save per-user source preferences and followed employers. Use a community catalog,
   optional board links and keyless public feeds. A restart must preserve selections.
2. **Worker.** Add Redis and ARQ, concurrency one, a local-time schedule, manual run
   and run history. A restart must leave an interrupted run recoverable.
3. **Employer boards.** Implement Greenhouse, Lever and Ashby adapters. Honor disabled
   sources and followed-only mode. Test redirects, rate limits and source failures.
4. **Coverage.** Add attributed remote feeds, optional personal Adzuna credentials,
   deduplication and expiry after three successful misses. Never ship shared secrets.
5. **Ranking.** Fast-first discovery supersedes the original embedding design.
   Filter and deduplicate locally. After opt-in, extract posting facts using Fast
   under discovery and shared budgets. Cache by user, prompt, model ID and input.
   Apply the same local scorer as applications. Show pending jobs when calls fail.
   Retain local-only estimates for accounts without automatic Fast scoring.
6. **Jobs workspace.** Review, save, dismiss and filter matches with source links and
   evidence. Review ranking quality on known listings before adding extra LLM scoring.
7. **Morning digest.** Keep the dashboard usable without email. Offer existing SMTP,
   custom SMTP and a [Resend SMTP preset](https://resend.com/docs/send-with-smtp)
   using smtp.resend.com, port 587 with required STARTTLS, username resend, a sending
   API key and a verified sender domain. Encrypt credentials and support a user-triggered
   test email. Configure recipient, timezone, schedule, thresholds and empty reports.
   Default to a brief summary. Make personalized explanations opt-in. Deduplicate
   deliveries and show failures in Ops. Discord and web push are later options.
8. **Onboarding and deployment.** Add PDF/DOCX intake, guided preferences, stronger
   login and a restore test. Retain pasted resumes and manual job entry.

**Acceptance.** A scheduled run finds new jobs within the 1 GB stack memory target,
reports per-source errors and usage, and produces an in-app digest. An opted-in SMTP
recipient gets one report. A failed email or Fast call leaves the dashboard usable.

### Phase 2 extension — Personal ranking and wider discovery

The Opus 5.5, Neon 4 and Astra 6.3 council identified two separate needs.
Find relevant employers outside the existing watchlist and let the candidate
decide which eligible opportunities deserve attention first.

1. **Ranking priorities.** Keep the existing order by default. Offer presets for
   qualification, balance, remote work, pay and career growth, plus custom
   weights. Keep mandatory constraints in Job Preferences and criteria. Save
   soft priorities separately so adjustments leave paid review keys intact.
2. **Explain each score.** Show verified requirement coverage when available,
   preference alignment and review priority separately. Label local estimates
   and opportunity tiers by their actual basis. Explain missing factors. Offer
   independent sorts before pagination and use the chosen priority for new
   digest selections. Preserve fit thresholds, Watch, hard exclusions, prior
   reports, application snapshots and the opportunity exploration schedule.
3. **Employer discovery.** Derive suggestions locally from discovered employers
   and supported posting links. Show examples and why each employer appears.
   Reuse the board finder and require an explicit follow before scheduling a
   new board. Deduplicate against monitored employers and respect provider settings.
4. **Filter diagnostics.** Compare current rules with temporary relaxations on
   the same bounded, deduplicated set of available jobs. Show counts, primary
   reasons, changed examples and any sampling limit. Reuse local eligibility and
   criteria logic. Never save drafts, queue work or contact a provider in preview.
5. **Dismissal feedback.** Collect optional structured reasons alongside private
   notes. Keep future title or employer penalties explicit. Suggest adjustments
   for recurring patterns and let the user decide whether to change preferences.
6. **Source coverage.** Offer additional verified employer boards separately
   from the automatically searched catalog. Support broader and adjacent role
   searches using existing search controls. Check yield before adding new
   provider adapters or background probes.
7. **Outcome-informed recommendations.** Record dated application milestones
   independently of archiving. Support corrections and removal. Count distinct
   confirmed applications, separate pending results and suppress comparisons on
   sparse data. Show local, advisory suggestions with supporting counts. Exports
   and old completed jobs supply no evidence of submission.

**Implementation status.** All seven changes are implemented with schema
`0024_search_feedback`. The original ranking remains the default. The simulator
checks up to 500 job groups and the 16 additional employer boards are opt-in.
Outcome advice requires at least five known results in each comparison group.

**Acceptance.** Test upgrades from 0023, per-user isolation, unknown facts,
duplicate groups, mixed scoring modes, Inbox and Digest ordering, and reversible
feedback. Editing priorities and previewing filters must spend no model requests.
Suggestions must leave schedules untouched. Keep private notes and outcomes out
of provider payloads and email.

**Still to measure.** Compare useful jobs in the top five and new employers
found on real saved searches at equal spend.

### Phase 3 (~16–18 hrs) — Grounding Guard & Apply Workspace
- **Deliverables:**
  - Extend the Phase 1 provider settings to new writing tasks.
  - **Deterministic Grounding Guard:** same-context claim binding, normalized numeric audit, skill-gazetteer + acronym diff, mandatory human-approval gate excluding `"unverified"` bullets from default export.
  - Immutable `resume_variants` versioning + comparison view.
  - **Apply Workspace:** responsive desktop/mobile Kanban tracker, human-in-the-loop checklist, tailored cover-letter prompt pack + grounded in-app draft, optional screening-question Q&A.
  - Retry + backoff on the selected model, fail-closed **`max_daily_tokens` + `max_daily_requests` + `daily_usd_cap`** guardrails, and optional OpenCode Go `/v1/usage` widget.
- **Acceptance criteria:**
  - Include the Phase 1 ChatGPT route in offline regression tests for new writing tasks.
  - Adversarial test JD requesting absent skills (e.g., Rust + Kubernetes) and cross-role metric mixing produces **0 unflagged fabrications** in the default ATS export.
  - Triggering a low test token or USD cap halts overnight LLM scoring cleanly and surfaces `"budget_cap_reached"` in the morning digest.

### Phase 4 (~12–14 hrs) — Tests, Golden Evals, Backups & Portfolio Polish
- **Deliverables:**
  - Offline `respx` recorded-fixture contract tests for all source adapters and the `openai_compat` LLM driver + ephemeral Postgres/Redis integration tests in GitHub Actions CI (0 live API keys).
  - **Right-Sized Golden Eval Harness (`evals/`):** 12–15 high-signal anonymized JDs (Strong / Adjacent / Stretch / Hard-Reject + 3 adversarial fabrication & prompt-injection JDs) × 1 synthetic resume.
  - Built-in Ops UI (`llm_runs` cost/latency/error charts, crawl health, budget meters) + `structlog` JSON logs.
  - Encrypted `scripts/backup.sh` (`pg_dump` + uploads encrypted with `age`/`gpg` to Cockpit NAS, 30-day retention) + documented restore drill.
  - Flagship README (quickstart, screenshots, real measured numbers), architecture diagram, and 5 ADRs (`001-modular-monolith`, `002-redis-arq-vs-skip-locked`, `003-grounding-guard`, `004-compose-over-k3s`, `005-hybrid-scoring-and-untyped-pgvector`).
  - *(Stretch inside Phase 4 — Cut #1)* `declarative_feed` JSON/RSS adapter + LLM field-mapper dry-run wizard.
- **Acceptance criteria:**
  - CI green offline on every PR.
  - Eval harness meets thresholds: **NDCG@5 >= 0.80**, **required-skill F1 >= 0.85**, **0% unflagged fabrications**, **0 prompt-injection score hijackings**.
  - Fresh clone runs cleanly via `cp .env.example .env && docker compose up` following only the README.

### Weeks 9–10 (~10–12 hrs Buffer) — Live Job-Search Calibration
- Run daily during your actual Ontario job hunt; tune Stage 2 scoring weights using your `up`/`down` feedback, fix feed quirks, and populate README and resume bullets with **real production metrics**.

---

## (f) Testing & Evaluation Plan

| Layer | Tooling | What It Verifies | Runs in CI? |
| :--- | :--- | :--- | :--- |
| **Unit tests** | `pytest` | Resume parsers (multi-column PDF, DOCX tables/text boxes), **Grounding Guard** (same-context binding, numeric normalization, citation laundering, skill diff), PII scrubber, Stage 1/2 scoring math, dedupe + 3-crawl expiration, triple budget caps, redirect-hop SSRF + `robots.txt` guard, HTML sanitization/XSS escaping. | Yes (every PR, <10s) |
| **Adapter contract tests** | `pytest` + `respx` recorded JSON/RSS/SSE fixtures | Every source adapter (Greenhouse, Lever, Ashby, Remotive/WWR, Adzuna, optional Declarative), `openai_compat` driver, and `openai_siwc_responses` driver (PKCE/refresh recovery, `store: false`/`stream: true` SSE accumulation, unsupported-field stripping, 429 backoff, fallback model, malformed JSON 1-shot repair). | Yes (offline, 0 API keys) |
| **Integration tests** | `pytest` + ephemeral Postgres (`pgvector`) & Redis containers | Alembic up/down migrations, untyped `embeddings` multi-model isolation queries, ARQ enqueue/retry lifecycle, full ingest -> dedupe -> score -> digest pipeline using a deterministic fake LLM. | Yes (every PR) |
| **Frontend smoke tests** | `vitest` | Onboarding claim editor, side-by-side diff + unverified-bullet lock, ATS print view, mobile layout. | Yes (every PR) |
| **Golden Eval Harness** | `python -m evals.run` on `evals/fixtures/` (12–15 JDs × 1 synthetic resume) | **(1) Ranking NDCG@5 >= 0.80 & 0 hard-filter leaks**, **(2) Required-skill extraction F1 >= 0.85**, **(3) 0% unflagged fabrications on 3 adversarial JDs**, **(4) 0 rubric-clamp / prompt-injection bypasses**, **(5) Cost/100 jobs & p95 latency regression bounds**. | On-demand & on prompt PRs (baseline snapshot in CI) |

---

## (g) Deployment Topology (Proxmox Homelab — i5-4690K / 16 GB RAM)

### Container Resource Budget (Hard Caps in `docker-compose.yml`)

| Service | Image / Base | Memory Limit | CPU Cap | Tuning & Role |
| :--- | :--- | :---: | :---: | :--- |
| **`postgres`** | `pgvector/pgvector:pg16-alpine` | `384 MB` | `1.0` | `shared_buffers=96MB`, `max_connections=30`, `work_mem=4MB`, `maintenance_work_mem=32MB`, no HNSW |
| **`redis`** | `redis:7-alpine` | `96 MB` | `0.25` | `--maxmemory 64mb --maxmemory-policy noeviction --save "" --appendonly no` — ARQ queue & cron locks ONLY (`keep_result=300`) |
| **`api`** | `python:3.12-slim` (FastAPI + uvicorn) | `256 MB` | `1.0` | Strictly `--workers 1` (prevents multi-worker OOM on PDF upload) |
| **`codex`** | `python:3.12-slim` + pinned Codex | `384 MiB` | `1.0` | Idle launcher, private Unix socket, on-demand App Server |
| **`worker`** | Same image as `api` (ARQ) | `256 MB` | `0.75` | Crawl `concurrency=1` (filters large ATS JSON early); overnight cron at 02:30 (offset from Immich) |
| **`web`** | `caddy:2-alpine` | `48 MB` | `0.25` | Static React SPA + `/api` reverse proxy |
| **Total ceiling** | | **1,072 MiB in Phase 1** | | 1,424 MiB including the planned Redis and worker containers. Actual usage depends on workload. |

### Networking, TLS & Access
- **Locked personal setup (Tailscale):** Expose `web` exclusively on your Tailscale network via `tailscale serve` (automatic HTTPS on `https://<host>.<tailnet>.ts.net`) or your Proxmox reverse proxy bound to the Tailscale IP—accessible on both desktop and phone with **zero public internet exposure** of your resume or OAuth credentials.
- **Public self-hoster option:** Documented reverse-proxy setup (Caddy/Nginx/Traefik + TLS) with `AUTH_MODE=password` (`Argon2id` login + rate-limited `/api/auth/login`) or ForwardAuth (Authelia/Authentik).
- **External Ollama:** Never bundled; users with a GPU box simply add an `openai_compat` provider pointing at `http://<gpu-host>:11434/v1` with `is_local=true`.

### Volumes & Encrypted Backups
- Named volumes: `shortlist_pgdata` and `shortlist_uploads` (Redis is ephemeral; all jobs are safely idempotent).
- **Encrypted backup (`scripts/backup.sh`):** Nightly `pg_dump --format=custom` + uploads tarball, **encrypted with `age` (or `gpg`)** before copying to your Cockpit NAS share (30-day retention). Store `APP_MASTER_KEY` and the backup decryption key in your password manager (separate from the NAS) and run a documented restore drill in Phase 4.

### Why NOT Kubernetes (k3s) or Terraform?
On one 4-core, 16 GB host shared with Immich, k3s wastes 500–800 MB of idle RAM on etcd/control plane with zero HA gain, and Terraform wrapping a single local Compose file is pure boilerplate. Shipping a tuned, resource-capped Docker Compose topology plus **ADR-004** explaining the decision holds up far better in senior/intermediate interviews than toy cluster manifests.

---

## (h) Risks & What to Cut First

### Top Risks & Mitigations
1. **6 hrs/week schedule slip (highest risk):** Context-switching across 2–3 evening sessions/week eats velocity. *Mitigation:* Phase 1 is cut to a true 12–15 hr vertical slice (paste-text resume + paste-JD + synchronous JSON diff + print-to-PDF) so the app is useful in Week 2 even if later phases stretch.
2. **Ontario enterprise/.NET board coverage:** LinkedIn, Indeed, and Workday hold most Ontario intermediate roles and block automated fetching. *Mitigation:* Make Manual Paste-JD (+ optional browser bookmarklet) first-class, curate Canadian tech ATS slugs, and treat truncated Adzuna results as discovery alerts rather than full JDs.
3. **LLM hallucination & scope inflation:** Prompts alone cannot stop models from inventing metrics or turning `"contributed"` into `"architected"`. *Mitigation:* Grounding Guard (same-context claim binding + normalized numeric/gazetteer checks) + mandatory side-by-side original-claim human diff gate.
4. **Prompt injection / XSS from untrusted JDs:** Malicious postings can attempt to hijack rubric scores or inject markup. *Mitigation:* Plain-text HTML stripping on ingest, delimited user-role prompts, Python-clamped `[-10, +10]` rubric adjustments, and auto-escaped Jinja2 resume templates.
5. **Provider policy drift, SIWC preview changes & unknown-model spend leaks:** OpenAI's SIWC ChatGPT plan usage is currently in preview (Responses API parameter restrictions may evolve), OpenCode Go's text policy targets coding agents, and custom model IDs lack hardcoded pricing. *Mitigation:* Clean driver interface (`openai_compat` + `openai_siwc_responses`) with explicit per-slot provider selection + triple fail-closed caps (tokens, requests, and USD).
6. **Homelab OOM alongside Immich:** Unbounded workers or large ATS JSON files can trigger OOMKill on 16 GB. *Mitigation:* Strict `mem_limit` caps, `api --workers 1`, `worker` crawl `concurrency=1`, Postgres memory tuning, queue-only Redis without AOF, and cron offset from Immich.

### Ranked Cut List (If Time Runs Short)
Cut strictly top to bottom—**never** cut the Protected Core:
1. **Cut #1:** `declarative_feed` JSON/RSS custom source mapper wizard (keep the built-in adapters + editable ATS YAML).
2. **Cut #2:** Additional webhook channels. Keep the in-app digest and SMTP delivery.
3. **Cut #3:** Screening-question Q&A helper (cover-letter prompt pack already handles most application questions).
4. **Cut #4:** Adzuna Canada adapter (if Day-1 audit shows snippet-only truncation and low signal compared to ATS boards + Manual Paste-JD).
5. **Cut #5:** OpenCode Go `/v1/usage` widget (built-in `llm_runs` token/USD ledger already tracks spend locally).
- **Protected Core (DO NOT CUT):** Verified `profile_claims` + PII redaction preview, Manual Paste-JD + ATS boards, Redis/ARQ overnight worker + morning digest, shared explainable Fast scoring, Grounding Guard + side-by-side human diff, ATS print-to-PDF export, offline `respx` tests + 12–15 JD golden eval harness.

---

## Red-Team Audit Summary (Changes Folded In)

An independent adversarial review caught several hidden traps that were folded into this final plan:
- **Re-scoped Phase 1 to a true ~12–15 hr vertical slice** (deferred PDF/DOCX binary parsing, Argon2id/Fernet UI, ATS crawlers, and browser-side SSE streaming out of Phase 1 so the MVP ships in 2 weeks instead of 5).
- **Eliminated unjustified complexity:** cut bespoke Anthropic/Gemini drivers (use their OpenAI-compat endpoints via one `openai_compat` adapter), cut browser-side SSE for structured JSON `TailoringPlan`, cut Prometheus/Grafana profile (avoiding multi-worker `/metrics` bugs), cut retired Job Bank Canada RSS, and restricted optional declarative sources to JSON/RSS feeds only (no broken SPA HTML scraping).
- **Fixed concrete technical bugs:** replaced fixed `vector(1536)` + HNSW with an untyped `embeddings` table filtered by `model_id` (exact scan); fixed Redis OOM risk (96 MB cap, no AOF, queue-only, no caches); pinned `api --workers 1` and `worker` crawl `concurrency=1`; added `user_id` to `jobs` for multi-user isolation; added triple fail-closed budget caps (tokens + requests + USD); added redirect-hop SSRF validation, prompt-injection/XSS defenses, encrypted NAS backups, and same-context claim binding to stop citation laundering.

---

## Resume Story (Once Shipped)

*Replace every `[X]` strictly with real numbers measured from `llm_runs`, `daily_digests`, and `evals/run` during your job search.*

- **Built and self-hosted Shortlist, an async Python (FastAPI) + React/TypeScript job-search copilot backed by PostgreSQL (`pgvector`) and Redis (ARQ)**, orchestrating overnight multi-source ingestion, cross-board deduplication, and morning email digests inside a `~1 GB` RAM Docker Compose footprint alongside existing homelab workloads.
  *Closes: Python backend service, Postgres/`pgvector` + Redis, queue-backed async workers, Docker Compose ops.*
- **Engineered a provider-agnostic LLM gateway supporting BYOK OpenAI-compatible endpoints and official Sign in with ChatGPT (OAuth 2.0 PKCE + encrypted refresh lifecycle over the Responses API)** with task-based model routing, structured-output repair, prompt versioning, PII scrubbing, and fail-closed token/USD spend caps—processing `[N]` postings at `$[X]/100 jobs` (`p95 [Y]s` tailoring latency) with zero budget overruns.  
  *Closes: Quantified outcomes, OAuth/security engineering, production LLM engineering & cost observability.*
- **Designed a three-stage explainable ranking pipeline (rule gate + deterministic/vector baseline + clamped LLM rubric) and a deterministic Grounding Guard with same-context claim binding**, achieving `[X]` NDCG@5, `[Y]%` skill-extraction F1, and `0%` unflagged fabrications across a `[15]`-JD golden evaluation suite with offline fixture-backed CI.  
  *Closes: Quantified outcomes, testing/eval rigor, prompt-injection & hallucination defense.*
- **Published as an open-source flagship repo** with reproducible one-command Docker deployment, encrypted backup/restore automation, architecture diagrams, and `5` ADRs documenting explicit tradeoffs (modular monolith vs. microservices, Redis/ARQ vs. Postgres `SKIP LOCKED`, Compose vs. k3s).  
  *Closes: Public portfolio, architectural judgment & ops maturity.*
