# Long-term operation

Written for v1.0.x (December 2026), for a hosted deployment left running with no
code changes. It lists what stays fixed, what can change on its own over the
years, how each change shows up, and the setting that fixes it. None of the
fixes below needs a code change.

## What stays fixed

- **The software.** Container base images are pinned by digest in the
  `Dockerfile`. Python packages are pinned with hashes in `uv.lock` and
  `requirements-prod.lock`, and frontend packages in `frontend/package-lock.json`.
  The three operating-system packages for OCR (`tesseract-ocr`,
  `tesseract-ocr-eng`, `jbig2dec`) install from the Debian index at build time,
  so a rebuild can bring newer versions of those. The running image keeps its
  exact versions until the next build, and its digest identifies it for a
  rollback.
- **The local encoder.** Its model files are in the repository with SHA-256
  pins; nothing is downloaded at run time.
- **Releases.** A deploy goes only through `scripts/deploy_railway.py`, which
  refuses a commit without a green CI run and confirms the running revision
  afterwards. `/health` and `/ready` report that revision.
- **No dated checks in the running service.** Nothing in the server refuses to
  start after a date. The only dated CI check is the dependency-audit exception
  list, which is empty. The store-policy review dates age into a CI warning, not
  a failure, so they cannot block a deploy. They fail `scripts/release_check.py`
  (the strict release gate, run by hand or from the manual strict-release
  workflow) and the closed-beta evidence collection, which pass
  `--require-fresh-policy-review`; `ci.yml` does not.

## What can change by itself

Settings live on the Railway `api` and `worker` services. Changing a variable
redeploys that service, so set it on both.

| What happens | What you notice | What to do |
| --- | --- | --- |
| The AI model provider retires the chat or extraction model | Chat answers with an error. New entries still save; their processing retries three times over a few minutes, then shows as failed under Processing activity. | Choose a current, compatible model from the same provider. **First** add its input and output prices to `LLM_PRICING_JSON`: in production the server refuses to start while a configured model has no price. Then set `LLM_MODEL`, and `LLM_FALLBACK_MODEL` or `LLM_EXTRACTION_MODEL` if they are set. Retry failed entries from Processing activity. |
| OpenAI retires `text-embedding-3-small` | Saving still works. Search keeps answering from its keyword, phrase, graph and entry channels, without meaning-based matches. | Set `OPENAI_EMBEDDING_MODEL` to a current embedding model. The model name is part of the index identity, so the service starts a new collection. The worker's full repair pass, at start-up and then once a day, re-embeds the memories in batches (pages of 128, up to ten minutes per pass). A large index takes several passes; restarting the worker starts another. |
| OpenAI retires `whisper-1` | Voice notes fail to transcribe. Text capture is unaffected. | Set `TRANSCRIPTION_MODEL` to a current transcription model. Voice uses its own key, `TRANSCRIPTION_API_KEY`. |
| A provider key is revoked or runs out of credit | The same symptoms as a retired model, for that capability only. | Replace whichever key that capability uses (`LLM_API_KEY` for chat and extraction, `OPENAI_API_KEY` for embeddings, `TRANSCRIPTION_API_KEY` for voice), or add credit. |
| The Qdrant Cloud cluster is suspended or removed | Search answers from the other channels; `/ready` reports `vector` not ok. Deploys still go live: Railway's health check, `/ready/api`, covers only the database and Redis. `scripts/deploy_railway.py` then reports the vector store as not ready and exits with an error, after both services are on the new build. | First check in the Qdrant console whether the cluster can be reactivated. If it was deleted, create one, set `QDRANT_URL` and `QDRANT_API_KEY` on both services, keep the same embedding model, and redeploy. The worker's full repair pass (at start-up, then daily) rebuilds the index from PostgreSQL in batches; the worker logs report scanned, missing and indexed counts. A ready, empty index is not yet a recovered one. |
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
  negligible without users. Uploaded originals count against a per-account
  limit (`ATTACHMENT_STORAGE_LIMIT_BYTES`, 100 MB by default), and the worker clears expired sign-in links, idempotency records, old
  sessions and abandoned vault uploads on its own.
- **The base images.** The `Dockerfile` pins its Node and Python images by
  digest, so their operating-system packages never update on their own. Once a
  year, or when an advisory names them, move both digests to the current
  `node:22-alpine` and `python:3.13-slim` builds in one pull request. When
  Debian stops serving the image's release, `apt-get update` in the build fails
  until this is done.

## Repository automation

- **Dependency updates are off.** As of v1.0.0, Dependabot opens no
  version-update pull requests, so none pile up while the project is unchanged.
  GitHub still sends security alerts. Acting on one takes a single pull request,
  a green CI run, and `scripts/deploy_railway.py`.
- **CI runs on a pinned runner image,** `ubuntu-24.04`, so a new default image
  cannot change the deploy gate unannounced. GitHub announces an image's
  retirement months ahead; then move `runs-on` to the next LTS image. If CI
  breaks for a reason unrelated to the code, `scripts/deploy_railway.py
  --skip-ci-check` still deploys; run the test suite locally first.
- **If the worker is stopped,** `/ready` reports it, and the deploy script cannot
  read which commit the worker runs. Deploy as usual with `--since <sha>`, the
  API's commit from `/health`: the API goes live (its health check covers only
  the database and Redis), and the worker deploys after it.
- **The daily heartbeat** (`.github/workflows/production-heartbeat.yml`) checks
  `/ready`, which also queries the vector store. The service does not depend
  on it. GitHub turns off scheduled workflows in a repository with no activity
  for 60 days; re-enable it from the Actions tab if you want the daily check
  back.

## Monitoring and keeping the vector store active

- **`/ready` checks the database, Redis, the worker and the vector store.** It
  does not call the AI providers. Providers usually announce model retirements
  to account holders ahead of time, so keep those inboxes read.
- **For continuous monitoring without GitHub,** point a free external uptime
  checker at `https://thoughtpins.com/ready` with the keyword `"ready"`. It
  replaces the yearly check below, except for the question asked in Chat.
- **Qdrant's free tier suspends idle clusters, and the worker keeps this one in
  use.** Qdrant's documentation says a free cluster with no use for a week is
  suspended, and one not reactivated within four weeks is deleted; it does not
  define "use". Since v1.0.2 every repair run reads the cluster, whether or not
  it finds anything to repair: it reads the collection and looks up a point,
  without calling the embedding provider. The worker starts a run every 15
  minutes, so the cluster is in use for as long as the worker runs, with no
  manual step. Each run's log line ends with `index_read=True`, or
  `index_read=False` when the cluster did not answer. Each `/ready` request
  also reads the cluster (the daily heartbeat, or an uptime checker), which is
  a second, independent source of use. Keep `VECTOR_REPAIR_INTERVAL_SECONDS`
  at its default of 900; setting it to 0 turns the repair runs off, and this
  read with them. A paid cluster has no idle policy.

## A yearly check (about ten minutes; an uptime checker alerts on steps 1 and 3 by itself)

1. Open `https://thoughtpins.com/ready`. Expect `"status": "ready"` with `db`,
   `redis`, `worker` and `vector` all `ok`.
2. Sign in, save a short note, wait a minute, and ask about it in Chat.
3. Confirm that the Railway plan and the domain registration are current.

If step 2 fails, the table above maps the symptom to the setting.
