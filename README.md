# Shortlist

**Self-hosted, low-footprint job-search copilot** with verified source-of-truth resume claims, explainable fit scoring, and claim-traced resume tailoring.

Designed to run quietly on a modest Proxmox homelab server alongside existing services, accessed privately over Tailscale.

> **Full architecture, roadmap, data model, and tradeoffs:** see [`PLAN.md`](./PLAN.md).

## Architecture

```text
Browser (Tailscale / LAN)
  └─► web (Caddy 2, 48 MB cap) ──► static React + TS + Tailwind SPA
        └─► /api/* ──► api (FastAPI, --workers 1, 256 MB cap)
                         ├─► codex (private Unix socket, 384 MiB cap)
                         ├─► postgres (pgvector/pgvector:pg16, 384 MB cap) ◄─┐
                         └─► redis (96 MiB cap, internal only) ◄────────────┤
                                                  worker (ARQ, 256 MiB cap) ┘
```

- **Backend (`backend/`):** Python 3.12+, FastAPI, async SQLAlchemy 2, Alembic, Pydantic v2, `structlog` (with secret/PII log scrubbing).
- **Database:** PostgreSQL 16 + `pgvector` tuned for low RAM (`shared_buffers=96MB`, `max_connections=30`).
- **LLM Gateway (`backend/app/llm/`):** Independent Fast and Deep routes using ChatGPT plan access, Anthropic’s Claude Messages API, or an OpenAI-compatible client (OpenCode Go, OpenCode Console, OpenAI API, OpenRouter, external Ollama), bounded retries, JSON Schema + Pydantic validation with at most one targeted repair, versioned hashed YAML prompts (`backend/app/prompts/`), per-attempt `llm_runs` accounting, and fail-closed daily/monthly request/token/USD caps.
- **Privacy-Safe Resume Intake (`backend/app/resume/`, `backend/app/api/`):** PDF, DOCX and pasted text with deterministic local PII scrubbing (full name, email, phone, Canadian postal codes, URLs), local-only contact header storage, explicit SHA-256 confirmation of reviewed redacted text before any model call, source-linked unverified draft claims, and user-scoped profile/claims CRUD.
- **Frontend (`frontend/`):** React + TypeScript + Vite + Tailwind CSS served by Caddy with a responsive profile, job ranking, review, export and usage workflow.
- **Auth:** Tailscale-first `AUTH_MODE=trusted_network` (auto-seeds `default@local`), with optional Argon2id password login over HTTPS and legacy passcode support.

## Start Shortlist

On the intended private host, install Docker with Compose v2 and OpenSSL.
From this checkout, run one command.

```sh
./start.sh
```

Open http://127.0.0.1:8080. The script starts all four services, runs the
migrations through the API entrypoint and waits for healthy containers. On a
fresh checkout it creates a private `.env` with a random PostgreSQL password,
an empty model key and `MAX_DAILY_REQUESTS=0`. This allows local onboarding
without provider charges. It preserves an existing `.env`. Keep this file with
your private backups. A populated database volume retains its original password.

On Linux amd64 and arm64, the default stack includes the private Codex
launcher. The first build downloads the pinned runtime. The launcher waits
for a request on a private socket. Startup never signs you in or runs a
model. With the generated `.env` in place, `docker compose up` starts the same
services. No provider settings or Compose profile edits are required.

The API and web app do not depend on Codex. To run only the web app, API
and database with an existing `.env`, use `docker compose up --build -d web`.
API keys, local models and direct ChatGPT sign-in still work in this mode.

### Connect Fast and Deep

In setup or **Settings → Models & system → Model connection**, use **Connect your providers** to
sign in or paste a key. Select **Add provider** for each additional account.
Each connection has a number so you can tell two keys for the same service apart.

Under **Choose your models**, select a **Fast provider** for job postings and a
**Deep provider** for resume extraction and tailoring. Both can use the same connection. For example,
choose OpenCode Go and DeepSeek V4.1 Flash for Fast, then your existing ChatGPT
connection and Astra for Deep if available. Changing assignments preserves
sign-ins. Each selection has its own model and thinking level.

**Test & save** checks the selected models on new or changed connections.
Previously tested connections offer **Save changes** when you edit models,
thinking levels, rates or limits. Swapping tested connections between Fast
and Deep also skips model tests. A model catalog lookup can still occur.
Changing credentials or endpoints, selecting an unused connection for the
first time or recovering a rejected setup requires testing. Shortlist saves
the connection list, including unused keys, after required checks pass. Use
**Remove connection** and save to drop an API key. Sign-ins and disconnections
take effect immediately. Disconnect a signed-in account before removing it.
Retries and JSON repairs stay on the original provider. The two historical
registrations for each ChatGPT sign-in method are retained as independent
accounts. Either account can serve either task.

#### Tunnel-free ChatGPT through Codex

For a private self-hosted installation, select **ChatGPT via Codex · Device code**.
The [official Codex App Server](https://learn.chatgpt.com/docs/app-server)
manages both device authorization and inference. It needs an eligible ChatGPT
account with Codex access. Availability, models and limits depend on your
account and workspace. Keep this single-user workspace private. Anyone who can
enter the workspace can use connected accounts. Do not expose it as a public
or hosted service.

The `codex` service needs outbound HTTPS and publishes no port. Device
authorization works without a browser callback or SSH tunnel. Compose still
reserves host loopback port 1455 for the separate direct sign-in option.
If no code appears, run `./upgrade.sh` to rebuild the launcher with readable
startup files, check `docker compose ps codex` and confirm the service can
reach `auth.openai.com` over HTTPS.

**Sign in and choose models**

1. Enable [device code login](https://learn.chatgpt.com/docs/auth) in
   ChatGPT **Settings → Security**. For a managed workspace, an administrator
   may need to enable it in workspace permissions. In onboarding or **Settings → Models & system → Model connection**, choose **ChatGPT via Codex · Device code** under
   **Connect your providers**.
2. Click **Get device code**. Open the verification link or scan the locally
   rendered QR, then enter the temporary code on OpenAI's page. The QR contains
   only the fixed verification URL. Never share the code. Shortlist checks for
   completion for up to ten minutes. Cancel and restart if you close the page,
   lose the code, or it expires.
3. Select a visible model and supported effort. The runtime catalog may be
   cached, so **Test & save** verifies actual access. Usage labels Codex plan
   runs and counts their reported tokens. One Shortlist attempt reserves one
   turn, including each retry or repair. Codex can perform internal transport
   retries within a turn. Plan usage may consume credits and adds no API USD.
   A rejected model or unavailable runtime stops the operation.
4. **Log out of Codex** signs out that connection immediately for both tasks.
   Switching providers leaves the registration available until logout.

If Codex stops responding before showing a code after an upgrade, rebuild the
launcher with `docker compose up -d --build codex`. Older images could leave
the launcher unreadable to its restricted user. Keep the state volume private.
For code request timeouts, check outbound HTTPS from the Codex service to
`auth.openai.com`. If approval fails, check device login permissions and
request a fresh code.

**Isolation and resource costs.** The service pins
[Codex 0.177.4](https://github.com/openai/codex/releases/tag/rust-v0.177.4)
with per-architecture SHA-256 checks. A small launcher starts a process on
demand over a private Unix socket. Its container has a separate network,
a 384 MiB memory ceiling, one CPU and a 32 MiB temporary filesystem. Budget
additional memory during sign-in and inference beyond the base stack. Cold
starts and high effort can increase latency.

The launcher drops privileges to a distinct Unix identity per user and
registration. Codex owns its private file-based credentials in the persistent
`codex_state` volume. Use encrypted host storage for encryption at rest.
Never mount an existing Codex home, copy sessions, or share this volume
between installations. The API sees only a non-secret connection marker
in `shortlist_keys`. Upgrade backups exclude Codex sessions. After losing
state, sign in again. Codex receives no application environment or keys.
Each turn uses an empty working directory, an ephemeral thread, no execution
environment, no tools or approvals, and local schema validation. The adapter
rejects unexpected runtime versions, policy changes, tool events or missing
usage. Device codes stay in memory during verification.

#### Direct ChatGPT plan setup (loopback)

Shortlist uses [OpenAI's official open-source sign-in flow](https://developers.openai.com/siwc/token-sharing-open-source)
for private self-hosting. Eligibility and available models depend on the
account and workspace. Select **ChatGPT direct · Browser callback** to use
your eligible ChatGPT plan, including Plus. **OpenAI API · API key** uses
separate API billing.

1. Open Shortlist over private HTTPS, localhost, or HTTP directly over
   Tailscale. For HTTP use the server’s Tailscale IPv4 or IPv6 address or
   full MagicDNS name, for example `http://home.tail123.ts.net:8080`.
   For a private LAN IP, short hostname, or name ending in `.lan`, `.local`,
   `.internal` or `.home.arpa`, check the displayed address and port under
   **ChatGPT direct**. Choose **Trust this address** before starting sign-in.
   This saves one LAN address per user for Fast and Deep immediately. It
   replaces any earlier UI approval. **Remove trust** disables manual returns
   at that address without disconnecting ChatGPT. An existing server setting
   `CHATGPT_HTTP_ORIGIN` overrides the UI and can pin a custom domain.
   Anyone with access to the shared workspace can change UI settings. A Tailscale
   subnet router may leave the final LAN hop unencrypted. Enable this only
   on a trusted network with access restricted to your devices. Use the
   same address and port throughout sign-in. The reverse proxy must
   preserve the original Host and must not log request bodies. Keep port 1455 private. On the browser
   computer, make sure no unrelated service is listening on that port.
2. The **ChatGPT return URL** box appears below **Continue with ChatGPT**
   before sign-in. If it is missing, hard-refresh the page after upgrading.
   If the old interface persists, run `./start.sh` from the upgraded checkout
   to rebuild the services, then reload. Start a fresh sign-in after a reload.
   Choose **Continue with ChatGPT**, approve access and keep the original
   setup tab open. [OpenAI's redirect](https://developers.openai.com/siwc/token-sharing-open-source/self-hosted-vms)
   goes to the browser computer. Local installations and existing SSH
   forwards can complete automatically. On a remote installation the
   localhost page may fail to load. Copy its entire address into **ChatGPT
   return URL** in the original Shortlist tab and click **Finish sign-in**
   within five minutes. This manual delivery option is provided by Shortlist.
   Never send the address to anyone or paste it into a chat. Start over if
   you closed or refreshed setup, shared the address or started another attempt.
   Shortlist validates the pending registration and exchanges the one-time
   code using PKCE. It never visits the pasted URL. Choose the signed-in
   provider for Fast, Deep or both.
3. Pick from the account's [visible models](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference).
   Shortlist shows display names and sends the corresponding slugs. It sends
   a fresh input array to `/v1/responses` with `store: false` and `stream: true`,
   waits for completion and validates JSON locally. No model ID or API price
   needs to be entered for ChatGPT.
4. Review the shared limits and **Test & save**. Usage labels plan runs separately.
   Tests, retries and repairs consume requests and tokens. Plan runs add no
   API dollars to the ledger and may consume plan allowance or credits.
   [Manage usage in ChatGPT](https://chatgpt.com/settings/usage) for plan or
   app limits. Local reservations estimate output because this
   [preview](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
   disallows an output token ceiling. A single response can exceed the estimate.

OAuth sign-in and **Disconnect ChatGPT** take effect immediately, even if
you cancel model edits. Switching providers leaves the registration available.
Disconnect attempts remote revocation and clears local tokens. If revocation
cannot be confirmed, disconnect Shortlist in ChatGPT settings. A terminal
refresh failure requires signing in again. No cookie, pasted token, client
secret or third-party client ID is needed.

#### API and local setup

1. Choose Claude by Anthropic, OpenCode Go, OpenCode Console, OpenAI API,
   OpenRouter, Local or Custom. Paste the provider key or finish typing and leave
   the key field. Shortlist lists models automatically.
   **Settings → Models & system → Model connection** reopens the list using
   the saved key on the server. **Refresh models** retries discovery.
2. Search **Fast model** for job extraction. Choose **Deep
   model** for resume extraction and tailoring. Each has its own **Thinking** selector. For example,
   you can use the same model with low effort for extraction and high effort
   for writing when it supports both. **Provider default** omits the thinking
   parameter. If no levels are verified, only the default is offered.
3. For Go, check the subscription usage percentages and choose from the list.
   For API billing, review the price source and both base rates in **USD per million tokens**.
   Only shared connections share one price for the same ID. Edit a rate if your contract
   differs. When listing fails or a private model is missing, enter its exact
   ID and prices manually. Enter zero only for a known free rate.
4. In **Usage limits**, choose a positive limit or **Unlimited** independently
   for requests per day, tokens per day, daily USD and monthly USD. Expand
   **Token and USD limits** to see all four. Zero still pauses access. These
   limits apply across providers, including after switching to a paid API.
   Unlimited removes Shortlist’s cap, not provider quotas or charges.
   On new connections, confirm **Test & save** for one small JSON check per combination
   of provider, model and thinking setting. Different modes on one model use two checks.
   Only successful checks replace the saved connection. Each attempt counts
   against your limits and may incur charges. No resume or profile is included.

**Claude by Anthropic**

Select **Add provider → Claude by Anthropic** and paste an Anthropic API key.
[Claude API billing](https://support.claude.com/en/articles/9876003-why-is-claude-api-usage-billed-separately-from-my-paid-claude-plan)
applies. Assign Claude to Fast, Deep or both. For example, keep OpenCode Go
on Fast and choose Claude for Deep. Check the rates before **Test & save**.

Shortlist lists models and supported effort levels through Anthropic’s
[Models API](https://platform.claude.com/docs/en/api/models/list) and requests
[structured JSON](https://platform.claude.com/docs/en/build-with-claude/structured-outputs/raw-json-schema)
through the Messages API. For environment setup, set
`LLM_BASE_URL=https://api.anthropic.com/v1`, use the Anthropic key for
`LLM_API_KEY`, set `LLM_FAST_MODEL` and `LLM_DEEP_MODEL` to your Claude model
IDs, and enter their rates in `LLM_MODEL_PRICING_JSON`.
Claude model IDs selected through OpenCode or OpenRouter stay on those services.

**How API discovery works**

The authenticated Shortlist route `POST /api/connection/models` makes a
read-only model list request from the server. Discovery never runs inference
or updates saved settings. The server rechecks explicit thinking options
before testing. Keys and custom headers stay scoped to the selected provider.
The server rejects redirects and limits provider metadata to 4 MB and 1,000
returned models. A provider rejection during use (401, 403 or 404) returns
you to setup.

**OpenCode billing**

- **OpenCode Go · Subscription** sends chat requests to
  `https://opencode.ai/inference/go/openai/v1`. Paste a key from the subscribed
  workspace. Discovery and **Test & save** check `/inference/go/v1/usage`
  and the authenticated Go catalog. The meters show the percentage used.
  Shortlist checks the model and effort before testing, counts requests and
  tokens, and records no estimated API USD for Go.
- **OpenCode Console · Pay as you go** uses
  `https://opencode.ai/inference/openai/v1` with separate API pricing.
  Existing settings stay on their saved route. To switch, select Go and
  re-enter the key. Shortlist never retries Go requests against Console.

Turn off **Use balance** in [Go settings](https://opencode.ai/docs/console/go/)
to avoid provider-side overages. Shortlist's USD caps cannot prevent them.
Go targets coding agents. Shortlist identifies itself and uses one session
ID per conversation. Non-coding requests may be rejected. Workspace privacy
and region settings also affect access to models such as DeepSeek V4.1 Flash.
Both presets need chat completions with structured JSON support.

[OpenCode model discovery](https://opencode.ai/docs/console/api/models)
uses `/inference/v1/models` (Go uses `/inference/go/v1/models`). The key
needs Models Read permission. [Console translates text models](https://opencode.ai/docs/console/models/)
across protocols, including models whose native API is Responses.
[OpenAI](https://developers.openai.com/api/reference/resources/models/methods/list),
[OpenRouter](https://openrouter.ai/docs/api_reference/models) and compatible
servers use `/models` under the configured base URL. Shortlist converts
OpenRouter per-token prices to per-million rates. Local and custom servers can
supply `pricing.input_per_1m`, `pricing.output_per_1m` and an explicit
`capabilities.reasoning.effort` list.

When useful for a known provider, the server fetches the full public
[models.dev catalog](https://models.dev/api.json) separately and caches
reference data for an hour. No key, custom headers or private model IDs
are included. Matching requires the exact provider and model ID. Built-in
OpenAI reference prices are a final fallback for a few known OpenAI IDs.
Custom and local endpoints skip public enrichment.

Provider prices are base estimates. Cache discounts, context tiers, time
multipliers and account-specific charges can change the bill. Reasoning shares
the completion allowance with visible text and can increase output cost.
Shortlist reserves an output allowance before each attempt and accounts for
reported usage afterward. Claude Messages sends the allowance as `max_tokens`
for every request. Chat Completions sends it except for default claim extraction. ChatGPT
plan routes use the allowance for budget checks only. If a check fails, review the cap, try lower
effort or choose a model supporting structured JSON. The gateway uses
[OpenRouter reasoning](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens),
[OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)
effort settings and [DeepSeek toggles](https://api-docs.deepseek.com/guides/thinking_mode/)
on supported OpenCode models.

For an unauthenticated local model, explicitly select **Keyless local service**
and use a private address reachable from the API container. Its loopback
address refers to the container itself. No key or custom headers are sent.
Changing endpoints requires new credentials.

Upgrading requires no database schema or `.env` changes. Existing connections
retain their assignments and saved thinking settings. Compose reserves
host loopback port 1455 even while the callback listener is idle.
Existing usable environment settings open the workspace without an automatic
test. See [the example](.env.example) for model IDs, caps, custom pricing and
optional headers. Set `LLM_KEYLESS_LOCAL=true` for keyless local use.
Saved settings take precedence over environment provider settings and caps.
The server encrypts them in PostgreSQL with a private key in the
`shortlist_keys` volume (native default `~/.shortlist/provider.key`), or a
Fernet key supplied via `APP_MASTER_KEY`. Keep the original key with protected
backups. Losing it requires reconnecting. The browser never receives saved keys.
Everyone who can enter a shared workspace can change providers and limits
and use connected plans. Restrict access accordingly.

The existing `shortlist_keys` volume also holds the stable host ID and
owner-only encrypted OAuth records. Preserve the volume across upgrades.
The upgrade script backs up the generated key, not renewable sessions.
Keep a protected backup of the volume for recovery. Never run two copies
of a rotating session. After restoring stale credentials, reconnect.

### Upgrade an existing GitHub checkout

Run from the **original running checkout** on clean `main`, with the same
Compose project name and environment as the original launch. If you used
`-p`, export that value as `COMPOSE_PROJECT_NAME` first. Check `git remote -v`
and confirm origin points to your trusted Shortlist repository. Install Python 3
alongside Git and Docker Compose v2. Pause edits and imports during the upgrade.

Once this release is on GitHub, older checkouts without the helper can run
the following once. Fetching the helper leaves the working tree untouched
until the backup succeeds.

```sh
helper=$(mktemp) &&
  git fetch origin main &&
  git show FETCH_HEAD:upgrade.sh > "$helper" &&
  sh "$helper"
```

For subsequent upgrades run `./upgrade.sh`. The upgrade starts the Codex
launcher automatically and preserves existing connections and credentials.
Older installations can leave `COMPOSE_PROFILES=codex` in `.env` unchanged.
**Settings → Models & system** shows the saved Fast and Deep models and their thinking levels.
Choose or switch providers in **Settings → Models & system → Model connection**.

The helper checks the running
PostgreSQL container, checkout and named data volume. It saves a private
directory under `~/.local/share/shortlist-backups` (override with
`SHORTLIST_BACKUPS`) containing the revision, project, original `.env`,
database dump, dump inventory and generated provider key when present.
Protect these files like the live database. It checks the dump inventory,
fast-forwards, verifies the resolved PostgreSQL mount and runs `./start.sh`
to rebuild, apply additive migrations and wait for health. Check
`docker compose ps` and open your existing profile. Never delete volumes.

**Recovery.** If a preflight check stops the upgrade, resolve the reported
issue while preserving local edits. If the build fails after fast-forward,
inspect `docker compose logs --tail 80 api` privately, correct the failure and
retry `./start.sh`. To roll back this release after migration, the previous
API needs its own Alembic revision. Keep the new checkout and volumes intact.
Restore the pre-upgrade dump into a **new empty database** first. Set
`backup` to the printed backup directory, then run the following once.

```sh
export COMPOSE_PROJECT_NAME="$(cat "$backup/project")"
docker compose exec -T postgres sh -ec 'createdb -U "$POSTGRES_USER" shortlist_recovery' &&
  docker compose exec -T postgres sh -ec 'pg_restore --exit-on-error --no-owner -U "$POSTGRES_USER" -d shortlist_recovery' < "$backup/db.dump"
docker compose exec -T postgres sh -ec 'psql -U "$POSTGRES_USER" -d shortlist_recovery -c "SELECT version_num FROM alembic_version"'
```

Verify profile counts and the revision before switching. With a clean tree,
use `git switch --detach "$(cat "$backup/revision")"` and point the API's
`DATABASE_URL` at `shortlist_recovery` in your shell, keeping the original
credentials and host. Run `./start.sh` with the same project and verify health.
The recovery copy lacks changes after the dump. Retain both databases and
the original key volume. For a lost key, restore the matching private key
from backup with mode 0600 and API user ownership, or reconnect. Return to
`main` and review the database selection before any further upgrade.

### Upgrade from Settings (optional Linux Docker host)

Install this release once using the normal host upgrade above. From the same
private checkout, as the same user who normally runs `./upgrade.sh`, start:

```sh
python3 scripts/updater.py
```

Keep it running while using **Settings → Models & system → Shortlist updates → Upgrade to latest**.
Confirm only after saving edits and pausing imports and searches. The host runs
`./upgrade.sh` against `origin/main`, including the clean checkout, fast-forward,
backup and volume checks above. No update is installed just by viewing status.
Settings polls through restarts; sign in again if needed and reload after completion.
The revision is the host checkout, not a remote version check. A failed upgrade
blocks further attempts until you inspect the host output, follow the recovery
instructions above and restart the updater. Don't run a manual upgrade in parallel.

The helper needs Python 3.8+, Docker and noninteractive Git access. It listens
only on a Unix socket inside `.upgrade/`, not a network port. Only the API
mounts the inner socket directory, read-only; it gets neither the checkout nor
the Docker socket. Keep the checkout private and trust the configured origin.
**Everyone with workspace access can trigger an upgrade while the helper runs**,
including everyone who can reach a `trusted_network` deployment. Leave it off
on shared or untrusted networks. Stop the idle helper to disable the control.

For persistent operation on Linux with systemd, save this as
`~/.config/systemd/user/shortlist-updater.service`, replacing the path:

```ini
[Unit]
Description=Shortlist host updater

[Service]
ExecStart=/usr/bin/python3 /absolute/path/to/shortlist/scripts/updater.py
Restart=on-failure

[Install]
WantedBy=default.target
```

Run `systemctl --user daemon-reload` and `systemctl --user enable --now shortlist-updater`.
Check `journalctl --user -u shortlist-updater` privately for logs. User services
may stop on logout unless lingering is enabled. Restart the idle service after
updates that change the helper itself.

### Test an upgrade backup

Run this from the project directory with `backup` set to the private backup
directory printed during upgrade. Use a trusted dump and allow disk space for a
second database. The script creates a temporary database, restores the dump,
checks its revision, prints counts and drops only the test database on exit.
Compare the counts with the expected snapshot. This checks database recovery
only. Keep the matching provider key and environment file separately and verify
provider access during a full recovery.

```sh
docker compose exec -T postgres sh -c "$(cat scripts/test-restore.sh)" < "$backup/db.dump"
```

### Optional password login

The default private-network mode still works over Tailscale HTTP. Keep access
restricted to the owner. To add a password, first put Shortlist behind HTTPS
(for example Tailscale Serve) and run this in your upgraded project directory.

```sh
docker compose exec api python -m app.auth.password
```

Enter a 15–512 character password twice. Copy the generated `APP_PASSWORD_HASH`
line into your private `.env`, set `AUTH_MODE=password`, and run `./start.sh`.
Keep `DEFAULT_USER_EMAIL` unchanged to retain your workspace. Visit the HTTPS
URL. The login form will stay disabled over HTTP. To reset the password,
generate a replacement hash and recreate the API with the updated settings.

This mode uses a single owner, Argon2id verification and a limit of five
failed attempts per minute across the API. The browser gets a Secure, HttpOnly,
SameSite=Strict cookie. Sessions expire after 12 hours or an API restart.
**Lock** revokes the current session. Run the standard single API process.
Existing `AUTH_MODE=passcode` installations can continue using their passcode.

### Use the workspace

The workspace opens on **Digest**. Select a total to browse found jobs in **Shortlist**.

1. **Experience → Job Preferences** — Set roles, locations, work arrangements and pay.
   Choose **Guide me through setup** for six questions, or edit everything on one page.
2. In **Experience**, start with a résumé or describe your work. Review personal
   details, then add optional project notes, a master résumé or an agent report.
   Choose **Save locally** or review what Deep will receive and select
   **Create my draft**. In **Experience & Skills**, review the highlighted
   suggestions, edit details, add experience or strengthen a project.
3. **Shortlist** opens on untouched discoveries. Select a title to read the posting,
   save it, dismiss it or choose **Build resume**. This runs Fast
   scoring and builds a resume with the Deep model. **Score with Fast** stops at the assessment.
   Use **Add job** to paste a job manually. The optional URL is never fetched.
4. **Shortlist → In progress** includes all scored jobs, including those saved before
   the upgrade. Choose **Build resume** for a finished preview or **Resume history**
   for saved versions. **Review selection** lets you check sources, change the
   contact header and adjust the selection locally. Download Markdown or print
   to PDF. Return to the application to **Archive application**
   or **Dismiss** it. Both move it into **Archive**, where you can reopen it.
5. **Settings → Boards & feeds** lists employer platforms, feeds and followed
   companies. Follow from the catalog or add a supported board URL. Under
   **Search & schedules**, choose **Run now** to retrieve postings. In **Usage → Discovery runs**, expand a
   run to see new and total postings, skipped records, expired listings and
   errors by source. Automatic scoring uses the Fast connection only after opt-in.
6. **Usage** — Review requests, token totals, estimated USD costs, caps and recent
   runs. Costs depend on configured rates. Legacy environment models with zero default
   rates can show zero estimated spend. Reconnect to review their prices. Use request and token limits as well.

### Morning digest

**Upcoming actions** shows overdue reminders, today’s actions and the next six
days in your local calendar. Open the job to update a reminder. These details
stay out of emails and model requests.

Select a recommendation title in a new report to open the current listing
group or application. If the listing was removed, the original snapshot stays
intact. Earlier reports retain their external links.

**Digest** opens by default once models are connected. It shows the latest
scheduled report, a rolling 24-hour preview and experience details
awaiting confirmation. Select a total to open the
current inbox. Its contents can change after the report was created. The worker creates a daily snapshot at **07:00 America/Toronto**
by default. Under **Settings → Digest & email**, choose the local time,
time zone, minimum fit (default 50) and top links per section (default 5, maximum 10).
Schedule discovery before the report. Reports wait for a pending discovery run
and use stored scores without calling a model. The first report covers 24 hours.
Later reports cover the period since the previous snapshot, combining missed days.

With discovery criteria enabled, **Top matches** counts new Match jobs
meeting the minimum fit. **Watch** has a separate count and list, regardless
of minimum fit. Select **Review Watch jobs** to open the current Watch inbox.
Without criteria, the original fit threshold applies. Each active group
counts once using its earliest discovery date. Saved, dismissed, rejected,
already scored and exactly matched external packages are excluded.

The scheduled snapshot stays fixed as you review jobs. Older reports keep
their original contents. The preview reflects current decisions. Usage covers
all workspace model calls in the report window. Source failures and ranking
fallbacks appear alongside the results.

Email is off by default. To try it without enabling recurring delivery, choose
**Existing or custom SMTP** (app password, STARTTLS on 587 or 2525, implicit TLS
on 465) or [Resend SMTP](https://resend.com/docs/send-with-smtp) (sending API key,
verified sender domain, smtp.resend.com on 587 with STARTTLS and username
`resend`). Enter sender and recipient, select **Save digest**, then **Send test
email**. The test contains no job data. Enable **Email the daily digest** and save
again for daily delivery. Select **Include Watch jobs** to add a separate
section and receive reports when only Watch jobs are available. This option
defaults to off. Empty reports and matched profile terms are separate opt-ins.
The default email includes job titles, companies, fit scores and source links.
The SMTP service and recipient will see these details. Skill gaps stay in the app.

The account is encrypted with the existing provider key. Keep that key with
your backups. Select **No account** and save to remove the stored credentials.
**Usage → Digest delivery** shows recent attempts, including tests. A sent status
means the mail server accepted the message. Transient connection failures retry
after one and five minutes. If submission may already have succeeded, check the
inbox manually. Changing settings cancels pending deliveries. Reports remain
available in Digest if mail fails.

### Running discovery

Upgrade with `./upgrade.sh` as usual. Compose starts Redis and a single ARQ
worker automatically. No new keys or published ports are required. The worker
is capped at half a CPU and 256 MiB, Redis at a quarter CPU and 96 MiB.
All six service memory limits total 1,424 MiB. Actual usage varies and can
be checked with `docker stats --no-stream`.

Let active discovery runs finish before upgrading. The API and worker use
schema `0024_search_feedback`. For a source install, run
`uv run alembic upgrade head` in `backend/` before starting either process.
The upgrade adds optional ranking settings and application dates without
reranking existing jobs. Downgrading to `0023_opportunities` deletes those
settings and dates.
Keep the [pre-upgrade backup](#test-an-upgrade-backup) private. For rollback,
stop the worker and follow the [recovery instructions](#upgrade-an-existing-github-checkout)
to restore into a separate database. Downgrading drops new discovery data.

In **Settings → Search & schedules → Default schedule**, turn on discovery and choose daily or
weekdays, a local time and a time zone. Choose **Save schedule**. The default
starts off, with a suggested time of 02:30 in America/Toronto.

### Independent discovery schedules

Migration `0016_source_schedules` adds schedule overrides.
Existing schedules and their next run times carry over. Under **Board and
source schedules**, select an employer board, provider or remote feed to
see the saved schedule and next run. Choose a mode and **Save override**.

- **Inherit** uses the provider schedule for a board and the default for
  a provider or feed. Returning to this mode removes the override.
- **Custom schedule** sets an independent daily or Monday–Friday search.
  A board override wins over its provider. Overrides can run even when
  the default schedule is off.
- **Pause automatic searches** stops scheduled searches for the target.
  Boards with their own custom schedules can still run when a provider's
  schedule is paused.

**Run now** checks every ready target, including those with paused automatic
schedules. Its preview explains exclusions. Disabled providers, missing search
keys and profile restrictions still apply. **Exclude built-in catalog and remote
feeds** keeps followed boards and independent saved Google Jobs searches. It
doesn't restrict those searches to followed companies. **Rank existing jobs**
fetches nothing.

After a run, compare the sources actually checked with the preview. A source
can fail or be excluded if you changed settings during the run. New groups are
credited to the first source that found them. Eligibility counts are distinct
available groups seen on successful targets in this run, excluding dismissed
and handled jobs. Unassessed jobs aren't counted as rejections.

Times use the selected local zone. A missing hour in spring shifts the run
forward by the clock change. A repeated hour in autumn runs once at its
first occurrence. Recent runs use your browser’s time zone.

PostgreSQL stores schedules, pending searches and run history. **Usage → Discovery runs** shows
the latest three runs. Expand the list to see up to 20. The worker checks every ten seconds. If a search becomes
due during another run, the board or feed stays pending until the worker can
start the next run. Missed days trigger one catch-up per target. Redis carries
run IDs. An interrupted attempt retries once after two minutes and resumes
from completed board and feed URLs. Check
`docker compose logs --tail=50 worker redis` if runs stay queued.

## Discovery setup

**Settings → Boards & feeds** shows your job preferences and the sources
Shortlist can check. Preferences screen and rank retrieved postings. They
don't automatically launch web searches for your role or city. Without remote
work or a configured Google Jobs search, discovery checks only selected
employer boards. To expand coverage without a key, find and follow a local
employer's public board. You can also paste individual postings manually.

Employer suggestions use up to 500 active feed and Google Jobs listings.
Search suggestions prioritize target roles over adjacent roles. Reviewing a
suggestion is local. Check the terms and schedule before saving: an enabled
schedule can pick up a newly saved search automatically. Google Jobs requires
your RapidAPI JSearch key. Up to five searches can be saved. Each search
requests **one page per run** for postings from the past week. Missing keys
pause searches, and descriptions under 400 characters count as incomplete
rather than scored jobs. Adzuna is separate and manual. API clients updating
`PUT /api/sources/search-key` should send the current `preferences.version`
as `version` alongside `api_key` and reload settings after key changes. Stale
writes return 409 so a paused search cannot accidentally become active.

**Usage → Discovery runs → Discovery coverage** compares retained job groups
first found in the last 30 days using their latest scores. A group found by
multiple sources counts once overall. Catalog overlap compares board URLs,
not employer names. The report uses local data only; it cannot measure the
whole market. Compare empty runs with job postings you found elsewhere and
lookups that returned no boards (counted only during the current session)
before deciding whether you need another source.

The starter catalog lives in `backend/app/jobs/employers.json`. To contribute,
add the public employer name and canonical HTTPS board URL, in alphabetical
order. Use a [Greenhouse](https://docs.greenhouse.io/job-board.html),
[Lever](https://github.com/lever/postings-api),
[Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api) or
[Workable](https://workable.readme.io/) board root (including EU Greenhouse and
Lever boards). Exclude tokens, job IDs and tracking parameters.

**Dayforce** is available by explicit follow only. Under **Settings → Boards & feeds → Followed
companies**, enter the employer name and an HTTPS board or posting link on
`jobs.dayforcehcm.com`, for example
`https://jobs.dayforcehcm.com/en-US/mydayforce/alljobs`. Shortlist keeps the
culture, namespace and board code. The worker opens a temporary public session
and requests all search pages on each run. A virtual location alone doesn't
establish remote eligibility. Confirm the work location when only a country
is listed. An explicit closing time makes that copy unavailable immediately,
even between runs. Other active copies remain visible.

Large Dayforce boards can span multiple worker invocations. Shortlist saves
normalized postings, including descriptions and URLs, and the next offset
privately in PostgreSQL. Backups can contain this temporary data. Cookies,
CSRF tokens and raw responses stay out of checkpoints and reports. The worker
resumes with a fresh session and publishes the board after the final page.
A failed or incomplete scan cannot age unseen jobs. If the posting count
changes mid-scan, retry with **Run now** for a fresh snapshot.

Use manual paste for [LinkedIn](docs/linkedin-feasibility.md) and
[Trakstar Hire](docs/trakstar-feasibility.md). Neither review added a scheduled
provider. See the [release checks](docs/discovery-resources.md) for worker
measurements and the PostgreSQL drill.

Saving a board only parses the URL locally. Manual and scheduled runs send the board slug to
its provider’s public API. **Existing enabled schedules start fetching on
upgrade.** The worker never sends your profile or resume to boards. It rejects
redirects, caps each response at 10 MiB and respects robots rules and provider
cooldowns. Check a failed board link or retry later after rate limits.

[We Work Remotely](https://weworkremotely.com/remote-job-rss-feed),
[Remotive](https://remotive.com/remote-jobs/rss-feed) and
[Himalayas](https://himalayas.app/jobs/rss) supply public RSS feeds.
All three are enabled by default, but skipped if your preferences exclude
remote work. Turn off any in **Settings** or select **Exclude built-in catalog
and remote feeds** to skip them.
Expand a result for links back to each provider. Remote roles may have location
restrictions. Confirm eligibility and availability on the original site.

Shortlist keeps each source record independently. New listings are grouped
by canonical URL or by matching company, title tokens and location with at
least 0.92 description word-frequency cosine similarity within 30 days.
Short descriptions require matching word counts. Distinct posting IDs on one
board stay separate. A scored group leaves the discovery inbox. Existing ranked
snapshots stay intact. Matches are conservative and can miss reworded listings.

A listing leaves the inbox after three consecutive complete searches of its
source miss it. Errors, skipped records and disabled sources do not advance the
counter. A posting reappears if seen again. A group remains visible while any
source still lists it. A rolling feed can drop an open position, so disappearance
does not prove that the employer closed it.

### Preview filters and personalize ranking

In **Shortlist → Inbox**, open **Filters & sorting** and expand
**Why jobs are filtered** to preview current
rules or relax selected restrictions together. The preview checks up to 500
distinct available jobs for up to three seconds, including saved jobs and
excluding dismissals and handled groups. It shows the first reason per job
and examples that would change groups. It uses local facts only and saves no
changes. Fast may uncover additional restrictions.

**Ranking priorities** controls default ordering and future digest selections.
Existing accounts keep **Original fit order**. Try **Balanced**, **Best
qualified**, **Remote first**, **Compensation first**, **Career growth** or
custom weights. Changes apply to stored results without a scan or model call.
Set mandatory constraints under **Experience → Job Preferences**.

- **Qualification** measures required skills supported by confirmed experience.
  Local estimates and opportunity tiers keep their own labels.
- **Desirability** combines weighted preferences for role and work context,
  remote work, location and commute, annual CAD pay and adjacent roles.
  Unknown factors receive half credit. **Unknown** means none of the weighted
  preferences have data. **Not weighted** means only discovery fit has weight.
- **Priority** combines these preferences with discovery fit. Higher weights
  count more. Priority helps order reviews and does not predict interview
  chances. Minimum fit still uses discovery fit. Earlier listings have fewer
  factors until their next normal ranking run.

The **discovery fit** part of priority depends on the scoring mode:

- **Local** estimates already include role, location and work arrangement.
  Giving those preferences their own weights emphasizes them a second time.
- **Fast** uses required-skill qualification coverage.
- **Opportunity Review** uses the review tier: Strong 100, Good 75, Stretch 50,
  Unclear 25 or Weak 0. These numbers order tiers, not skill percentages.

When comparing jobs from different modes, check the basis shown on each card.
Use **Filters & sorting** to compare orders. With original ordering active,
priority and desirability use the Balanced preset for preview.

### Dismissal feedback and application results

During model setup, **Open applications without a provider** lets you review
jobs, update application history and retrieve saved résumés. Evidence checks
still apply. Search by title or company, filter by application status or
**Awaiting reply**, and sort by recent activity or next due date.

Choose **Record application** on a job or saved résumé. Enter the date and
select the exact version you sent, an external résumé or an unknown version.
You can correct either detail later. Open the submitted version directly from
**Archive** even if you have since created a newer one. Unsaved history edits
remain in memory as you switch jobs. Save or discard them before locking the
app or reloading the page.

Schedule one next action with a due date and optional private note per job.
Reschedule it, mark it done or clear it from the job. Saving a completed or
cleared reminder removes its note. Record any actual interview or other
milestone separately. Archiving hides reminders until you reopen the job.

Choose an optional reason when dismissing a job. In **In progress** or
**Archive**, open a job's **Application history** to enter or correct milestone
dates. Clear a date to remove it. Only an explicit application date counts as
a submission. Archiving and reopening leave milestones intact. Shortlist checks
future dates against your browser’s time zone. If another tab saved changes,
compare your draft with the latest details. Choose **Discard** to use the
saved version or **Keep my draft for review** to edit it before saving.
Saving the draft replaces the latest details.

API clients updating `PUT /api/jobs/{job_id}/outcomes` must send `original`
(the `outcomes` object last read, or `{}` for an empty history) alongside the
replacement `outcomes`. Send the latest `tracking_revision` when changing
`next_action`, `submitted_variant_id` or `external_resume`. A stale history or
revision returns HTTP 409. The optional
`timezone` is an IANA name such as `America/Toronto` and defaults to UTC.

Open **Application results and dismissal patterns** in either list. Shortlist
suggests reviewing a preference after three related dismissals. Comparisons
by work arrangement or intake qualification require at least five known
results per group. Pending and withdrawn applications are excluded from
comparisons. These suggestions stay local and never change your settings.

In **Inbox**, choose **Save selected** to move up to a page of listings to
**Saved** without scoring them. **Undo** restores the batch.

In **Inbox** or **Saved**, check individual jobs or choose **Select all on this page**,
then **Dismiss selected**. The reason, note and ranking preference apply to every
selected job. **Undo** restores the whole batch to its previous list.

When dismissing a listing or application, you can keep a private note of up
to 500 characters. Shortlist stores it with your decision and excludes it from
model prompts. By default dismissal only affects that job. You can also lower
future discovery fit for the same title or employer. Matching ignores case
and extra spaces. On the next ranking run, a matching dismissal lowers the
local estimate and weighted priority by up to 10 points each, once per job.
This leaves eligibility, Match/Watch/Reject and saved scores intact.
Restoring or reopening clears that dismissal and its note. Rerank to see the
updated estimates.

### Review discovered jobs

To reset test data, choose **Jobs → Discovery → Clear all discovered jobs**
when no search or ranking run is queued or running. Confirming permanently removes
all your listings (including saved, dismissed and expired copies), listing feedback,
skill-gap observations and cached Fast extractions. It keeps applications, drafts,
external package records, past digests, usage records and source settings. Searches
can rediscover postings and incur new Fast charges. Pause schedules first if you
want the inbox to stay empty.

Use **Shortlist → Discovery** to review the inbox. Filter by source, work mode,
minimum fit or ranking status. Search matches title, company, location and work
mode. Sort by fit, newest discovery or company. Filters apply across pages and
stay in place when you change views. Use the × on an active filter to remove
it individually. **Clear filters** resets all filters, search and sort order.

- **Save** moves a group to Saved. It stays there after scoring or expiry.
  **Open ranked job** returns to an existing assessment. **No longer listed**
  means all known source copies have expired.
- **Dismiss** moves a group to Dismissed and excludes it from future ranking
  passes. You can undo the latest decision or restore a group from either view.
  Clearing a decision never deletes a ranked assessment. Active, unscored jobs
  return to the inbox. Source refreshes and reappearances preserve decisions.
- **Review match and posting** shows source links, the fit breakdown and
  confirmed experience behind the shared terms. An alias is marked explicitly.
  Evidence is checked when the page loads. Refresh and rerank after profile edits.

A review of 324 listings with a synthetic Toronto profile found a US-only job
in second place and Staff engineering roles above an intermediate ceiling.
Discovery now checks explicit country-only restrictions for Canadian searches
and flags Staff engineering titles above an intermediate limit. Ambiguous remote
locations still need human review. The abbreviated 12-posting regression set in
`backend/tests/test_workspace.py` checks NDCG@5 against a 0.80 threshold and
requires zero hard-filter leaks. This small set uses hand-assigned relevance
grades for one profile. No extra model scoring runs during review.

### Optional Adzuna Canada search

Open **Jobs → Discovery → Search Adzuna Canada**. Enter your own
[Adzuna credentials](https://developer.adzuna.com/), keywords and optional
location over a private, encrypted connection. Review the
[account terms and limits](https://developer.adzuna.com/docs/terms_of_service).
Each explicit search makes one authenticated request for up to 20 Canadian
results. Shortlist does not store the credentials, enqueue Adzuna searches or
save the result list. [Adzuna returns snippets](https://developer.adzuna.com/docs/search).
Open the original listing and paste its full description to score and save a job.

### Automatic discovery scoring

Choose **Settings → Search & schedules → Discovery scoring → Fast**, review the
limits and save. Use **Rank existing jobs** to score stored listings without
fetching boards, or wait for the next search. New and upgraded accounts use
**Local estimates only** until you opt in. Semantic screening is separately opt-in.
Local estimates use title, shared terms, location and work mode, not extracted
requirements. They can differ substantially from application scores.

The maximum seniority setting excludes higher-level titles such as VP, dean
and head of engineering. Desired seniority is a preference. Identifiable
occupation conflicts are filtered across discovery modes. Unfamiliar titles
remain eligible without having to match the exact wording of a target role.

With **Include Watch jobs in automatic review** enabled, Fast can extract
missing remote eligibility, location or salary details. It rechecks filters
after extraction. Jobs with unresolved details stay in Watch and can still
show a qualification score. An unanswered question is separate from a failed
request. Disabling Watch skips new automatic reviews but keeps cached results.

Discovery groups duplicates and filters locally before sending eligible job
titles, companies and descriptions to your Fast connection. Shortlist compares
extracted requirements with your profile locally. Required coverage determines
qualification. Preferred coverage and preference fit break ties. For example,
“cloud infrastructure concepts, preferably Azure” puts Azure in the preferred
list. With no requirements the app reports insufficient information. Discovery
rounds the displayed fit to whole points.

The local scorer counts a list such as “Ruby, JavaScript/TypeScript, or Go”
as one requirement. It recognizes common JavaScript frameworks and relational
databases when the posting asks for the category. For example, SQL Server
covers “relational databases” while a specific MySQL requirement still needs
MySQL evidence. An undated full-stack role earns half credit toward a minimum
number of years. Full credit requires enough verified, dated experience.

#### Opportunity review (experimental)

In **Discovery scoring**, select **Fast** and enable **Opportunity review · Experimental**. Review the consent and budget, save, then use
**Rank existing jobs**. The switch starts off. Turning it off clears the
opportunity results. Rerank to restore estimates or standard Fast scores.

This option sends your Fast provider the title, company, compressed posting
and selected verified claim text with temporary numbers. Within a batch, jobs
from the same employer can reference a single copy of an identical passage.
The worker checks that each description reconstructs exactly before sharing.
Full reviews include
the original posting and a larger selection of verified evidence. Check the
text of your verified claims for sensitive information before enabling it.
Contact and private-note filters are best effort. The related-experience switch
is separate and still controls matching for manual applications.

With opportunity review enabled, choose **Preview screening** under **Search
& schedules** and check **Usage → Discovery runs**. The preview compares structured
sections across previously discovered, available jobs from the same employer
without using Fast requests. A match needs five other distinct titles and
at least 40% of the other sampled titles. The report shows how many repeated
sections the content checks protect. This comparison never deletes text.

The worker rotates older jobs into the queue even when their terminology
differs from your résumé. Configured exclusions still apply. Keep **Include
Watch jobs** checked to review jobs with weak stack overlap or unresolved
eligibility. Semantic cutoffs have no effect in this mode. Pending work stays
visible. Daily continuation requires its own opt-in. The existing request,
token and spend caps apply, so a job may expire before review.

**Rank unranked jobs** only requests missing assessments. **Rank existing jobs**
and opt-in daily continuation can also upgrade earlier reviews, after ready
unscored jobs. Every five successful initial reviews earn one automatic full
review attempt. An invalid response uses that attempt but keeps the initial
score. Blocked requests do not spend it.

In **Usage → Discovery runs**, check the initial and upgrade queues separately.
A job that's cooling down won't retry immediately. After three unsuccessful
automatic attempts, use **Request full review with Fast** in the Inbox for a
single manual retry. **Export diagnostics** downloads run statistics and recent
attempt details without sending a new request to Fast.
Weak opportunities remain available in **All results** and are omitted from the
default Inbox and digest. The recommendation includes a passage and, when available, a verified claim.
The minimum fit filter and digest use Strong 100, Good 75, Stretch 50, Unclear
25 and Weak 0 as ordering values. These are tiers, not probabilities. Full
reviews replace initial results. Application scoring and tailoring continue
to use the original posting. See the [plan and evaluation](docs/opportunity-ranking.md).

#### Compare description formats (optional)

With Fast opportunity review enabled, turn on **Settings → Search & schedules →
Discovery scoring → Compare description formats**, then **Save scoring**. This
is off by default. It affects future eligible batches, not cached results.
Use a normal discovery run with new postings. In **Usage → Discovery runs**,
open **Compression comparison** on the finished run or **Export diagnostics**.

The comparison sends each eligible batch in only one format: ordinary compressed
descriptions or the same descriptions with exact repeated passages shared.
It balances formats by batch size. Solo retries and full reviews don't qualify.
Ordinary batches can use more tokens and cost more. Your configured limits and
normal retry policy still apply. Turn the option off and save to return to
normal automatic sharing.

#### Match transferable skills with Fast

Enable **Discovery scoring → Related experience → Match transferable skills
with Fast** to check unmatched requirements in manual assessments and Fast
discovery. Save and use **Rank existing jobs** to refresh discovery. This
option is off by default. It leaves local estimates, hard filters, configured
gap reports, résumé generation and previously saved applications unchanged.

Shortlist sends batches of unmatched requirement phrases and verified claim
text to your Fast provider. It excludes headings, detected contact information,
negated claims and prohibited facts. Review your claims for other sensitive
details before enabling it. These extra requests count toward your applicable
limits. Decisions are cached per account, requirement, evidence, model and
prompt version. Each batch includes the eligible claim text. Large profiles
may exceed the provider's context limit. When a request fails or exceeds a
budget, the local score remains available.

Expand an assessment to inspect the model's explanation and supporting claim.
Equivalent work and specific examples of a broader skill can earn full credit,
such as developing Angular apps with TypeScript for a modern TypeScript ecosystem.
Strongly transferable work earns 75%. Indirect evidence such as maintaining
inherited software for a code review requirement earns 50%. Model matches
cannot establish years of experience. A duration requirement without sufficient
documented years earns at most 50%. Use **Dismiss this match** to exclude an
incorrect result on the next rerank with the same evidence and model.

The default shortlist shows jobs that passed screening. Use **Watch** to review
material unknowns and **All results** to inspect exclusions. Source screening
summaries count unique jobs by the representative listing's provider. Preview
compares local exclusions to stored fit without changing existing assessments.
Automatic scoring never starts an application.

PostgreSQL caches facts per account, exact extraction input, prompt and model ID.
Profile edits only need a rerank. **Save assessment** reuses matching facts when
you start an application. Changed descriptions or models can require new calls.

Discovery defaults to 50 requests and $0.50 estimated spend per day. You can set
**Daily Fast discovery requests** above 1,000. Configure model pricing for accurate
estimates. By default, automatic calls stop at 80% of each finite workspace
request, token and spending limit. For example, a workspace limit of 300 requests allows at most 240 discovery
requests per day, even if you set discovery to 2,500. **Fast allowance today**
shows remaining request slots, shared tokens and estimated spending room. It counts
pending reservations, failed calls and repairs, not blocked attempts. The smaller
of the two request balances applies. Tokens, costs or provider throttling can stop
scoring earlier; a request slot is not a guaranteed assessment.

In **Discovery scoring**, **Unlimited** next to requests or USD removes only
that discovery cap. Finite workspace limits still apply. To process the backlog
in one run on any provider, enable **Skip all daily limits for Fast discovery**,
save, then choose **Rank unranked jobs**. This overrides discovery and workspace
daily limits for manual and scheduled discovery, even after changing providers.
Screening, provider quotas, explicit zero-limit pauses and any monthly spending
cap still apply. Usage is recorded and can pause other calls until the daily
reset. Paid providers may charge for every request.

If limits or provider errors interrupt scoring, remaining jobs show **Fast pending**
until a later ranking run. Check **Usage → Discovery runs** for progress, limits and fallback
reasons. **Stop ranking** lets an in-flight request finish. **Rank unranked jobs**
starts a fresh pass over eligible unscored listings, respecting retry delays.
A provider rate limit stops the run immediately. Optional daily continuation queues
unfinished work after the next UTC midnight if a daily limit or screening budget
was reached. This can spend money each day, even without a scheduled search.

#### Preview and enable semantic screening

Set target roles in Job Preferences, save screening settings in **Discovery scoring**,
then choose **Preview screening**. The worker shows a sample queue in **Usage → Discovery runs**
without updating scores or calling Fast. On first use it downloads checksum-verified
Model2Vec weights and tokenizer (`minishlab/potion-base-2M`) from Hugging Face.
The worker keeps a bounded, in-memory vector cache. Screening does not send job or
profile text to the model host. Enabling Fast still sends selected jobs to Fast.

Enable **Prioritise Fast requests with local Model2Vec** to use the preview strategy.
After hard filters and Fast cache hits, the worker compares each title to target
roles and adjacent roles (weight 0.8). Optional description rescue checks the first
600 characters for title similarities below 0.5. The ordering uses local points plus
45 times similarity, with Match before Watch within each retry tier. Broad orders
without a cutoff; Balanced defers negative similarities; Strict requires 0.35.
These are experimental cutoffs, not fit probabilities. If screening is unavailable,
Shortlist uses rules order instead. Daily request slots cap distinct inputs per pass;
previews use a fresh day's allowance, while live screening uses the remaining
request allowance at the start of the run. **Usage → Discovery runs** breaks down deferrals by
reason. The inbox filter **Fast queued** shows the active run’s remaining selections.
**Deferred** shows jobs held back by similarity, Watch preferences or request slots. **Retry Fast**
shows failed jobs that aren't deferred. Expand a posting to see the closest title
match and whether the description improved similarity. You can still score any of
these jobs manually. Screening never changes the application score.
See [the offline benchmark](docs/discovery-resources.md) to compare ranking methods
and generate a blind review sample, even without saved examples.

### Private deployment and live checks

Compose publishes only Caddy on `127.0.0.1:${WEB_PORT:-8080}`. The API and
database stay internal. In `AUTH_MODE=trusted_network`, everyone with access
shares the same account. Restrict tailnet access to the intended users.
For an extra gate set `AUTH_MODE=passcode` and a nonempty `APP_PASSCODE` in
`.env`, then restart with the script. The browser keeps the header in memory
until Lock or reload. Use HTTPS outside loopback unless you connect directly
to the server through your private tailnet. Shortlist recognizes Tailscale
address formats but cannot verify the network path. The IPv4 range is shared
with other networks. Verify the device in Tailscale before pasting a callback.
Keep any proxy hop after Tailscale on loopback or a trusted private network.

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

### Discovery criteria and personal presets

Open **My Profile → Job Preferences → Discovery criteria**. In guided setup,
look under the last question. Choose **Software development**, a personal
preset or **Start from scratch**, then **Load preset**. Loading replaces the
current rule draft. Edit the copy and use **Save & continue** to keep it in
your profile. Clear **Use these criteria when I save my profile** to switch
off the profile copy.

**Save as new preset** saves a named copy just for your account. To duplicate
a preset, load it and save under a new name. To rename or edit it in place,
load it, change the name or rules and choose **Update**. Updating or deleting
a preset leaves the saved profile unchanged.

**Try a posting** previews Match, Watch or Reject using the rules in the
editor, your last saved preferences and verified claims with their aliases.
The preview runs locally on the Shortlist server without calling a model or
creating a job. After saving your profile, use **Rank existing jobs** in
**Settings → Search & schedules** or wait for the next discovery run. The inbox shows a decision and
its reason alongside estimated fit. Watch stays available for review even
if automatic Fast scoring fails.

Under **Jobs → Discovery**, use **Discovery decision** to filter by
Match, Watch or Reject within Inbox, Saved or Dismissed. Open **Review match
and posting** to see core and adjacent skills, gaps at assessment, location
warnings and the fit breakdown. Saving or dismissing a job leaves its
discovery decision intact.

If the model setup screen appears, choose **Browse stored jobs and reports**
after signing in. The read-only view includes the discovery inbox, saved and
dismissed listings, skill gap history, digest and delivery history. The
Shortlist API and database must still be reachable. Use **Back to model setup**
to reconnect before scoring, editing reviews or changing settings.

With criteria enabled, pasting a job or choosing **Score with Fast** checks
for conflicts locally. **Cancel** keeps the posting unscored. **Score anyway**
runs Fast and records your acknowledgement with the score. If Fast finds
another conflict, you can cancel before saving or confirm without paying
for another extraction. Pending confirmations expire after 15 minutes or
an API restart. Starting over after extraction can incur a new model call.
An override applies only to that job score. Turning criteria off restores
the original filters on the next ranking run.

- Use one case-insensitive regular expression per title line. For named rules,
  enter a display name and pattern separately. For example, use `\bReact\b`
  for a whole word, or `\.NET\b` for a literal dot. The Rust regex engine
  excludes lookaround and backreferences. Use at most one counted repetition
  per pattern, with bounds up to 80.
- Configure at least two distinct core skills. An eligible job with just one
  core hit stays on Watch. The software preset uses four core hits and 55/100
  for Match. The [decision plan](docs/discovery-decisions.md) explains the math.
- Leave allowed commute cities empty to skip the strict city list. Add your
  measured destinations to check named in-person locations. Verify location
  and mandatory requirements against the original posting.

### Skill gap history and application packages

Migration `0015_gaps_handled` adds gap and application history. Observations
begin on the next ranking run with criteria enabled.
Shortlist records a gap when a configured skill appears in a posting and is
missing from verified experience and its aliases. Jobs that clear eligibility
checks count even with zero core overlap. Repeated scans and copies across
boards count once per group and skill. Expiry leaves the observation intact.

Open **Jobs → Discovery → Skill gap history**. Both dates include
the entire UTC day and filter by the first observation of each gap. Expand
a skill for up to three examples. **Find evidence** searches your existing
work. **Add to learning goals** keeps a personal reminder even after discovery
history is cleared. Goals never count as verified experience.
**Still missing** checks current verified
evidence against each original pattern. The normalized skill name identifies
a skill across edits. Renaming it to a different name starts a new history.
The in-app digest lists the five most frequent new gaps in its window.
Email omits gap data.

**External application packages** accepts up to 100 values of one type per
import. Choose **Review import** to inspect normalized entries and duplicates,
then **Confirm import** to save. Remove a record from this panel to undo it.
Use public posting links without private access tokens.

- A posting URL uses the same canonical form as manual scoring. A posting
  ID requires the matching board or feed URL. Either exact match hides
  all copies from ranking, the inbox and future recommendations. Saved
  and dismissed items remain accessible in their own views.
- A company or title phrase gives a case-insensitive substring warning.
  The job remains visible with its original assessment.

Scoring moves a job out of the discovery inbox. The first saved resume
export adds **Package built** to ranked jobs.
Shortlist does not infer that an application was submitted.

### Roles, location and salary scoring

The local role list includes healthcare, trades, education, logistics, finance,
software and other fields. Enter any custom title. Related titles are optional
and do not imply qualifications or licences.

**Use my location** requests one browser location fix after a click. It
requires a secure browser context (normally HTTPS or localhost). Shortlist
downloads the city list and compares distances in the browser. The app sends
only the selected town when you save. Check the suggestion before saving.
The nearest listed city must be within 50 km and the reported accuracy must
be 50 km or better. Over HTTP, select a city under **Preferred locations**
and click its **Use** button under Hometown, or type a town manually.

Search or enter custom roles and locations, then press Enter or choose an
option. Adjacent suggestions count only when added. Annual CAD salary accepts
`85,000`, `85000`, `85K` and `85.5K`.

Discovery checks **hybrid and onsite** postings against preferred locations
and hometown before spending Fast requests, then checks again when extraction
reveals an office requirement. **Remote Canada** does not make every Canadian
office eligible. A configured radius adds nearby cities only in the home province.
Explicitly selected cities remain eligible outside the radius; add a location
if you would relocate there. A posting with several offices needs one workable
option. A missing city alone isn't proof of a conflict. Fully remote work still
uses remote eligibility, not commuting distance.

After changing preferences or upgrading, choose **Rank existing jobs** to
recheck stored listings. The default discovered inbox hides location conflicts;
choose **All results** or **Filtered out** to inspect them. Nothing is deleted.

Manual job intake accepts an optional one-way override in the selected unit.
A 35-minute trip against a 30-minute target gets 30/35 commute credit.
Unknown travel is neutral and remote jobs skip commute scoring. Saved job
scores reflect preferences at intake.

The shared offline catalog uses great-circle city-centre distances. Rough
driving time is five minutes plus 1.25 minutes per kilometre, rounded to
whole minutes. This estimate ignores road layout and traffic. Ambiguous
city names may need a province. No routing or geocoding service receives
your hometown. The catalog adapts [GeoNames](https://www.geonames.org/export/)
[Canadian place data](https://download.geonames.org/export/dump/CA.zip)
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
It filters populated places by size with broader Ontario coverage, deduplicates
labels and rounds coordinates. This data retains its separate license.

### Generation settings and diagnostics

Existing deployments inherit these defaults. Optional overrides go in `.env`.

| Task | Reserved output tokens | Setting |
| --- | ---: | --- |
| Connection test | 512 | `LLM_CONNECTION_TEST_TOKENS` |
| Test with explicit reasoning effort | 2,048 | `LLM_REASONING_TEST_TOKENS` |
| Go DeepSeek V4.1 Flash claims with High or Max | 32,768 | `LLM_GO_HIGH_CLAIMS_TOKENS` |
| Other resume claims | 16,384 | `LLM_EXTRACT_CLAIMS_TOKENS` |
| Job description | 4,096 | `LLM_EXTRACT_JD_TOKENS` |
| Resume tailoring | 16,384 | `LLM_TAILOR_RESUME_TOKENS` |

For Claude, Shortlist sends the reserved amount as a hard output limit.
Other providers use their own output limit for claim extraction and repairs by default.
Shortlist reserves the amounts above for budget checks. Actual usage can exceed
the reservation and push spending or token usage over a daily cap. A nondefault
`LLM_EXTRACT_CLAIMS_TOKENS` or explicit `LLM_GO_HIGH_CLAIMS_TOKENS` also sets
a hard request limit for Chat Completions. Repairs get their own budget check.
A small remaining daily budget may block a request even if the eventual answer
would have been short. Choose limits your model supports. For Go DeepSeek V4.1
Flash, provider-default probes and job extraction request thinking off.
Explicit thinking choices remain available. Ranking is local.

If a provider omits a token count or reports an invalid count, Shortlist keeps
the reservation for that count. Interrupted generations and other failures
that may have incurred charges also keep their estimates. **Usage** marks
these runs as estimated. Explicit zero counts are honored. Connection setup
failures and explicit rejections count toward the request cap only. Plan
routes still count tokens with zero metered cost.

**Usage → Recent model runs → View prompt** displays the matching versioned template
only when its hash matches. Diagnostics keep counters and allowlisted finish
reasons. No rendered prompts, provider text or reasoning are stored in Usage.
Visible output is estimated by subtracting reported reasoning from total output.
First text measures time to the first nonempty text delta when streaming on Go
claim extraction or direct ChatGPT. Missing measurements stay unavailable.
If a Go gateway cannot stream final usage, set `LLM_GO_STREAM_CLAIMS=false`
and recreate the API container. Interrupted requests may have unreported usage.

The v2 prompts draw on the MIT-licensed [ResumeSkills](https://github.com/paramchoudhary/resumeskills)
approaches to bullet structure, keyword relevance and job requirements. Shortlist
uses original instructions, retains the verified-evidence check for tailoring,
and never asks for estimated results. No third-party skill runs at runtime.

The estimate before **Create my draft** includes extraction, drafting and
verification for each batch. Repairs can add requests. Check results for
missing facts, invented metrics, duplicated bullets and incorrect employers.
Offline tests use synthetic inputs and simulated provider responses.

### Resume extraction and timeouts

Files are read locally on your server in a separate process. The binary file
is discarded. Correct reading order and check for missing content in the
editable text before selecting **Preview redactions**. That step saves the
reviewed source text and filename. Only confirmed redacted text goes to extraction.
The limit is 5 MiB and 200,000 characters. Text PDFs can have up to 30 pages.
Scans need OCR elsewhere. DOCX import reads paragraphs, tables, text boxes,
headers and footers. Complex layouts can change order. Paste is always available.

**Create my draft** uses your Deep connection. Shortlist shows the included
passages, withheld material, provider and usage estimate before starting.
Contact details, education, private notes and excluded sections stay local.
Check redactions yourself. For structured imports, use `## Experience`,
`### Role — Employer`, a line like `Remote · 2021–2023` and `#### Project`.
You can also start with a paragraph and supply missing details later.

For a mixed batch, Deep extracts facts with `extract_claims/v5`. Notes-only
batches use `extract_support/v1`. Each batch gets a writing pass with
`build_master/v3` and an independent check with `verify_master/v1`.
Proposed wording and links still require your review. Shortlist saves
checkpoints for up to 24 hours. Completed batches remain available in the
editor. Draft history lists the 30 most recent sessions, plus any older
running or resumable drafts. Cancellation, expiration or completion clears temporary session
contents. Retained proposals and citation excerpts stay with the workspace.
An interrupted request may have been billed. Check **Usage** before resuming.

Shortlist waits for Deep to finish extraction, writing and verification
without a model response timeout. You can cancel the draft or leave and
return later. Connection setup limits, provider limits and the 24-hour
session expiry still apply. An interrupted step needs a manual retry.

**Save locally** creates reviewable entries without using Deep. Use a line
starting with `# ` for a simple job or project heading and one detail per
line. You can continue with Deep later by reviewing the saved primary source
and adding any supporting files again.

See the [experience model](docs/experience-model.md),
[source tracking](docs/experience-provenance.md) and
[career record import](docs/experience-claims-import.md) guides for the
underlying records and supported formats.

#### Legacy extraction API

The existing single-document extraction endpoint uses `extract_claims/v4`
for eligible unstructured prose. Its in-memory progress ends on an API
restart. Existing confirmed facts retain their IDs and permissions.

The standard extraction deadline is 240 seconds per attempt, including a separate
deadline for any JSON repair. OpenCode Go DeepSeek V4.1 Flash with an explicit
High or Max setting gets 420 seconds and reserves 32,768 output tokens per attempt.
Reasoning and the claims JSON share the provider’s output allowance. Low is a faster starting point.
The preview shows the longer allowance before confirmation. The daily budget
must cover the input estimate plus the full output reservation.

Nonstandard values of `LLM_EXTRACT_CLAIMS_TOKENS` and
`CLAIM_EXTRACTION_TIMEOUT_SECONDS` still apply. Values of 16384 and 240 are
treated as defaults even when present in an older .env file. To pin the limits
for High and Max, set `LLM_GO_HIGH_CLAIMS_TOKENS` and
`GO_HIGH_CLAIMS_TIMEOUT_SECONDS`. Other tasks keep `LLM_TIMEOUT_SECONDS`.
Shortlist does not automatically resend an extraction after a model timeout.
Check **Usage** for the recorded failure and consider lowering Deep thinking.
The synchronous endpoint below remains available to API clients.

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

The legacy endpoint sends eligible redacted prose to Deep with `extract_claims/v4`. Extracted claims start with `verified_by_user: false` and remain linked to their source.

3. **Review, edit, verify claims, set search preferences, and inspect spend telemetry:**

```bash
# List unverified draft claims
curl -sS "http://127.0.0.1:8000/api/claims?verified=false" | jq .

# Edit and verify a claim
curl -sS -X PATCH "http://127.0.0.1:8000/api/claims/<CLAIM_ID>" \
  -H "Content-Type: application/json" \
  -d '{"verified_by_user": true}' | jq .

# Keep the current version and other saved preferences when changing search targets
curl -fsS http://127.0.0.1:8000/api/profile |
  jq '{version, preferences, expanded_roles, skill_aliases} | .preferences += {
      "target_roles": ["Backend Software Engineer", "Full-Stack Developer"],
      "target_locations": ["Toronto, ON", "Remote Canada"],
      "canada_remote_ok": true,
      "work_modes": ["remote", "hybrid"],
      "min_salary_cad": 115000
  }' |
  curl -sS -X PUT http://127.0.0.1:8000/api/profile \
    -H "Content-Type: application/json" --data-binary @- | jq .

# Check daily and monthly totals without retrieving recent runs
curl -sS 'http://127.0.0.1:8000/api/ops/llm-usage?limit=0' | jq .
```

For recent runs without prompt text, use `GET /api/ops/llm-usage?templates=false`.
When `prompt_available` is true, `GET /api/ops/llm-usage/{run_id}/prompt`
returns the matching template. The Digest gets compact counts from
`GET /api/me/summary`. Fetch application pages with
`GET /api/jobs/page?view=archive&offset=0&limit=20` or use `view=in_progress`.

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
  company and description go into the delimited `extract_jd/v3` prompt. Remove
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
- Include the top-level `version` from `GET /api/profile` with `PUT /api/profile`.
  A stale version returns HTTP 409. Compare your draft with the latest
  preferences before saving again. Legacy requests without a version must
  omit both `preferences.resume_sources` and `preferences.resume_contact`.
- In `PUT /api/profile`, set `preferences.min_seniority` and
  `preferences.max_seniority` using intern, junior, intermediate, senior, lead,
  principal or executive. Add top-level `"expanded_roles":{"adjacent":["Backend Developer"]}`
  and `"skill_aliases":{"Postgres":["PostgreSQL","PG"]}` alongside preferences.
- Fast scoring weights are 46.67 required, 20 preferred,
  20 alignment and 13.33 practical. Skill coverage counts distinct matches in
  verified claim text, with required skills taking precedence. Alignment gives
  two-thirds to role (75% credit for adjacent) and one-third to level. Practical
  fit averages location, eligibility, mode and whether annual CAD pay can reach
  the requested minimum. Unknown factors and empty skill lists get half credit.
  Inspect `score.breakdown_json` for evidence IDs, gaps, unknowns and points.

## Link supporting project documents

Use **Add experience** to include supporting documents before the first
draft or alongside a new job, project or detail. You can paste text, add
files, or do both. The composer accepts up to 32 supporting documents and
400,000 characters across the submission. The [repository agent prompt](docs/repository-experience-prompt.md)
is available in the composer. Mark the result as an agent report and
confirm your own contribution before using any proposed facts.

For the separate local citation workflow, confirm a role or project. Then
choose **Attach documents** on that entry, or **Import supporting documents** to choose
where each file belongs. For a career notebook, select the Markdown master together
with the supporting notes. Shortlist reports `[[note#section|alias]]` links by filename
within this selection only. Ambiguous and missing names are never fetched.
Review one file at a time. You can skip a master used only as an index.

Choose up to 20 PDF, DOCX, UTF-8 Markdown or text files (5 MiB each, 200,000
characters combined), or paste notes. Remove confidential material before upload.
The supporting document preview runs on the Shortlist server without AI. Its
checks mask recognizable contact details, internal addresses and credential-like
lines. Check the source label, names, customer details and public wording
yourself. Use your own project notes, master resume or corrections. Applications,
postings, generated drafts and logs are excluded when identified. Labels alone
cannot establish where a statement came from.

**Private mapping suggestions** shows recognized project table fields, references
and corrections. These are hints for your review. Choose a verified role and
move the relevant public wording into a project under it, or choose an existing
project. You can confirm several projects under one role together. Check dates
and individual contributions. A team achievement can overstate your own role.
If you limit resume sources, include both the imported role's document and
manual entries for new projects.

Compare complete lines against existing details. The comparison uses literal
text, words and numbers. Resolve disagreements before approval. Choose how
Shortlist may use the selected facts on the same screen. New facts default
to private. An additional citation preserves the existing fact's permissions.
Shortlist saves approved wording, citation details, a source fingerprint and
your decisions. Skipping a preview discards its proposals.

Choose whether to keep previous versions or replace one across all its linked
facts. A disputed figure needs explicit correction. **Supporting excerpts**
lets you unlink a single citation or withdraw a version everywhere. Losing
the last citation makes document-only facts private and unconfirmed. To keep
a fact independently, attest to its exact wording and context during review.
Editing the wording clears that attestation.

## Start over with a clean experience upload

Open **Settings → Models & system → Delete all experience**. Type `DELETE`
and confirm to return to the first upload screen. This permanently removes
saved sources and contact headers, experience and skills, draft sessions,
review decisions and master résumé history. It clears source selections and
turns off automatic master updates. Uploading the same file again starts a
fresh review.

Saved jobs and job-specific résumés remain, including any experience or
contact details already copied into them. Job preferences, model connections
and usage history remain too. Requests already sent to Deep may still count
toward usage.

## Build a tailored resume

Confirm the master resume and any skill uploads, then verify the details in
**Experience & Skills**. Under **Job Preferences → Resume sources and contact
details**, you can limit builds to specific uploads. The default includes
verified entries you wrote or corrected and verified records that match
confirmed uploads. When limiting sources, select **Verified manual entries
without a document** to keep those entries available too.

Put private notes at the end of plain-text uploads. After a private section
such as `## Confidential`, use a Markdown heading at the same or higher level
such as `## Experience` to resume public content. A plain label like `Skills`
inside the private section stays private.

To include contact details, open **Add Experience → Local contact header**.
Remove private details, check **Use these reviewed contact details on resumes**
and save locally. The latest approved header from a confirmed source is used by
default. You can override it in Job Preferences. Existing uploads need this
one-time approval. Editing only the header preserves text confirmation.

### Building a resume

On a scored job, expand **Compare current fit with intake** to see what has
changed since scoring. The comparison uses saved job data and current local
evidence and preferences. It leaves the intake score and outcome reports
unchanged. Check **Résumé evidence** for demonstrated duties, mentions and
gaps. Choose a role or project to add a genuine missing example.

The estimate assumes three Deep passes at their output limits. In Inbox,
any Fast scoring is additional. Prices may be unavailable and retries can
add cost. A build continues when you leave the
page. Return to résumé history to see progress or cancel further steps.
Requests already sent may still count toward usage. A server restart interrupts
unfinished builds. Check Usage and start a new build explicitly if needed.

The browser sends `Prefer: respond-async` to the tailor endpoint. HTTP 202
returns a build ID. Read `GET /api/jobs/{id}/builds/latest` to reconnect or
`POST /api/jobs/{id}/builds/{build_id}/cancel` to cancel. The API runs one
worker and reuses an active background build for the same job and owner.
Clients omitting this header receive the completed export as before.

**Build resume** uses your approved experience to write a job-specific draft.
Fast may score a job first
in Inbox. Scoring alone, opening history, downloading and saving a manual
revision never generate a resume.

**Upgrade note for API clients.** A bare `POST /api/jobs/{id}/tailor` now
sends all resume-approved experience and skills from the selected sources to
Deep. Previously this request sent a smaller ranked pool. Review the source
selection before upgrading. For one release, `?mode=draft` is an equivalent
deprecated alias. Explicit Standard, unknown and repeated modes return 422.
Upgrade the UI, API and worker together.

#### Master résumé editor

Open **Experience & Skills** to review the master. Approve unchanged text
by section or select individual proposals. **Approve all** saves eligible
entries across all sections with their current permissions. Conflicts,
removals, competing suggestions and entries that need your confirmation
stay pending. If a check fails, the editor shows the reason beside the entry.

**Review next** takes you to entries you can approve individually, then to
entries that need your confirmation or correction. It skips suggestions
waiting on a heading or cited fact. After you approve an entry or a selection,
the next available review opens automatically. When every remaining suggestion
is blocked, automatic review stops. Choose **Review blockers** to see what
needs attention.

If a project began before you formally took a role and continued into it,
open the project, check **I started this work before taking the role** and
approve it individually. Both date ranges are kept. Changing either range
requires a new confirmation if the project still starts earlier.

When an overview depends on unapproved or restricted facts, **Review before
approval** lists the entries that need attention. Follow a link to open the
exact fact or heading. Approving it opens the next available linked fact,
then returns you to the overview when it's ready. **Back to overview**
returns without approving anything. You can keep
a fact private, but an overview citing it cannot be approved for résumés.

If a heading or detail matches a confirmed entry during approval, the editor
merges the duplicate and keeps the existing wording, source and permissions.
New details move under the matching heading. They still need approval unless
you selected them too. Matching checks the text, type, parent, employer or
context, dates and measured units.

Check the cited facts and where they will be used. A supporting fact starts
private. A change to a shared detail applies to its project, role and master
together. **Ask Deep** sends
selected approved facts and a screened instruction for editing and
verification. Rejecting an edit leaves your approved wording in place.
Corrections and disputes can invalidate dependent suggestions.

When a draft needs clarification, choose **Respond** in the yellow warning
to chat with Deep about that entry. Each send shares the question, the current
wording, your reply and up to six previous exchanges, even if the entry
defaults to private. This uses your Deep budget. Close and reopen the chat
while editing to keep talking. **Use this wording** copies a proposal into
the editor. Review it and save your correction with the checkmark. Saving
or cancelling the edit clears the conversation. Chatting leaves the entry’s
permissions unchanged.

The approved Markdown download contains only currently permitted content.
The ZIP includes `master-resume.md`, `roles/<id>.md` and `projects/<id>.md`
where those headings exist. Working drafts and approvals are stored separately
in the database. Shortlist reconstructs the approved view locally for job
builds. Building an application never starts a master refresh.

**Background suggestions** is optional. Enabling it sends eligible originals
in groups of up to 20, followed by changed facts on subsequent updates.
Suggestions require review before publication. Existing automatic outline
users retain their preference, paused until renewed. Turn off the legacy
setting and enable suggestions to receive edits. Explicitly renewing the
outline via the legacy API resumes paid outline updates. The legacy outline remains available through `/api/master`.

Upgrade the API, worker and frontend together and apply migrations through
`0032_claim_context`. This increases the employer or context limit from 255 to
4,000 characters. The first editor visit creates Markdown from
current records without a model call or a change to permissions.

#### Writing and cutting the page

The v13 writer gets approved original facts, approved wording as guidance,
and the full saved plain-text posting after privacy checks. Shortlist masks
recognized contact details and URLs
and excludes lines containing prohibited wording. It keeps company context,
benefits, application instructions and repeated duties. The writer, verifier
and page fitter all use the same posting. Fast scoring and discovery
summaries do not replace it. Longer postings can increase input token costs.

It looks for distinct examples across your career. It can keep an independent
sentence from a longer source, combine compatible actions within a project
and shorten skill groups while keeping parenthetical lists together.
Deep maps duties to examples privately and cites the sources for each
assertion in the proposed page. Shortlist checks scope, restrictions,
qualifications and measurements. Before any cuts, the v6 reviewer checks
proposed changes against their source excerpts in a fresh conversation.
Unchanged source lines rely on your approval. Rejected edits revert to
original wording. An unavailable review permits only originals.

Shortlist measures the verified page with the local contact header and
latest eligible education entry. If it exceeds the estimated Letter or A4
budget or the revision source limit, Deep receives the posting, numbered
lines, estimated savings for individual lines and entire headings, summary
dependencies and local estimates of which duties rely on just one example.
Deep ranks every line for removal except one experience line to retain.
Shortlist applies the fewest cuts in that order that satisfy both limits. Combined bullets stay
together and the introduction must go before its supporting lines. Invalid
or insufficient cuts stop the build. Check **Generation report** for master
reuse, removals and usage. Totals include failed attempts in this build.
Separate background refreshes appear in Usage.

A build uses one writer pass, at most one verification pass and at most
one fitting pass. Retries and schema repair can add paid provider requests.
Check Usage and history before retrying an interrupted build.

Review meaning and qualifications before sending. The writer and verifier can miss the
same mistake, and the checks can reject sound edits. The [paired benchmark](docs/resume-benchmark.md)
compares untouched first downloads against a frozen Full Draft control on three development jobs,
then against Hermes on at least ten separate postings.

### Reviewing the result

Choose **Review this example** to jump to an omitted example in the selection.
**Preview changes** checks duty coverage and page fit locally before you save
a new revision. **Compare saved résumés** shows changes to wording, evidence
and required duties, using the submitted version as a starting point when known.

Use **Prepare a screening answer** to enter one question and select verified
examples. Review and edit the answer before copying it. The question and draft
stay in the browser. Citations stay out of the clipboard. Supply missing facts
yourself and save your work elsewhere before leaving.

**Generation report** explains the initial selection. In **Review selection**,
compare edits with the approved sources. Each entry shows whether the
writer used the original, proposed wording that failed a local check or
verification, or removed it to fit the page.
Uncheck an automatic edit to restore the original wording. Reverting a
combined bullet restores its separate sources. Save a new version to update
the download. **Editorial review**
flags omitted positions, possible date conflicts and some wording or count
inconsistencies. These checks are heuristic and stay out of the export.
Check the final print preview for actual pagination.

**Job coverage** compares eligible examples with the wording actually displayed,
including combined and shortened bullets. Expand a duty to see example evidence
and why it may have been left out. This report stays private. When you save a
revision, Shortlist recalculates it without calling a model.

Shortlist rechecks evidence before provider attempts and when saving. A
conflicting change can stop the build with HTTP 409. Opening a saved export
checks the selected sources, permissions, wording and contact details again.
A warning indicates changed evidence or incomplete history on an older version.
Rebuild before sharing a flagged copy. Saved snapshots and existing downloads
retain their original contents.

For more detail, open
**Strengthen your evidence for this job**. Rebuild to use newly confirmed facts.

In **Experience & Skills**, choose **Strengthen my profile** or **Strengthen this
role/project** for up to three optional questions. No extra model call is made:
Shortlist proposes one fact per line by splitting sentences locally. Check the
split, edit the wording and confirm only accurate facts. They are stored as
owner statements, not as text extracted from a previous upload. If limiting
resume sources, allow manual facts and the file supplying the verified heading.

Answers default to private. **Use & limits** controls future local matching,
AI matching and resume use in increasing order. The most restrictive ancestor
wins. Reopen skipped, unknown or denied questions here on any device. Reopening
does not erase existing facts. Denials and excluded phrases are literal filters
within this entry and its descendants, not semantic checks across other records.
For verified corrections beginning with “Co-designed”, “Co-authored” or
“Co-developed”, you can approve the exact corrected wording when the same
entry excludes the unqualified opening phrase. This leaves inherited limits,
denials and document prohibitions intact. New imports keep open questions
separate from prohibitions. Prior imports retain their existing restrictions.
Previously submitted requests cannot be recalled.
Apply migration `0025_experience_memory` before deploying; downgrading drops
permissions and interview history, so back up first and do not serve downgraded
data without reviewing disclosure settings.
Never paste confidential project notes or prior applications as evidence. Private coverage
notes compare the posting’s extracted requirements with current eligible evidence
and the saved selection. They are recalculated on revision. A missing phrase
can reflect a wording difference. Review compound requirements yourself.

The initial selection targets one page on US Letter and A4 at 100% scale with
16 mm margins. The generation report estimates both paper sizes using font
metrics with an 18 pt wrapping allowance. Shortlist does not render a PDF
during generation. Check pagination in the print dialog, especially after
manual edits or font substitutions.
To run the optional print checks, install Playwright and PyMuPDF in the backend
environment, run `playwright install chromium` and run `pytest tests/test_resume_print.py`
from the backend directory.

The tailoring endpoint now returns an export directly. For a scored job, use
the previous example's API address and job ID. Keep the files private.

~~~bash
resume=$(curl -fsS -X POST "$api/jobs/$id/tailor")
variant=$(printf '%s' "$resume" | jq -r .id)
printf '%s' "$resume" | jq -er .rendered_markdown > resume.md
printf '%s' "$resume" | jq -er .rendered_html > resume.html
curl -fsS "$api/jobs/$id/variants" | jq .
curl -fsS "$api/variants/$variant" | jq .validation_report_json.choices
~~~

For v5 through v7, include `approved_suggestions` as zero-based indices into that version’s
`validation_report_json.suggestions`. Omission restores original wording.
To retain automatic edits from an initial v6 or v7 export, include the desired indices
from `validation_report_json.automatic_suggestions` in that same array.
To revise a v4 through v7 export locally, POST a JSON object containing an ordered
`selected_claim_ids` array and optional `contact_source_doc_id` to
`/api/variants/{variant_id}/render`. Omitting the header produces a contact-free
copy. Use the IDs from the saved choices. Include an experience bullet for each
selected stack. A successful revision saves a new version. Historical drafts
are read-only. Changed or unavailable evidence blocks saving. Correct and
verify the relevant entry or re-import an ambiguous source, then rebuild.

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

To include the PostgreSQL concurrency tests, set `SHORTLIST_TEST_POSTGRES_URL`
to a migrated, disposable test database using the `postgresql+asyncpg://`
scheme. The tests create synthetic users and exercise simultaneous profile
saves and overlapping editor and worker transactions.

### Frontend

Before making or reviewing UI changes, follow the [Shortlist UI design guide](docs/design-guide.md) and its pre-merge checklist.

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

To exercise first run instead, start the API with an empty key,
`LLM_KEYLESS_LOCAL=false` and `MAX_DAILY_REQUESTS=0` on a fresh test database.
Choose Local and enter `http://127.0.0.1:18461/v1`. Select `synthetic-fast`
and `synthetic-deep` from the fixture list. Verify zero rates, choose low and
high effort respectively, set positive limits and approve the checks. Restart the API
to verify saved settings persist. Run `python3 tests/test_upgrade.py` from
the repository root for isolated Git upgrade tests with simulated Docker.

Enter Alex Maple and paste `Alex Maple alex@example.test` followed by
`Lake Labs` and `Built Python APIs serving 1,500 users.` on separate lines. Review and approve the local contact header, extract and verify.
Paste a Toronto hybrid backend developer job requiring Python and preferring
Rust. Build a resume. Check that the original 1,500-user statement and local
header appear in both formats. Rust should appear only in the private gaps.

## License

MIT — see [`LICENSE`](./LICENSE).
