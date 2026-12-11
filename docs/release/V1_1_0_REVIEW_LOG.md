# v1.1.0 review log

The record of the final review of Thought Pins, released on 11 December 2026 as the
project's last change. [`CHANGELOG.md`](../../CHANGELOG.md) summarises what changed; this
log says, for every fix, what was wrong, what the code does now, where it lives, and which
test fails without it. The project receives no further updates after this release.

## How the review was run

1. Eight audits read the whole codebase, each with one lens: private entries end to end;
   feature correctness; tenant isolation and data lifecycle; the web app; retrieval,
   ranking and model handling; the API surface; infrastructure, CI and supply chain; file
   handling and uploads. Each reproduced its findings with scratch scripts against the
   real code, and ranked them.
2. The fixes were made in isolated copies of the repository, each with a regression test.
   Every test was checked by restoring the original code, watching the test fail, then
   restoring the fix ("mutation check").
3. An independent reviewer read the combined change twice; its two must-fix findings were
   fixed before the second pass.
4. Six more reviews read the final code with lenses the first eight did not have: client
   compatibility (iOS, Android, web, OpenAPI); PostgreSQL semantics and row-level
   security, since tests run on SQLite; the web app in a browser at phone widths; every
   public statement against the code; the request path as an attacker; and test
   trustworthiness for years of unattended CI. Their findings were fixed the same way.
5. The published retrieval results were reproduced three ways (the replay script, the
   separately written audit code, and a third scorer written for the check), and the
   replay output was confirmed byte-identical before and after every code change.

Production was read, never written, during the review: a count of lost notes (none), the
database role's permissions, and the addresses recorded on recent sessions. Demo accounts
used for the README video were fictional and deleted afterwards.

## Saved data

| What was wrong | What changed | Where | Test |
| --- | --- | --- | --- |
| An ordinary note could be discarded while the app said "saved": journal saves were classified again on the worker, and keyword rules read notes such as "Monthly budget meeting went well" as report requests, questions or corrections. | Explicit journal saves carry `force_journal`, so they are stored whatever their wording; the report rule matches whole words and request-shaped messages only. | `api_routes/entries.py`, `chat/actions.py`, `ingestion/classify.py` | `tests/test_journal_saves_are_kept.py` |
| A correction hid unrelated memories: a substring match on the wrong value, and fallbacks that hid the newest memories when the context matched nothing. | Whole-word match with LIKE wildcards escaped; a memory must also share the correction's context; the best match is hidden, otherwise nothing. | `memory/corrections.py` | `tests/test_corrections_hide_only_what_they_name.py` |
| Deleting or undoing a correction left the memories it had hidden hidden. | Both delete paths restore and re-index what the correction superseded, sharing the demotion code. | `data_lifecycle.py`, `chat/entry_demotion.py`, `api_routes/entries.py`, `chat/actions.py` | same file |
| Two people sharing a first name were merged ("Sam Patel" into "Sam Lee"); "Al" became "Alice". | The first-name fallback applies only to a bare first name, requires the whole word, and skips titles. | `ingestion/entity_resolution.py` | `tests/test_entity_names_match_whole_words.py` |
| Common first names were typed as places or organisations ("Barbara", "Vincent"), and words inside other words linked memories to people ("will", "supermarket"). | Type hints and subject links match whole words; a name shared by several entities links to none. | `ingestion/entity_type_correction.py`, `ingestion/entity_resolution.py`, `ingestion/postprocess.py` | same file |
| A saved article became the user's own expenses and to-dos, and its memories read as journal memories. | Documents drop action items and expenses, their memories carry the document as source, and the prompt reads first-person text as the author's. | `library.py`, `ingestion/extraction.py`, `llm/prompts.py` | `tests/test_library_enrichment.py` |
| Deleting an entry left the facts it had added to people and places, and its uploaded original. | Entry deletion removes both. | `data_lifecycle.py`, `chat/entry_demotion.py` | `tests/test_entry_deletion_references.py` |
| Reaching the monthly AI budget failed entries for good with "Memory extraction failed". | The job is parked, keeps its attempt, and resumes when the month turns. | `ingestion/service.py`, `jobs.py`, `usage.py` | `tests/test_ingestion_resume.py` |
| An entry left "Processing" by a stopped worker was reported as a duplicate and never finished. | The retry the relay queues for that job may take the entry over; no other delivery may. | `ingestion/service.py`, `jobs.py` | `tests/test_ingestion_resume.py` |
| In production, notes saved from Chat were not linked to their conversation, so edits and undo could not find them, and undo failed on a foreign key. | The worker passes the conversation and message through; undo clears references first. | `jobs.py`, `chat/edits.py`, `chat/actions.py` | `tests/test_journal_saves_are_kept.py`, `tests/test_chat_engine_api.py` |
| Model output with empty fields failed an entry after it was paid for; "$1,200" became a $1 expense. | Missing lists count as empty, non-text values are coerced; thousands separators are read. | `ingestion/extraction.py`, `ingestion/explicit_facts.py` | `tests/test_extraction_resilience.py`, `tests/test_explicit_fact_recovery.py` |
| A queue outage while Chat saved a note returned a 500, and the app's resend saved a second copy. | The saved job answers "queued". | `chat/actions.py` | `tests/test_chat_engine_api.py` |
| A failed embedding call stored a placeholder vector as if real. | The call raises; the repair sweep retries later. | `llm/openai_compatible_client.py` | `tests/test_llm_client.py` |
| With the model provider down, a question failed. | It is answered from saved memories. | `chat/memory_answer.py` | `tests/test_chat_engine_api.py` |

## Search

| What was wrong | What changed | Where | Test |
| --- | --- | --- | --- |
| Reranking recomputed each candidate's similarity against every selected item each round: 4 to 20 s of CPU per question for a few hundred memories. | Each candidate keeps its highest similarity and updates it against the newest pick only. Identical selection, about 40 times faster. | `memory/ranking.py` | `tests/test_mmr_incremental.py` (compares against a copy of the old loop) |
| Chat built its context twice; the navigation map ran seven count queries per entity, twice; raw-entry search loaded memories per entry. | One build; grouped counts; one query. | `chat/engine.py`, `chat/reply.py`, `memory/context_sections.py`, `memory/search_support.py` | `tests/test_chat_engine_api.py`, `tests/test_context_query_cost.py`, `tests/test_search_resilience.py` |
| Accented names produced no or wrong keyword terms ("José" became "jos"). | One shared fold strips accents before the tokenizers; ASCII text tokenizes exactly as before; accented words are also probed as written. | `memory/query_terms.py`, `memory/search_analysis.py`, `memory/social_relevance.py`, `memory/search_support.py` | `tests/test_accent_folding.py` |
| Substring false matches: an entity's type counted as its name; "Tom" matched "Tomorrow"; "Al" found Natalie; `_` and `%` were wildcards; "father_of" counted as place evidence. | Whole-word matching, escaped wildcards, labels split on `_`. | `memory/search_support.py`, `memory/context_package.py`, `memory/store.py`, `memory/search.py`, `memory/social_relevance.py` | `tests/test_whole_word_matching.py` |
| A vector store that failed to start was retried by every request behind a lock. | The failed start is remembered for a minute. | `memory/vector_store.py`, `memory/qdrant_local.py` | `tests/test_vector_store.py` |
| Two capped scans were unordered; the repair sweep skipped a row when an earlier one changed; document chunks went to the embedding call in one request. | Stable ordering; paging by last id; batches of 64. | `memory/search_support.py`, `memory/entry_vectors.py` | `tests/test_search_resilience.py`, `tests/test_entry_vector_indexing.py` |

## Privacy and security

| What was wrong | What changed | Where | Test |
| --- | --- | --- | --- |
| Anyone could register another person's address with a password; the owner's later Google or emailed sign-in landed in that account while the stranger's password still worked. | The first sign-in that proves the address removes a password nobody proved and ends the account's other sessions. The response says so, and the app shows a notice; a new password can be set with an emailed code. The account and its data are one account throughout. | `account_claim.py`, `api_routes/auth.py`, `frontend/src/app/*` | `tests/test_account_claim.py`, `frontend/e2e/auth-recovery.spec.ts` |
| Every web conversation shared one in-memory history key, so one person's recent chat could reach another's prompt. | The reply receives its own conversation's history; the shared cache is not used by the API. | `chat/engine.py`, `chat/reply.py` | `tests/test_chat_history_isolation.py` |
| Request metrics listed every account's request paths to any signed-in user, keyed by raw path. | Operator only; keyed by route template. | `api_routes/metadata.py`, `api_gateway.py` | `tests/test_request_hardening.py` |
| System status showed internal hosts and global counts to members. | Members see states and their own processing counts. | `api_routes/metadata.py` | `tests/test_request_hardening.py` |
| Private recall left out private entries' memories but not their relationship facts. | Both are left out. | `memory/search_support.py`, `memory/search.py` | `tests/test_graph_evidence_privacy.py` |
| An entry resumed after a crash skipped the private check; Telegram's confidential mode, `/today`, `/mark_chat` and `/save_last_chat` could show or re-save private entries. | The private check applies on resume; the commands leave private entries alone; confidential mode needs the setting on. | `ingestion/service.py`, `bot/*` | `tests/test_ingestion_resume.py`, `tests/test_telegram_private_entries.py` |
| People saw raw exception text from failed jobs, imports and deletions. | A generic message with the error's type name. | `jobs.py`, `api_routes/voice.py`, `vault/transfers.py`, `bot/journal_commands.py` | `tests/test_jobs.py`, `tests/test_voice_archive.py`, `tests/test_vault_chunk_storage.py` |
| Sign-in codes could be guessed in parallel past their attempt cap, and a link used twice at once signed in twice. | Single conditional updates. | `magic_link.py` | `tests/test_magic_link_auth.py` |
| Session records took the client address from the spoofable end of `X-Forwarded-For`. | The gateway's rule everywhere. | `api_routes/auth.py` | `tests/test_auth_sessions_api.py` |
| A non-ASCII credential header, a NUL byte, or a huge page number were 500s with error reports. | 401, 400 and 422. | `api_gateway.py`, `api.py`, route parameters | `tests/test_request_hardening.py` |
| 422 errors echoed the submitted value, including passwords; API responses had no cache header; an unused graph page did not escape names; the assets helper was not confined to its folder; crash reports kept names in URLs; production accepted the example files' placeholder secrets. | Input dropped from 422s; `Cache-Control: no-store`; the page removed; the path confined; URLs redacted; placeholders refused. | `api_gateway.py`, `api_routes/exports.py`, `api_routes/public.py`, `logging_config.py`, `config.py` | `tests/test_request_hardening.py`, `tests/test_no_sensitive_data_in_logs.py`, `tests/test_production_validation.py` |

## One account could slow the service for everyone

| What was wrong | What changed | Where | Test |
| --- | --- | --- | --- |
| Patterns whose time grew with the square of a note's length could hold an import or export for hours. | Linear patterns with the same results on normal input. | `vault/import_archive.py`, `vault/importer.py`, `vault/export_format.py`, `vault/frontmatter.py`, `vault/validator.py`, `memory/context_package.py` | `tests/test_vault_import.py`, `tests/test_vault_export.py`, `tests/test_whole_word_matching.py` |
| A URL fetch had only a per-read timeout; a slow server could hold request threads; the Substack feed skipped the address checks. | A 30-second total deadline; URL saves in the upload tier; the feed through the checked reader; only web addresses kept as "original" links. | `article_fetch.py`, `article_providers.py`, `article_parsing.py` | `tests/test_article_ingestion.py` |
| The body-size limit read only `Content-Length`, so a body sent without one was unlimited; upload routes allowed ~133 MB. | A middleware counts the bytes that arrive; the upload cap matches the content cap. | `api_gateway.py` | `tests/test_request_hardening.py` |
| Vault imports: the direct route could hold a gigabyte of notes; one damaged file failed the whole import; an account could stage unlimited uploads; failed imports kept their data; a stuck import was retried forever. | A 64 MB cap; damaged files skipped with a warning; one import processed at a time (a new upload replaces an idle one); staged bytes capped; chunks removed on failure; a stale run is failed after two time limits. | `vault/import_archive.py`, `vault/importer.py`, `vault/transfers.py`, `vault/transfer_storage.py`, `vault/canvas.py` | `tests/test_vault_import.py`, `tests/test_vault_chunk_storage.py` |
| A downloaded vault export stayed on the server; export filenames could exceed Linux limits; reserved names were missed; the status count walked every account's files. | Built in a private temporary folder and removed after sending; names capped by bytes; reserved names checked; own files only. | `api_routes/exports.py`, `api_routes/memory.py`, `vault/markdown.py`, `media/attachments.py` | `tests/test_vault_export.py`, `tests/test_attachment_ownership.py` |
| Photo text recognition ran unbounded at full size with the server's environment. | Downscaled to 4000 px, a shared concurrency slot, a scrubbed environment, explicit image formats. | `media/extraction.py`, `media/ocr.py`, `media/pdf.py`, `media/pdf_images.py` | `tests/test_media_extraction.py` |
| Uploaded originals had no storage limit; transcription was billed by file size. | 100 MB per account (`ATTACHMENT_STORAGE_LIMIT_BYTES`), the text always saved; billing by reported duration. | `media/attachments.py`, `uploads.py`, `bot/photos.py`, `media/transcription.py` | `tests/test_uploads_api.py`, `tests/test_media_extraction.py` |
| Rate limits counted raw paths (a fresh allowance per id), readiness had none, IPv6 clients had one per address, `/register` had its own, reading the journal counted as an upload, and reports wrote a file per request. | Allowances per route; readiness counted; IPv6 by network; the alias shares the route's allowance; journal reads in the default tier; no report files on shared deployments. | `api_gateway.py`, `api.py`, `api_routes/exports.py` | `tests/test_request_hardening.py`, `tests/test_production_guardrails.py` |
| Nothing removed expired sign-in links, replay records, old sessions, abandoned uploads, or a job's copy of entry text. | An hourly sweep on the worker, bounded per pass and per account. | `retention.py`, `idempotency.py`, `worker.py` | `tests/test_retention_sweep.py` |

## Web app

| What was wrong | What changed | Where | Test |
| --- | --- | --- | --- |
| After a reload, Chat showed the oldest 100 messages. | The messages route takes `latest=true`; Chat uses it, and loads once per account. | `chat/store.py`, `api_routes/chat.py`, `features/chat/ChatView.tsx` | `tests/test_chat_message_paging.py`, `e2e/chat-history.spec.ts` |
| A retried save sent a new message id, so the server could store a note twice. | Capture, the quick composer, the draft queue and Chat keep the first id; after a server-side id conflict Chat uses a fresh one. | `features/capture/CaptureView.tsx`, `App.tsx`, `core/encryptedDraftQueue.ts`, `features/chat/useChatSubmission.ts` | `e2e/saving-recovery.spec.ts`, `e2e/robustness.spec.ts` |
| One click deleted an entry permanently; focus was lost afterwards. | A confirmation row with an in-flight guard; focus returns to the list. | `features/entries/EntriesView.tsx` | `e2e/saving-recovery.spec.ts` |
| A failed settings request showed the AI-consent screen again. | A retry screen; consent only when the version differs. | `App.tsx`, `app/AIConsentScreen.tsx` | `e2e/auth-recovery.spec.ts` |
| Long loops kept a renewed session's old token; a second tab signed the first out; a stored vault import id was forgotten on any error; uploads failed on a rate limit. | Loops follow the live token; a tab adopts the other's renewal; the id is forgotten only on a 404; uploads wait out the allowance. | `core/sessionRecovery.ts`, `features/account/VaultTransferPanel.tsx`, `api-transport.ts` | `e2e/renewal-during-work.spec.ts`, `e2e/vault-import-limits.spec.ts`, `tests/sessionRecovery.test.ts` |
| Smaller items: the "Saved as journal" label, Edit on upload bubbles, an unmarked rejected file, missing editor styles, the account export rendered on the page, out-of-order search results, non-web "original" links, storage access that could blank the app, notice roles. | Each fixed. | `features/chat/*`, `features/account/AccountView.tsx`, `features/memory/MemoryView.tsx`, `components/*`, `core/storage.ts` | `e2e/robustness.spec.ts`, `tests/sourceLinks.test.ts` |
| Android: a refused session refresh left the dead session in place. | The client signs out, as iOS and the web do. | `mobile/android/thoughtpins-core` | `ThoughtPinsApiClientTest.kt` |

## Long-term operation

| What was wrong | What changed | Where | Test |
| --- | --- | --- | --- |
| CI would have failed on its own from 18 March 2027, when the store-policy review dates turned 120 days old, and deploys require a green run. | Age is a warning; it fails only the store-release checks, which pass `--require-fresh-policy-review`. | `scripts/check_store_submission_packet.py`, `scripts/app_store_compliance_check.py`, `scripts/release_check.py` | `tests/test_store_submission_packet.py`, `tests/test_app_store_compliance.py` |
| Railway's deploy health check was the full readiness check, so a stopped worker or a suspended vector store blocked every API deploy. | `/ready/api` checks what the API needs (database, Redis); `/ready` stays the full verdict. | `deploy/railway-api.json`, `api_routes/metadata.py`, `runtime_health.py` | `tests/test_request_hardening.py` |
| The API exited at once on a slow database and the worker on a slow Redis, using up the ten restarts the configuration allows. | A bounded wait with backoff; the worker starts and records its heartbeat once ready. | `server.py`, `worker.py` | `tests/test_services_survive_slow_dependencies.py` |
| Worker heartbeat age depended on the container's time zone. | Epoch seconds on both sides. | `jobs.py` | `tests/test_jobs.py` |
| CI ran on a moving runner image; a leftover diagnostic workflow ran on every push; `.gitignore` did not cover filled-in `.env.*` files. | `ubuntu-24.04` pinned; the workflow removed; `.env.*` ignored, templates kept. | `.github/workflows/*`, `.gitignore` | (configuration) |
| The bundled encoder and fonts carried no licence notices. | `NOTICE`, `models/all-MiniLM-L6-v2/README.md`, `site/assets/fonts/OFL.txt`. | repository root, `models/`, `site/assets/fonts/` | (documentation) |
| Operations guides described a migration path that no longer worked, backups as a toggle, Sentry as off, and metrics as open to any token. | Corrected, with the yearly upkeep and the deploy-with-a-stopped-worker path written down. | `docs/operations/*.md` | `scripts/check_docs_links.py` |

## Documentation and presentation

- README: results at a glance (the published numbers, a chart, what supports them and what
  they do not show), a diagram of both the save path and the ask path, a new demo video,
  the project status and a "Final review" pointer. The chart and diagram follow the
  viewer's GitHub theme and fall back to the dark version elsewhere.
- Public statements that the review found out of date were corrected: the privacy page
  and data-handling guide (deleted entries now take their uploaded file with them;
  exports are removed after download), the store data-safety inventory, the mobile API
  contract (migration notes for this release), the module map, and the settings
  templates.
- [`TECHNICAL_DEBT_REGISTER.md`](../architecture/TECHNICAL_DEBT_REGISTER.md) records what
  was found and deliberately left, with the reason for each.

## Verification of the final state

- Backend: 1,533 tests passed, 0 failed. Browser: 486 passed on Chromium, WebKit and
  Firefox. Android core module: 8 passed. All 37 CI gate scripts, `ruff`, `mypy`
  (including the strict trio). The research replay is byte-identical to the previous
  release's output.
- Each code fix above was mutation-checked: with the fix removed, its test fails.
