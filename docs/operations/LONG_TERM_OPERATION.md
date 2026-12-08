# Long-term operation

Written for v1.0.0 (December 2026), for a hosted deployment left running with no
code changes. It lists what stays fixed, what can change on its own over the
years, how each change shows up, and the setting that fixes it. None of the
fixes below needs a code change.

## What stays fixed

- **The software.** Container base images are pinned by digest in the
  `Dockerfile`. Python packages are pinned with hashes in `uv.lock` and
  `requirements-prod.lock`, and frontend packages in `frontend/package-lock.json`.
  A rebuild of the same commit installs the same software for as long as those
  registries keep the published artifacts.
- **The local encoder.** Its model files are in the repository with SHA-256
  pins; nothing is downloaded at run time.
- **Releases.** A deploy goes only through `scripts/deploy_railway.py`, which
  refuses a commit without a green CI run and confirms the running revision
  afterwards. `/health` and `/ready` report that revision.
- **No dated checks in the running service.** Nothing in the server refuses to
  start after a date. The date-limited checks (dependency-audit exceptions,
  store-policy reviews) run only in CI, on a push.

## What can change by itself

Settings live on the Railway `api` and `worker` services. Changing a variable
redeploys that service, so set it on both.

| What happens | What you notice | What to do |
| --- | --- | --- |
| The AI model provider retires the chat or extraction model | Chat answers with an error. New entries still save, but no memories are extracted; their jobs retry, then stop. | Set `LLM_MODEL` to a current model from the same provider. If `LLM_FALLBACK_MODEL` or `LLM_EXTRACTION_MODEL` is set, update it too. |
| OpenAI retires `text-embedding-3-small` | Saving still works. Search keeps answering from its keyword, phrase, graph and entry channels, without meaning-based matches. | Set `OPENAI_EMBEDDING_MODEL` to a current embedding model. The model name is part of the index identity, so the service starts a new collection, and the worker's repair pass re-embeds every memory (one embedding call per memory). |
| OpenAI retires `whisper-1` | Voice notes fail to transcribe. Text capture is unaffected. | Set `TRANSCRIPTION_MODEL` to a current transcription model. |
| A provider key is revoked or runs out of credit | The same symptoms as a retired model, for that provider. | Replace `LLM_API_KEY` or `OPENAI_API_KEY`, or add credit. |
| The Qdrant Cloud cluster is suspended or removed | Search answers from the other channels; `/ready` reports `vector` not ok, so a new deploy fails its health check while the running one keeps serving. | Create a cluster, set `QDRANT_URL` and `QDRANT_API_KEY`, and redeploy. The worker runs a full repair pass at start and re-indexes every memory from PostgreSQL. |
| Resend stops sending | "Email me a sign-in link" stops working. Password and Google sign-in are unaffected. | Replace `RESEND_API_KEY`, or ignore it. |
| Google changes OAuth requirements | "Continue with Google" may stop working. Email and password still work. | Review the OAuth client in Google Cloud. |
| The Sentry project is removed | Error reports stop arriving. The service is unaffected. | Replace `SENTRY_DSN`, or remove it. |

## What only the owner can keep current

- **The Railway plan.** Everything runs there, and the hosted database has **no
  backups** (Railway's volume backups need a Pro workspace). If the plan lapses
  or the Postgres volume is lost, saved journals are lost with it. The public
  pages say this.
- **The domain.** If `thoughtpins.com` lapses, the site and app are unreachable.
  Keep auto-renew on at the registrar.
- **Storage.** The Postgres and Redis volumes are 500 MB each. In December 2026
  they held about 123 MB and 36 KB. Growth comes from saved content, so it is
  negligible without users.

## Repository automation

- **Dependency updates are off.** As of v1.0.0, Dependabot opens no
  version-update pull requests, so none pile up while the project is unchanged.
  GitHub still sends security alerts. Acting on one takes a single pull request,
  a green CI run, and `scripts/deploy_railway.py`.
- **The daily heartbeat** (`.github/workflows/production-heartbeat.yml`) only
  reports; the service does not depend on it. GitHub turns off scheduled
  workflows in a repository with no activity for 60 days. Re-enable it from the
  Actions tab if you want the daily check back.

## A yearly check (about ten minutes)

1. Open `https://thoughtpins.com/ready`. Expect `"status": "ready"` with `db`,
   `redis`, `worker` and `vector` all `ok`.
2. Sign in, save a short note, wait a minute, and ask about it in Chat.
3. Confirm that the Railway plan and the domain registration are current.

If step 2 fails, the table above maps the symptom to the setting.
