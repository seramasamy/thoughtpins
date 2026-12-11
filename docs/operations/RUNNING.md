# Running Thought Pins

Everything past the sixty-second local start in the [README](../../README.md): full local
setup, the API surface, the Obsidian vault contract, private adapters, and the checks to run
before a shared deployment.

For deploy, rollback, backup, and restore procedures see
[PRODUCTION_RUNBOOK.md](PRODUCTION_RUNBOOK.md). For the build order see
[PRODUCTION_PLAN.md](PRODUCTION_PLAN.md).

---

## Local development

For maintainers and AI coding agents, read `ARCHITECTURE_MODULES.md` before
adding features. It lists the owning module for each gear so new work does not
accumulate in the adapter files.

```powershell
cd path\to\thoughtpins
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .[dev]
copy .env.example .env
.\scripts\run_local.ps1 -ApiOnly
```

Local transcription is an optional dependency because the model runtime is too
large for the base API image:

```powershell
pip install -e ".[dev,voice]"
```

Alternatively, configure an OpenAI-compatible transcription endpoint with the
generic `TRANSCRIPTION_*` settings. `TRANSCRIPTION_PROVIDER=local` requires the
`voice` extra; production validation fails fast when neither a usable local
runtime nor a complete external configuration is present.

Release and CI installs are reproducible through `uv.lock`; the container uses
the hash-locked `requirements-prod.lock`. Run
`python scripts/check_dependency_locks.py` after any dependency change.

Default local mode uses SQLite and does not require API auth unless
`REQUIRE_API_AUTH=true`.

Open the core web client after the API starts:

```text
http://127.0.0.1:8420/app
```

When `REQUIRE_API_AUTH=false`, the web client can continue in local mode and
uses the same default-user path as the API. When auth is required, it uses JWT
login and rotating refresh sessions.

The functional web client is chat-first: email or phone registration/login,
conversation replay, memory cards, explicit capture, entries, jobs,
article/document library ingestion, account export/delete, preferences, device
registration, legal acceptance, legal/support links, and responsive desktop,
tablet, and mobile layouts. The backend serves `frontend/dist` only when
`npm run build` writes `.thoughtpins-build.json`; otherwise it falls back to the
checked-in `frontend/static` recovery app. `npm run build` performs the
TypeScript check and emits the production Vite bundle used by the backend.

Prepare the deterministic fictional reviewer profile after migrations:

```powershell
python scripts/seed_local_demo_corpus.py --json
```

The seed is idempotent and contains seven dated journal entries, three reading
sources, connected people/places/concepts, one encrypted private reflection,
and explicit 1-5 importance ratings. It is local test data and is excluded from
the public source export.

For any shared environment, set:

```env
ENVIRONMENT=production
REQUIRE_API_AUTH=true
API_KEY=<long-random-bootstrap-key>
ALLOW_USER_API_KEYS=false
RETURN_API_KEY_ON_REGISTER=false
JWT_SECRET=<long-random-jwt-secret>
AUTO_CREATE_TABLES=false
DATABASE_URL=postgresql+psycopg2://user:password@host:5432/thoughtpins
REDIS_URL=redis://host:6379/0
RATE_LIMIT_ENABLED=true
PROCESS_ENTRIES_ASYNC=true
INGESTION_QUEUE_BACKEND=celery
CELERY_BROKER_URL=redis://host:6379/1
CELERY_RESULT_BACKEND=redis://host:6379/2
LLM_PROVIDER=openai_compatible
LLM_API_KEY=<provider-key>
LLM_BASE_URL=<openai-compatible-base-url>
LLM_MODEL=<chat-model>
LLM_FALLBACK_MODEL=<fallback-model>
LLM_EXTRACTION_MODEL=<fast-structured-extraction-model>
LLM_THINKING=disabled
TRANSCRIPTION_PROVIDER=hosted
TRANSCRIPTION_API_KEY=<transcription-key>
TRANSCRIPTION_BASE_URL=<openai-compatible-transcription-base-url>
TRANSCRIPTION_MODEL=<transcription-model>
VOICE_ARCHIVE_ENABLED=false
DATA_ENCRYPTION_KEY=<fernet-key>
PRIVACY_POLICY_URL=https://thoughtpins.com/privacy
TERMS_URL=https://thoughtpins.com/terms
SUPPORT_URL=https://thoughtpins.com/support
ACCOUNT_DELETION_URL=https://thoughtpins.com/account/delete
AI_DISCLOSURE_URL=https://thoughtpins.com/ai-disclosure
RUN_STARTUP_RECOVERY=false
```

Apply schema migrations before starting a shared deployment:

```powershell
alembic upgrade head
```

Local PostgreSQL/Redis smoke environment:

```powershell
docker compose up --build
```

Run a standalone Celery worker when the queue backend is enabled:

```powershell
$env:PYTHONPATH="src"
python -m thoughtpins.worker
```

Validate a production environment before deploy:

```powershell
$env:PYTHONPATH="src"
python scripts/validate_production.py
```

Export/check the API contract:

```powershell
$env:PYTHONPATH="src"
python scripts/export_openapi.py --check
```

Run a deployed API smoke test:

```powershell
$env:PYTHONPATH="src"
python scripts/smoke_api.py
```

Run a locked local runtime smoke test without public signup:

```powershell
$env:PYTHONPATH="src"
python scripts/smoke_founder_local.py
```

Validate a configured private chat-adapter token without printing secrets:

```powershell
python scripts/smoke_telegram_api.py
```

Run the full offline release gate before handing the backend to mobile work:

```powershell
$env:PYTHONPATH="src"
python scripts/release_check.py
python scripts/smoke_startup_shutdown.py
python scripts/run_local_load_smoke.py
python scripts/run_local_cross_browser_audit.py
python scripts/check_store_submission_packet.py
python scripts/check_web_app_contract.py
python scripts/check_launch_packet.py
python scripts/check_host_capabilities.py
python scripts/collect_local_closed_beta_evidence.py --telegram-api --live-article --web-smoke
python scripts/collect_closed_beta_evidence.py --web-smoke
```

The local load smoke downloads nothing and starts only its own disposable API.
It runs the same k6 health and authenticated app-flow scripts used in staging,
then verifies graceful shutdown, port release, and temporary-data removal. Pass
`--k6 <path>` when k6 is not on `PATH`. Local SQLite results are regression
evidence, not a substitute for capacity testing against the deployed
PostgreSQL/Redis topology.

The API sets its shared AnyIO worker budget during application lifespan. With
a finite PostgreSQL pool it uses the smaller of the existing thread limit and
`floor((DB_POOL_SIZE + DB_MAX_OVERFLOW) / 2)`: for a 10 + 20 pool, 15 workers.
At least two total connections are required. This leaves headroom because a
request can retain its main SQL transaction while provider usage metering opens
another. Matching 30 workers to 30 connections would not solve that case.
The limiter is restored on shutdown or failed startup. SQLite keeps its existing
thread budget because `DB_POOL_*` does not configure its local pool. Explicitly
unbounded pools (`DB_POOL_SIZE=0` or `DB_MAX_OVERFLOW=-1`) retain the existing
thread budget and provide no finite database admission guarantee.

The budget is a conservative default, not a proven production throughput limit.
AnyIO admission waits asynchronously, but it does not bound incoming request
count. Background document indexing and vault imports use separate executors;
Celery and additional API processes have separate connection pools. Load tests
must include those writers, provider latency and database connection limits
across all processes. `/health` remains independent of worker admission;
`/ready` may report a timeout when its dependency checks cannot obtain a worker.

`python -m pytest -q tests/test_api_worker_budget.py tests/test_api_concurrency.py`
reproduces the offline regression proof: held request transactions, nested usage
transactions, an occupied background connection, queued-request cancellation,
tenant propagation, connection release and responsive health. It uses a real
four-connection SQLAlchemy pool with synthetic SQLite queries, so it proves
admission/lifecycle behavior rather than PostgreSQL capacity.


On an elevated Windows shell or any host where Docker and Playwright can spawn
browsers, run the full closed-beta proof bundle:

```powershell
python scripts\run_closed_beta_host_proof.py --full-tests
```

This creates the Compose rehearsal report, Playwright JSON report, review
screenshots, and strict closed-beta evidence packet in one pass. The web proof requires `reports/web-smoke/web-proof-manifest.json`, desktop/tablet/mobile shell screenshots, and auth, library ingestion, memory-card provenance, account export/delete, maintenance, and offline state screenshots.
Run `python scripts/check_host_capabilities.py --with-browser-smoke` first when Docker, Playwright, Swift, Android, or Java proof is unclear; it writes `reports/host-capabilities-*.json` without treating host limitations as code failures. Use `collect_local_closed_beta_evidence.py` for a one-command local rehearsal: it starts a disposable API on a random local port, points SQLite/vault/vector/backup paths at `.tmp`, runs the redacted evidence collector, then shuts down only its own child process. The evidence collector writes a redacted `closed-beta-evidence-*.json`, a `closed-beta-gap-report-*.md` handoff separating code gaps from infrastructure/browser/provider/store-account work, and a `closed-beta-launch-packet-*.md` go/no-go packet for private local adapters, web beta, native shells, Obsidian export, and Docker/RLS proof, plus a `closed-beta-objective-audit-*.md` requirement-by-requirement audit of the six closed-beta goals.

Rebuild and verify the memory vector index:

```powershell
python scripts/reindex_vectors.py --verify-query "memory router"
python scripts\memory_maintenance.py --reindex
python scripts\evaluate_memory_quality.py
python scripts\evaluate_memory_infra.py
python scripts\evaluate_social_relevance.py --cases 5000
python scripts\evaluate_public_domain_social_corpus.py --sources 300
```

Use a hosted embedding provider for production-quality memory search:

```env
EMBEDDING_PROVIDER=openai
OPENAI_API_KEY=<your-openai-api-key>
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
OPENAI_EMBEDDING_DIMENSIONS=1536
```

After changing the embedding provider or model, rebuild the derived vector
index with `python scripts/reindex_vectors.py --verify-query "memory router"`.
This does not change the chat model; the LLM provider and embedding provider
are intentionally separate.

Structured journal extraction is intentionally bounded for Telegram
responsiveness. Provider-specific thinking/reasoning can remain enabled for
conversational answers when the provider supports it, but extraction calls run
without thinking and use `LLM_EXTRACTION_MODEL` plus
`LLM_EXTRACTION_MAX_TOKENS` to avoid slow, oversized JSON from the long-context
chat model. Structured calls request standard JSON-object mode, automatically
fall back when a compatible endpoint does not implement it, and use a tested
syntax-repair boundary before Pydantic validation.

Article URL ingestion is rights-aware by design. It fetches public page text with a
normal local request, never impersonates crawlers, strips authentication state,
defeats publisher controls, or substitutes unauthorized archives. If readable text
is unavailable, Thought Pins saves source metadata and looks for an authorized open copy.
Optional providers can be enabled for public pages. The recommended local chain
is `local,jina,firecrawl`: the app tries a normal fetch first, then Jina Reader
for cheap clean markdown, then Firecrawl for JavaScript-heavy public pages.
Apify is still available as an opt-in specialist fallback when a chosen Actor is
configured.

Substack links receive a first-party path before that generic chain. Thought
Pins checks the publication's official RSS feed, matches both publication URLs
and `open.substack.com` share links to the post slug, and stores the canonical
publisher URL. Only text exposed by the public feed is ingested. A paid-only or
otherwise gated post remains a source record and original link until the user
adds text they are authorized to access.

Scholarly DOI links also use an open-access resolution step. When an authorized
repository or openly licensed copy exists, Thought Pins reads that copy and keeps
the original publisher link as provenance. Otherwise the source remains metadata-only.

Every saved link becomes a document source with source domain, publisher label
where inferable (for example WSJ, The Economist, Bloomberg), article title,
author/date when exposed, raw text, chunks, a short summary, detected topics,
and key concepts. Thought Pins indexes both the full source chunks and a compact
source-characteristics memory so later chat can recall not only what happened
in your journal, but also what you have read.

Stored source text remains private retrieval material. Portable exports include
full source bodies only for user-authored, user-owned, public-domain, or openly
licensed material; other sources export metadata, provenance, and derived memory.
Ordinary source cards
show reader-facing metadata such as publication, author, date, topics, key
ideas, and processing status; they do not expose full source text, reader
provider names, access-policy diagnostics, internal IDs, or retrieval scores.
The visible source action always prefers the canonical publisher URL.

```env
ARTICLE_FETCH_PROVIDERS=local,jina,firecrawl
OPEN_ACCESS_RESOLUTION_ENABLED=true
OPEN_ACCESS_CONTACT_EMAIL=support@thoughtpins.com
JINA_API_KEY=
FIRECRAWL_API_KEY=
# ARTICLE_FETCH_PROVIDERS=local,jina,firecrawl,apify
APIFY_API_TOKEN=
APIFY_READER_ACTOR=
LIBRARY_EXTRACT_GRAPH=false
```

To smoke-test configured readers without saving anything, run
`python scripts/smoke_article_fetch_providers.py`.

To test the full public-link ingestion path with cleanup, run
`python scripts/smoke_live_article_ingest.py`. This uses a disposable user and
an isolated Qdrant path by default, then deletes the generated source, chunks,
memories, and vector points.

For a combined local engineering pass with live article and private adapter checks:

```powershell
python scripts/run_engineering_checks.py --skip-release --api-base-url http://127.0.0.1:8420 --live-article --telegram-api
```

Known subscription publishers are treated as metadata-only by default through
`ARTICLE_RESTRICTED_DOMAINS`. If a saved link is from one of those domains, or
if the fetched text contains restricted-access markers, Thought Pins saves the
source metadata without retaining the unavailable source body.

Graph infrastructure is local-first. The default is `GRAPH_PROVIDER=internal_sql`.
To experiment with Graphiti without making it a production dependency, install
`pip install -e .[graph]`, set `GRAPH_SHADOW_ENABLED=true`, and keep
`GRAPH_PROVIDER=internal_sql` until `scripts/evaluate_memory_infra.py` proves
the external graph improves recall. Promote Graphiti only after tenant deletion,
export, and recall-quality tests pass for the chosen backend.
`scripts/validate_production.py` rejects external graph and shadow modes until
that deletion contract is implemented and verified, so an experiment cannot
silently become a production data-retention dependency.

Clear local journal/library content before a fresh test cycle:

```powershell
python scripts\clear_memory_data.py --dry-run
python scripts\clear_memory_data.py --yes
```

This creates a pre-clear backup by default, preserves users/auth, clears
journal/library/graph/report rows, clears vault/report/cache files, and resets
the derived vector index.

Clean generated local smoke-test artifacts before packaging or handing off the
repo. Dry-run is the default and root runtime state is preserved unless you ask
for it explicitly:

```powershell
python scripts\clean_local_artifacts.py --json
python scripts\clean_local_artifacts.py --apply
# only when intentionally wiping local runtime state too:
python scripts\clean_local_artifacts.py --apply --include-runtime-state
```

On restricted Windows shells, old pytest temp directories may remain ACL-locked
until the workspace is reopened as Administrator.

Bootstrap a fresh workstation:

```powershell
.\scripts\bootstrap_local.ps1
```

## Private Local Adapter

The personal chat adapter is now split into a sibling private project:
`../thoughtpins-founder-telegram-adapter`. It uses the same `/v1/chat`, export,
health, auth, memory, and document-ingestion paths as the web/mobile API through
normal HTTP credentials.

Store builds do not ship that adapter, local secrets, or owner-only controls.
Production startup validation still blocks local adapter flags outside local
development, and public client config does not expose local adapter state.

## API

Public:

- `GET /health`
- `GET /v1/health`
- `GET /v1/client-config`
- `GET /v1/errors`

Auth:

- `POST /v1/auth/register` when `SYSTEM_LOCKED=false`
- `POST /v1/auth/login`
- `POST /v1/auth/oauth`
- `POST /v1/auth/email/verify`
- `POST /v1/auth/refresh`
- `POST /v1/auth/logout`
- `GET /v1/me`
- `DELETE /v1/me`

Authenticated data routes accept `Authorization: Bearer <jwt_access_token>`.
The bootstrap `API_KEY` is for admin/bootstrap workflows. Per-user API keys are
local-only by default; app clients should use JWT access tokens and rotating
refresh tokens.

- `POST /v1/chat` - preferred app surface for natural chat, journal saves,
  memory questions, article/document links, search, undo, and correction flows.
- `GET /v1/chat/conversations?page=1&limit=50`
- `GET /v1/chat/conversations/{conversation_id}/messages?page=1&limit=100`
- `POST /v1/entries`
- `POST /v1/entries/async`
- `GET /v1/jobs/{job_id}`
- `GET /v1/jobs?page=1&limit=50&status=failed`
- `POST /v1/jobs/{job_id}/retry`
- `POST /v1/jobs/{job_id}/cancel`
- `GET /v1/entries?page=1&limit=50`
- `GET /v1/entries/{entry_id}`
- `GET /v1/entries/{entry_id}/status`
- `PATCH /v1/entries/{entry_id}/importance` - set a user-owned 1-5 importance rating or clear it with `null`
- `DELETE /v1/entries/{entry_id}`
- `GET /v1/ask?q=...`
- `POST /v1/library`
- `GET /v1/library`
- `GET /v1/library/{source_ref}`
- `GET /v1/status`
- `GET /v1/health/deep` (a member token sees each check's state only; the operator, an admin account or `X-API-Key`, sees the details)
- `GET /v1/metrics` (operator only)
- `GET /v1/people/{name}`
- `GET /v1/places/{name}`
- `GET /v1/reports`
- `GET /v1/graph`
- `GET /v1/context`
- `GET /v1/export`
- `GET /v1/account/export`
- `POST /v1/export/obsidian`
- `POST /v1/export/vault?zip=true`
- `GET /v1/personality`

Use `/v1/chat` for normal web/mobile UX. It now persists durable conversation
threads and pending confirmations, so web/mobile clients can restore transcript
history and confirm risky natural actions such as undo without relying on
in-memory state. The explicit `/v1/entries`, `/v1/library`, and `/v1/ask`
endpoints remain stable for power/debug flows.

Clear first-person experiences, reflections, plans, reminders, and ideas are
automatically routed into journal ingestion; no slash command is required.
Saved entries may be rated from 1 to 5 in web and native clients, or naturally
with phrases such as "rate that five stars" and "undo that rating". This is an
optional preference signal, not a truth score: it has a bounded effect on recall
tie-breaking and a stronger effect on recap ordering. Optional post-save rating
prompts are disabled by default and can be enabled in preferences. The plain
`importance` property survives Obsidian vault export and import.
Questions and ordinary conversation remain chat turns. When classification is
ambiguous, Thought Pins replies as chat and exposes a save hint instead of
silently creating a durable journal memory.

Private-memory recall is off by default. The **Use private memories** chat
control allows entries already marked private to inform a reply; it does not
mark the outgoing message private. When the control is off, private memories
stay out of search and answer context. The server enforces `PRIVATE_ALLOW_LLM`,
and an account-level preference can set the default while an individual request
may opt out. Private entry text is encrypted at rest when
`DATA_ENCRYPTION_KEY` is configured.

Keep `PRIVATE_ALLOW_LLM` off, as production does. With it off, private entries are
never sent to a model for extraction, so nothing derived from them exists to
appear in search or answer context. With it on, private entries are extracted
like any other, and some derived details, such as entity attributes, are not yet
filtered by the private-recall control.

The initial public release is free. No subscription, in-app purchase, external
checkout, advertising, or paid SDK is shipped; `scripts/check_free_launch.py`
enforces the release contract in `deploy/store/commerce-policy.json`.


## Obsidian-Compatible Vault Import and Export

Thought Pins keeps SQL, vector, and graph memory systems as internal retrieval infrastructure. The human-readable notes layer is exported as a normal Obsidian-compatible vault folder: Markdown files, typed YAML properties, native Bases, a JSON Canvas memory map, safe Windows filenames, and wikilinks such as `[[People/Maya]]`. The compatibility target is the official Obsidian GitHub organization and Help docs at https://github.com/obsidianmd and https://help.obsidian.md/. The complete versioned contract is in `docs/architecture/OBSIDIAN_INTEROPERABILITY.md`.

Default layout:

- `Vault Home.md`
- `Journal/YYYY/MM/YYYY-MM-DD.md`
- `Entries/YYYY/MM/DD/<timestamp>-<title>.md`
- `People/`, `Places/`, `Organizations/`, `Projects/`, `Concepts/`
- `Library/Articles/`, `Library/Documents/`
- `Attachments/`, `_Indexes/`, `_Views/`, `_System/`
- `_Views/` contains four native `.base` views and `Memory Map.canvas`.
- Optional `.obsidian/` JSON defaults when `--obsidian-defaults` is requested; no community plugins are required.

Export the local default user's vault:

```powershell
python scripts/export_vault.py --zip
python scripts/export_vault.py --zip --obsidian-defaults
python scripts/validate_vault.py .\vault\<user_id>
python scripts/probe_obsidian_vault.py .\vault\<user_id>
python scripts/probe_obsidian_vault.py .\vault\<user_id> --cli --cli-vault-name "<vault-name>" --json
```

Open the exported folder directly in Obsidian with "Open folder as vault". If Obsidian is installed locally, `scripts/probe_obsidian_vault.py <vault> --open` can hand the folder to Obsidian through the local `obsidian://open?path=...` URI after validator checks pass. The probe records executable/protocol discovery, Obsidian process presence, and any vault-local `.obsidian` JSON settings created during the handoff. Entity notes and library notes include table-style cards for fast scanning, while original journal/source text is fenced so accidental `[[wikilinks]]` inside pasted material do not become broken notes.

Authenticated clients can download the same package from
`GET /v1/export/vault/download` and upload a ZIP to
the resumable `/v1/import/obsidian/uploads` workflow. Clients stage verified
chunks, preview new and changed notes, then explicitly apply or cancel the
tenant-scoped import. Interrupted uploads resume from the last committed byte;
the bounded `POST /v1/import/obsidian` endpoint remains for compatibility and
dry-run tooling. Auto mode classifies notes in Journal, Diary, Daily
Notes, or explicitly journal-tagged folders as journal memories and stores all
other Markdown notes as library sources. This boundary keeps research notes
recallable without presenting them as events the user lived. A Thought Pins
export is recognized by its manifest; only original entry and library notes are
re-imported, while generated indexes, daily rollups, entity cards, and event
cards, Bases, and the generated memory Canvas are skipped. User-authored Canvas
files become bounded library sources; Base files remain structural and are not
ingested as content. Imports are tenant scoped, idempotent by path and content,
preserve journal dates, and reject encrypted members, links, traversal paths,
oversized members, and unsafe compression ratios. Attachments are currently
reported and skipped; Markdown remains the portable source of truth.

Incremental export uses `_System/thoughtpins-export-state.json` as a hash
ledger for files generated by Thought Pins. It updates untouched generated
notes, removes only unchanged stale generated files, preserves custom notes,
and treats edited generated files as conflicts unless overwrite is explicitly
selected. A 2026-07-19 scale rehearsal exported and validated 10,000 entries
with zero findings and previewed a 100,000-note ZIP with no database writes;
the reproducible harness is `scripts/benchmark_vault_scale.py`.

Stress-test the vault exporter with legal public sources:

```powershell
python scripts/stress_vault_obsidian.py --max-source-chars 50000 --json
python scripts/stress_vault_obsidian.py --max-source-chars 30000 --obsidian-defaults --open-obsidian --json
python scripts/stress_vault_obsidian.py --offline-fixture --obsidian-defaults --with-container --json
```

The stress harness creates a temporary SQLite database, imports a public corpus, exports a vault and zip, validates the vault, runs an isolated Markdown/frontmatter/zip round trip, optionally opens Obsidian, and deletes the temporary database/vault by default. The live corpus currently includes three Sherlock Holmes public-domain books from Project Gutenberg, `Meditations`, `A Modest Proposal`, and two official Obsidian Help articles from `obsidianmd/obsidian-help`. Use only public-domain, permissively licensed, user-provided, or official free public-web sources for this harness; do not use pirated books, defeated access controls, or copyrighted source dumps.

Known limits: rendered desktop state still requires Obsidian itself. Obsidian 1.12.7+ provides an optional CLI that can read, search, query the generated Base, report unresolved links, inspect developer errors, and capture a screenshot while Obsidian is running. Earlier installs use validator success plus URI handoff/process detection. Docker/container checks are optional; if Docker is installed but the daemon is unavailable, the script records `container_check.status = unavailable` and relies on the local isolated parser check.

## Production Personality Modes

Only public-safe modes are active:

- `friendly`
- `clear`
- `mirror`

Response style is independent of voice-note capture. The public distribution
transcribes user-initiated recordings and then discards the audio. Optional
encrypted audio retention is a private/self-hosted deployment feature, is off by
default, and requires separate versioned consent from each user.
