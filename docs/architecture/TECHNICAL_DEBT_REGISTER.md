# Technical Debt Register

Last reviewed: 2026-12-10

This register is intentionally candid. A production codebase with no technical
debt is not a credible claim. Thought Pins uses tests and architecture fitness
functions to keep known debt bounded while high-risk behavior remains stable.

## Operating Policy

- Each debt item has evidence, a containment mechanism, and an exit condition.
- Large legacy modules are size-ratcheted by
  `scripts/check_architecture_budget.py`; they may shrink but may not grow.
- New source files have lower size limits and core layers cannot import
  transport adapters.
- Refactors are feature-sliced and behavior-preserving. Broad file moves are
  not accepted without contract tests and a rollback path.
- Security, privacy, tenant isolation, data loss, and release correctness take
  precedence over cosmetic structural cleanup.

## Active Items

### TD-001: FastAPI Composition Module

`src/thoughtpins/api.py` still contains schemas, middleware, response mapping,
and legacy routes despite the presence of `api_routes/`.

- Risk: high review cost and accidental coupling between route families.
- Containment: no business logic should be added; new routes belong in a router
  module; line count cannot increase.
- Exit: move schemas into feature-owned schema modules, extract remaining route
  families, and leave only app construction, middleware registration, and
  dependency wiring.

**Closed 2026-08-06.** Response mapping moved to `api_errors.py`, which was
the last thing in the file the exit condition did not allow. What remains is
app construction, exception handlers, middleware, dependency wiring, and
in-process metric counters — zero routes, zero schemas. The module is 364
lines, down from 519, and the ratchet is tightened to match rather than left
slack for future growth.

### TD-002: Telegram Compatibility Adapter

`src/thoughtpins/bot/commands.py` retains context assembly, legacy command
handlers, and compatibility glue while newer command families live in focused
modules.

- Risk: transport-specific behavior can diverge from the shared chat engine.
- Containment: new product behavior must land in core modules; Telegram code is
  an adapter; line count cannot increase.
- Exit: extract context packaging and conversation compatibility, then leave
  command registration and thin response formatting.

**Restated 2026-08-06 after auditing the imports rather than the line count.**
The size is a symptom; the actual defect is dependency direction.
`chat/engine.py` — core, serving the web and native clients — imports
`generate_conversation_reply` from `bot/commands.py`, a transport adapter.
Every web chat reply is currently produced by a function that lives in the
Telegram module. That is precisely the risk this item names, and it is already
half-admitted in the code: the function's own docstring says it generates a
reply "for any product surface".

- Evidence, measured rather than estimated: bringing `src/thoughtpins/chat`
  under the dependency rule surfaced **ten** forbidden imports across four
  modules, not the single one first suspected.
  - `chat/actions.py` → `bot.journal_commands`, `bot.natural_commands`,
    `bot.profile_commands`, `bot.style_memory`, `founder.ops`
  - `chat/engine.py` → `bot` (reply generation)
  - `chat/memory_answer.py` → `bot.personality`, `bot.style_memory`
  - `chat/models.py`, `chat/store.py` → `bot.natural_commands`
- Why it survived: the rule already forbade `thoughtpins.bot`, but its `paths`
  list covered `memory`, `ingestion`, `vault`, `llm` and `reports` — not
  `chat`. The engine that serves every surface was the one core package
  nobody was checking.
- Contained as of 2026-08-06: `chat` is now inside the rule and all ten
  imports are declared exceptions carrying this item's number. New violations
  fail the gate — verified by adding one and watching the count rise — and the
  gate rejects an exception that stops matching, so the list cannot rot into
  permission.
- Exit: move personality, writing style, and natural-command routing into
  `thoughtpins.chat` — they are product concepts filed under a transport by
  history, not by design — leave re-exports in `bot/` for the adapter, and
  delete each exception as its import disappears. The conversation cache is
  already correctly placed in `chat/conversation_state.py`, so no state moves.
- Deliberately not attempted in the same pass that found it: the move relocates
  module-level cache state shared by several call sites, and shipping that
  half-done would put every chat reply at risk to close a documentation item.

**Closed 2026-08-09**, except for one import that belongs to a different
concern. Nine of the ten exceptions are gone; `chat` no longer imports `bot` at
all. What remains is `chat/actions.py` → `founder.ops.build_doctor_report`,
which is a diagnostics call, not a transport dependency, and is declared with
its own reason rather than left under this item's number.

The feared part turned out not to exist, and the real defect was worse than
recorded. See the 2026-08-09 pass below.

### TD-004: Stylesheet Concentration

The authenticated web app and marketing site each have a large global
stylesheet.

- Risk: selector coupling and visual regressions across responsive breakpoints.
- Containment: design tokens and contract tests remain authoritative; existing
  files cannot grow.
- Exit: split tokens/base/layout from feature styles without changing selector
  behavior, then add screenshot baselines for the extracted surfaces.

The stylesheet split is complete across foundations, layout, components,
chat, memory, utilities, and responsive layers. Two intentionally broad visual
layers remain exact-size-ratcheted while browser and screenshot contracts guard
their behavior. This item is controlled and can close after those layers are
feature-sliced without changing the public design contract.

**Reduced 2026-08-09, not closed.** Both remaining layers were misnamed rather
than merely large. `100-responsive.css` was 853 lines of which only 646 were
responsive; the rest were reduced motion, dark mode, and touch targets, filed
there by accumulation. `50-adaptive.css` was the same plus a print block. Each
is now split along those existing section boundaries:

- app: `100-responsive.css` 646, `110-motion.css` 24, `120-color-scheme.css` 137,
  `130-touch-targets.css` 47
- site: `50-motion.css` 110, `52-responsive.css` 345, `54-color-scheme.css` 204,
  `56-reduced-motion.css` 17, `58-print.css` 75, `59-touch-targets.css` 54

Every new file is a contiguous byte range of the original, imported in the
original order, so concatenating them reproduces the file that was there before
— checked against the committed blob, not asserted. That matters because both
files sit last in their `@import` chain and are pure override layers, where a
reordering would change computed style without changing any rule.

This is a slice by concern, not the slice by feature the exit condition asks
for. A feature slice would have to lift rules out of shared media blocks and
regroup them, which changes cascade order and cannot be verified this way. The
honest position is that theming is now reviewable on its own and the largest
file dropped from 853 lines to 646, but the exit condition as written is not
met, so the item stays open.

### TD-006: Native Execution Evidence

Windows can validate source shape but cannot execute Xcode, iOS Simulator,
code signing, archive validation, TestFlight upload, VoiceOver, or device tests.

- Risk: source checks can miss platform or entitlement failures.
- Containment: native submission remains explicitly false in
  `deploy/store/native-review-handoff.json`; Mac release automation fails closed
  when signing inputs are absent.
- Exit: complete the signed Mac runbook, retain archive/device evidence outside
  source control, and update the handoff only after those artifacts pass.

### TD-007: The Client Version Gate Is Dead Code

`ClientConfig` carries `minimum_supported_clients`, `recommended_clients`, and
`store_urls`, and both shells implement `evaluateClientVersion` — iOS in
`mobile/ios/ThoughtPinsCore/Sources/ThoughtPinsCore/VersionPolicy.swift`,
Android in the matching `VersionPolicy.kt`. Neither shell calls it. Nothing
reads the decision, so no build has ever been blocked or nudged by it.

- Risk: this is the only lever that retires a shipped client. Once v1.0 is on
  the App Store, a version with a data-corrupting bug keeps running against
  production and the server has no way to stop it. The server-side half is
  already built and returning values into a void.
- Containment: none in the app. The server can still refuse individual
  endpoints, which degrades rather than directs.
- Deliberately not fixed before submission: wiring it means a new blocking
  screen, and a blocking screen that misjudges its own version locks every
  install out of the product. That cannot be validated from Windows — see
  TD-006 — and shipping an unexercised lockout path into a first review is a
  worse risk than the gap it closes.
- Exit: implement on the Mac alongside the first simulator run. Prove all three
  branches (supported, recommended, blocked) against a stubbed `ClientConfig`
  in `ThoughtPinsCore` tests, and prove the blocked screen still offers the
  store link and sign-out before it ships.

### TD-008: App Ingestion Never Writes To The Vector Index

Saving a journal entry through the API — which is every web, iOS and Android
save — creates `Memory` rows in PostgreSQL and stops there. Nothing in
`src/thoughtpins/ingestion/` touches the vector store; the word "vector" does
not appear in that package. The five `vector_store.add(...)` call sites are
`bot/journal_commands.py` (Telegram), `library.py` (saved readings),
`memory/corrections.py`, `memory/reindex.py`, and `memory/vector_refresh.py`
(repair after an entry rewrite). None of them is the app's ingestion path.

So the vector channel only ever held content that arrived through Telegram, or
that someone rebuilt by hand with `scripts/reindex_vectors.py`.

Found on 2026-09-03 while restoring a deleted Qdrant cluster: a new account
saved an entry, the entry was retrievable by chat within seconds, and the
Qdrant collection stayed at zero points across eight minutes of polling. The
collection was auto-created, so the credentials and connection were fine.

- Risk: one of eight retrieval channels is dark for app-created content.
  `RankingWeights` was tuned with vector evidence available, so the blend is
  running off-design, and the benchmark numbers in the README were measured on
  a corpus that had been reindexed by hand.
- Containment: real, and it is why this went unnoticed for so long. The other
  seven channels answer well — the same entry that produced no vector was
  recalled correctly and specifically by chat one minute later. Retrieval
  degrades rather than fails, which is the intended design and also the reason
  nothing alerted.
- Deliberately not fixed before submission: indexing on ingest adds an
  embedding call to the write path, which means new latency on the one
  interaction that must feel instant, and a new failure mode — what a failed
  embedding does to an otherwise successful save. Neither is a change to make
  days before a first review, and no reviewer can see the gap.
- Interim: `scripts/reindex_vectors.py` populates the index from the database
  and can run on any schedule. It needs a shell inside Railway, since
  `DATABASE_URL` is internal-only and `DATABASE_PUBLIC_URL` is unset.
- Exit: write vectors from the ingestion pipeline, asynchronously, so a failed
  embedding leaves the entry saved and queues a retry rather than failing the
  write. Prove it with a test that saves through the API and asserts the vector
  count rose, which is the assertion that would have caught this.

**Closed 2026-09-29.** `ingestion/service.py` hands each committed save to
`memory/entry_vectors.py`, which production runs as its own worker task
(`thoughtpins.index_entry_vectors`), so a save waits on neither the embedding
provider nor Qdrant. Vectors for storage are now embedded strictly: a provider
failure raises, instead of the zero vector `add()` falls back to, so a failed
embedding leaves the entry saved and its memories visibly unindexed. The retry
is a repair sweep that asks the index which live memories have no vector and
indexes those. The worker queues it over every memory at start-up and once a
day, which is also the backfill for entries saved before this, and over the
last 72 hours every 15 minutes. Deletion wins both races with indexing: the upsert holds the
account row `FOR SHARE`, which account deletion's `FOR UPDATE` waits on, and
ids are checked again after the upsert, so an entry deleted mid-write loses its
vectors. `tests/test_entry_vector_indexing.py` saves through the API and
asserts the vector count rose; each layer has a test that failed when that
layer was removed.

### TD-009: The Review Seeder Cannot Write Content To Production

`scripts/seed_review_account.py --allow-production` creates the account and sets
the password, then fails inserting its demo content:

```
psycopg2.errors.InsufficientPrivilege: new row violates row-level security
policy for table "raw_entries"
```

That is RLS behaving correctly. `_set_postgres_tenant_context` in `store.py` is
an `after_begin` listener, so it issues
`set_config('app.current_user_id', ...)` only when a transaction *begins* inside
a tenant context. `review_seed.py` never establishes one — it references neither
`tenant_context` nor any equivalent — so the session variable the policy reads is
never set and every insert for the new user is refused.

It has passed locally throughout because SQLite has no row-level security. This
is the "works on the dev database, fails on the production one" shape the RLS
gates exist to catch, in a script those gates do not cover.

- Risk: partial failure is the bad part. The account is left signed-in-able and
  empty, and `REVIEW_NOTES.md` promises a reviewer a pre-loaded account. A
  reviewer signing into blank screens cannot evaluate the app, and the notes
  read as untrue. Discovered on 2026-09-03 days before submission.
- Containment: the account was populated afterwards through the public API,
  which scopes correctly — and which is arguably better evidence, since the demo
  data is then created exactly the way a person creates it. The review notes now
  say to check for content after any reseed.
- Deliberately not fixed now: the fix has to establish the tenant context
  *before* the transaction opens, and getting that subtly wrong yields a seeder
  that appears to work while writing nothing, which is how this got here. It
  needs a test against PostgreSQL rather than SQLite, and that is not a change
  to land days before a first review while the working review account depends
  on the same code path.
- Exit: wrap the seeding in a tenant context established before the session
  begins its transaction, and cover it in the PostgreSQL RLS suite rather than
  the SQLite one — asserting rows exist afterwards, not merely that the call
  returned.

## Closed In The 2026-08-05 Retrieval Pass

Four defects found by auditing the retrieval path rather than by a failing
test. Each is now covered by a test asserting the property, not the fix.

- **Non-deterministic candidate identity.** Graph evidence was keyed on
  Python's builtin `hash()` of the fact text, which is salted per interpreter.
  The same fact carried a different identity in the API than in the worker and
  a different one on each run, quietly invalidating the replayable-ablation
  property the ranking module documents. Now a BLAKE2b digest, with a test that
  spawns fresh interpreters to confirm agreement and a second test guarding the
  premise so the rationale can be revisited rather than cargo-culted.
- **Session leak on the failure path.** `memory.search` closed a session it
  owned only on the success path, so any raising channel leaked the connection
  under exactly the load that matters. Ownership is now a context manager.
- **Failure isolation applied to one channel of eight.** Only vector retrieval
  was guarded; every other provider could fail the whole query. Each channel is
  now guarded. Clarified 2026-09-21: optional provider failures reduce recall,
  but SQLAlchemy failures surface as `SearchUnavailable` because the shared
  transaction may be aborted. The error retains the class, excluding SQL
  payloads and chained exceptions from formatted tracebacks. A failed source of truth must not look like a successful empty
  search; the transaction owner decides whether to roll back.
- **Unbounded resolution memo in a long-lived worker.** The entity-resolution
  cache keyed on a hash of the passage — correct, since "Apple" resolves
  differently per context, but it makes keys effectively unique per entry, so
  the dict grew for the life of the process and never released. Now LRU-bounded
  at 4,096 entries, with concurrent-writer coverage. Worker memory is the
  dominant line in this deployment's hosting cost, so the bound is
  load-bearing rather than defensive.

- **Retry without backoff or jitter.** The LLM client paused a constant
  interval between attempts. Against a provider returning 429 that is the wrong
  shape twice: the delay never widens, and every concurrent worker returns to
  the wire at the same instant, so one rate-limit event reconverges into the
  next. Now exponential with full jitter, capped at 8s so a doubling delay
  cannot become a multi-minute stall. Tested for bounds, for growth, and for
  the herd actually spreading across the window rather than clustering.

Structural result: `memory/search.py::search` fell from cyclomatic complexity
30 to 3 by separating orchestration from the eight channel collectors, and the
nineteen ranking coefficients are now declared and bounded in one validated
dataclass instead of a third of them sitting as literals inside the scorer.

Checked and found already correct, recorded so the next audit can skip them:
outbound HTTP carries explicit timeouts; there are no mutable default
arguments anywhere in the tree; vector retrieval enforces tenancy twice, at the
index and again when the hit is re-read through the tenant-scoped SQL query.
The remaining unbounded module state is confined to the founder Telegram
adapter, where an approved-user allowlist bounds it in practice.

## Closed In The 2026-08-06 Pass

- **Voice retention could be enabled onto a disposable filesystem.** The archive
  writes to a path that a container rebuilds on every deploy, so an operator who
  turned retention on without a mounted volume would take a user's consent to
  keep their recordings and then lose them — discovered only when someone went
  looking for audio that was gone. Startup now refuses that combination, with an
  explicit override for durable storage the check cannot recognise.
- **Editing a chat turn had no implementation.** Now supported end to end. The
  product-specific part is that a retired turn may have written a journal entry:
  it is neither deleted nor silently orphaned, but kept and reported so the
  interface can raise it. Fifteen tests cover ownership, cross-conversation
  isolation, timestamp ties, and double-retirement.
- **Three files crossed their size budgets** while the above landed. Rather than
  granting new ratchets — the policy is that files may shrink, not grow — the
  editor moved to its own component, declarative plumbing moved out of the model
  module, and Telegram startup policy moved out of configuration. All three are
  back under the default budget with no ratchet added.

## Closed In The 2026-08-07 Robustness Pass

- **Near-duplicate answers were never diversified.** `_needs_diversification`
  asked whether the pool held several distinct evidence *views* — multiple
  retrieval channels, repeated source keys, differing social facets. A pool of
  near-identical memories arriving on one channel from different entries
  answered no to all three, so maximal marginal relevance was skipped exactly
  when it was most needed and the answer became the same sentence four times.
  Found by an adversarial test written to fail rather than to reassure. The
  check now also measures textual redundancy across the selectable head.
- **A property test over randomised corpora** surfaced that `rerank_results`
  writes fused scores back onto its inputs, so replaying over the same objects
  compounds one ranking pass on another. That is why
  `clone_candidates_for_rerank` exists; it is now pinned by a named test
  instead of being a footgun documented only in a docstring.

Recorded because it matters more than the fixes: the existing social-relevance
harness reports 1.0 across five thousand randomised cases. A benchmark that
never fails has stopped measuring — it proves only that the generator and the
ranker agree about what is easy. The new suite is built the other way round:
each case is a specific way ranking is known to go wrong, with a distractor
engineered to beat the right answer on some signal the ranker uses.

## Closed In The 2026-08-08 Surface Pass

Two surfaces had been asserted production-grade without being re-checked since
they were last changed. Both had real faults.

- **The README did not render.** The banner used `<picture>` with relative paths
  in `<source srcset>`; GitHub rewrites relative URLs in an `img` src but not
  inside srcset, so both sources failed and — because sources take priority over
  the fallback — nothing displayed at all. The CI badge returned 404 because
  Actions badges do not exist for private repositories, rendering as a broken
  image beside the licence badge. Now a single `img`, a static gates badge, and
  a check that strips HTML comments then verifies every image resolves, every
  remote badge returns 200, every relative link exists, and tables are not
  ragged.
- **The Telegram adapter had two latent crashes**, both the same shape:
  `data.get(k) if isinstance(data.get(k), dict) else {}`. Calling `.get` twice
  asks a reader — and a type checker — to believe two separate lookups agree.
  Now read once and narrowed on the local. Ten files were unformatted and three
  pytest cache directories were sitting in the project root.

Added the contract that actually matters for that surface: Telegram rejects the
entire send on malformed HTML, so a stray unbalanced tag does not degrade a
message, it replaces a good answer with silence. Every message shape the adapter
can emit is now asserted valid against hostile input — script tags, unbalanced
markup, six-thousand-character replies, emoji runs, and bare ampersands — plus a
case proving a trim never cuts an HTML entity in half. The adapter went from 31
tests to 54.

## Closed In The 2026-08-09 Dependency Pass

TD-002 said the chat engine reached into the Telegram adapter. Measured against
the code rather than the description, it mostly reached *through* it. Of the six
names `chat/engine.py` imported from `bot/commands.py`, five were re-exports of
things already living in core: `answer_with_llm` in `chat/memory_answer.py`,
`build_memory_context_package`, `describe_memory_context_package` and
`_format_context_diagnostics` in `memory/context_package.py`, and
`CONVERSATION_CACHE`, which was already only an alias of the dict in
`chat/conversation_state.py`. Only reply generation genuinely lived in the
transport.

**The one real crossing hid a user-visible bug.** `bot/commands.py` did not
re-export `answer_with_llm` unchanged — it wrapped it to pass
`max_response_chars=3900`, Telegram's message boundary. The engine called that
wrapper, so **every report answer served to the web and native clients was
truncated at Telegram's limit**, on a route whose whole purpose is long output.
This is exactly the risk the item names — "transport-specific behavior can
diverge from the shared chat engine" — and it had already happened. Nothing
detected it, because a dependency-direction gate can see that core imports a
transport but not that the transport quietly changed the answer on the way
through. The engine now calls the core function, whose transport limit defaults
to none.

The seam for the genuine move was already in the signature.
`generate_conversation_reply` took `trim_for_telegram: bool`, and both web call
sites passed `False` — the function had been surface-agnostic in everything but
its address. It now lives in `chat/reply.py` taking an injectable `trim` and
`persist`; `bot/commands.py` keeps a wrapper that supplies Telegram's trim and
cache path, so the adapter and its tests keep the signature they had.

Corrections to the exit as written:

- **The dangerous part did not exist.** The item deferred this work because it
  "relocates module-level cache state shared by several call sites." The only
  such state, `CONVERSATION_CACHE`, never moved — it was already in
  `chat/conversation_state.py`. The other module-level cache, `_PENDING` in the
  natural-command router, moved as one object with its module and is still one
  object; re-exporting rather than copying is what keeps that true.
- **The prescribed re-export shims were not needed.** The exit said to leave
  re-exports in `bot/` "for the adapter." Checked rather than assumed: nothing
  outside `src/` and `tests/` imported those paths, and the founder Telegram
  adapter talks to the API over HTTP. Shims would have been dead code the gate
  cannot see. The importers were repointed instead.
- **Three more functions had no transport in them at all.**
  `_refresh_vectors_after_removed_memories`, `_demote_entry_to_chat`, and
  `_format_capture_summary` were filed under `bot/` by history; they are now
  `memory/vector_refresh.py`, `chat/entry_demotion.py`, and
  `chat/capture_summary.py`. The private names survive as aliases where a test
  rebinds them as a seam.

Four tests were encoding the defect rather than catching it. They exercised the
**web** chat endpoint while stubbing `thoughtpins.bot.commands.get_llm_client`,
and they passed only because the web path was routed through the Telegram
module. They now stub `chat/reply.py`, where the call actually happens — a seam
that would have failed loudly the moment the layering was wrong.

Exceptions are down from ten to one, and `bot/commands.py`'s line budget is
tightened from 542 to its new size rather than left slack.

Still open: `generate_conversation_reply` takes `telegram_message_id`, and the
web path passes a web message id to it. **Measured 2026-08-09, and it is larger
than first recorded.** The estimate said it reached `remember_user_chat_message`
and its callers. It actually reaches the persisted schema: `telegram_message_id`
is a column on `raw_entries` (`db.py`), is written into
`migrations/frozen_initial_schema.py`, and is threaded through
`ingestion/pipeline.py`, `ingestion/service.py`, `memory/corrections.py` and
`startup_recovery.py`. Renaming only the parameters would leave them disagreeing
with the column they write, which is worse than the current honest mismatch, and
renaming the column means an Alembic migration against live production data to
fix a name. Not attempted, and not recommended before there is a migration
already going out for another reason.

## Closed In The 2026-08-09 Graph Contract Pass

The README said external graph backends stay behind a flag "until deletion and
recall contracts are proven." Reading the code to write those contracts found
that the wiring was asymmetric in the worst possible direction.

**Only the direction that stores data worked.** `add_episode_to_graph_backend`
is called from `ingestion/pipeline.py` and `library.py`, so with the flag on,
user content is written to the graph backend on every ingest. Retrieval never
used the abstraction at all — `memory/search.py` calls `graph_search_hits`
directly — and **nothing anywhere called `delete_user`**. The hook existed on
the protocol, `data_lifecycle.delete_user_data` never invoked it, and
`GraphitiBackend.delete_user` returned `False` by design. So the flag turned on
a write path with no delete path.

Three defects, each fixed and each pinned by a test that fails without the fix:

- **Account deletion never asked the graph backend anything.** It now does, and
  fails closed the way the vector store already did: a backend that cannot
  confirm removal raises `DataDeletionUnavailable` and the account is not
  deleted. `internal_sql` confirms immediately because its rows are deleted by
  the cascades in that same function, so the default path is unchanged.
- **The shadow backend reported the primary's success as the whole truth.**
  `ShadowGraphBackend.delete_user` returned the primary's result and swallowed
  the shadow's, including exceptions. A shadow that failed to delete read as a
  successful deletion. It now succeeds only if both halves do.
- **The shadow backend served results it had not earned.**
  `ShadowGraphBackend.search` concatenated shadow hits into what the caller got,
  so an unproven backend could answer a user — most easily when the primary
  returned little, which is exactly when its answers would carry the most
  weight. The shadow is still queried, so its cost and failures surface, but its
  hits are discarded.

`GraphitiBackend.delete_user` now distinguishes two cases it previously merged.
Uninitialised, it refused every `add_episode`, holds nothing, and reports
success because deleting nothing is honest. Configured, it holds episodes it
cannot be proven to remove, and says so. Writing a real deletion against an
untested driver API would have been the same "assert it without running it"
pattern the surface pass was about, so it is not attempted here.

What this does **not** do is prove Graphiti. graphiti-core is not installed and
no graph server is reachable, so the contracts are enforced against fakes. That
is deliberate: the guarantee belongs to the abstraction, so any future driver
inherits a failing test before its data escapes. The flag stays shut, and
`graph_backend_problems` still refuses both Graphiti and shadow mode in
production — now with a test asserting it.

## Closed In The 2026-08-09 Dependency And Gate Pass

Three vulnerable dependencies, and a release gate that could not have told you
about two of them.

`cryptography` 49.0.0 (PYSEC-2026-3552), `h2` 4.3.0 (CVE-2026-71554), and
`nanoid` below 3.3.17 are on their fixed versions. The SBOM step was failing
only because it runs the dependency audit and stops when that fails, so two of
the four red gates were one problem wearing two hats.

**The audit had a blind spot the size of the project.**
`requirements-prod.lock` is exported with `--no-dev --extra workers`: 78 of 205
resolved packages. The gate audited that file and reported no known
vulnerabilities while `pypdf` 6.14.2 sat in the `telegram` extra with a
published advisory, imported at runtime by `media/extraction.py`. Self-hosting
instructions tell people to install these extras, so the unaudited 127 packages
are not hypothetical. GitHub Dependabot found it within minutes of being
enabled, because it reads `uv.lock`, which covers everything.
`scripts/check_optional_extra_dependencies.py` now audits the full resolved
graph, and the release gate runs it beside the production audit.

**Two gates were failing for reasons that described the developer's laptop.**
Production config validation tripped on `VOICE_ARCHIVE_ENABLED`, which a machine
set up per `founder/README.md` turns on and whose path is not a durable mount.
Production ships it off and the durability rule has its own test, so the
synthetic production environment now pins the shipped shape.

**And the pytest step had been red since the commit that added the test it could
not pass.** Its environment pinned `LIBRARY_EXTRACT_GRAPH` false, which matched
the shipped default until `c077ec6` changed the default to true and added a test
asserting it. The override survived, so that test passed under a plain `pytest`
run and could never pass under the release gate. Its timeout was also 480s
against a suite measured at 429s, 482s, 559s and 580s, so three runs in four
would have failed on the clock instead. Both fixed; the gate now passes end to
end.

The pattern worth keeping: every one of these was invisible because something
downstream of the check was reporting on a narrower world than the one being
shipped — 78 packages instead of 205, a synthetic environment leaking a real
one, an override outliving the default it mirrored.

## Closed In The 2026-08-15 Context Cost Pass

`MEMORY_ARCHITECTURE_REVIEW.md` says a large window is "not a reason to resend a
lifetime of data on every turn." The code was doing the database half of exactly
that, and the reason was not the one that looked obvious.

**The obvious-looking defect was real but minor.**
`build_smart_memory_context_package` built the entire journal on every message
and then discarded it whenever it exceeded the inline threshold — the sliced
branch rebuilds from search results and never reads it. That is now a bounded
builder that stops as soon as the result is known not to fit. Measured against a
344,625-character corpus, it saved **14% of the time and 0–1% of the queries at
every threshold tried**. Recorded plainly because the first write-up of this
change claimed it would stop per-message cost growing with journal size, and it
does not: sections are materialised whole, so the early exit only skips later
sections, and the expensive ones run first.

**Measuring instead of assuming found the real cost.** Every rendered memory
line reads `subject_entity`, `object_entity` and `raw_entry`, all lazy, so
context assembly spent one query per memory. Events were worse: one query for
the place, one for the participants, and one per participant to resolve the
entity through a tenant-scoped lookup. On a fixture of 400 memories and 60
events with 150 participants:

| | queries | time | output sha256 |
| --- | ---: | ---: | --- |
| before | 622 | 254 ms | `85f85507c2f74513` |
| after | 133 | 92 ms | `85f85507c2f74513` |

Identical output, 4.7x fewer queries. The participant entities are batched per
event rather than resolved through the relationship, because the relationship
would return an entity belonging to another tenant where the scoped query drops
it — a batch that quietly widened a tenant boundary would be a bad trade for
speed.

`tests/test_context_query_cost.py` pins the shape rather than the text, since
this class of defect changes nothing a reader can see. Each test grows one
dimension and holds the others fixed, so a regression names the relationship
that caused it. `tests/test_full_context_bounded.py` pins the bounded builder
against the exact predicate it replaced, at both sides of the boundary.

**Telegram no longer answers on the event loop.** `handle_conversation` is a
coroutine, but its work — tenant lookup, retrieval, context assembly, model call
— is synchronous and takes seconds, and it ran inline. The bot could not answer
anyone else, or even send a typing action, until the model returned. It now runs
in a worker thread, with the session opened and closed on that thread.
`tests/test_telegram_event_loop.py` asserts both halves: the model call happens
off the loop thread, and the loop makes progress while a turn is in flight. The
second test was rewritten after the first version passed against the old inline
code — it sampled the tick count after the turn, and a frozen loop catches up
the moment it is released.

**A ratchet was raised rather than gamed.** `bot/commands.py` went from 455 to
467 lines, and the gate refused it with "extract behavior before adding more."
The extractable block is the conversation cache and its helpers, but seven test
seams and four evaluation scripts monkeypatch `commands._cache_path` and
`commands.CONVERSATION_CACHE`; moving them would leave those patches binding a
name nothing reads, which fails silently rather than loudly. The alternative was
trimming a comment until the number fit, which satisfies the gate without
satisfying its purpose. The budget is raised to 467 with the growth recorded
here instead: twelve lines that moved a turn's blocking work into a worker
thread. Re-tightening it is a real task, and it needs a seam that does not live
on the transport module.

Still open: events cost a fixed couple of queries each, so context assembly is
still linear in event count. Batching participants across events needs a
deterministic order, and the current per-event query has none — under
PostgreSQL that makes the joined participant text order-unstable today, which is
worth fixing on its own terms rather than as a side effect of a speed change.

## Closed In The 2026-08-16 Provider And Metering Pass

Moving to an open-model provider needed no client work: the LLM client is a
stock OpenAI SDK against a configurable `base_url`, so Fireworks and Together
are four environment values each. `.env.example` now documents both, with the
distinction that actually matters between them recorded next to the setting:
Fireworks keeps zero retention on by default for open models, Together makes it
opt-in, so a forgotten setting fails safe on one and retains on the other.

**The spend cap did not hold, and the reason was the price map.**
`usage._price_for` falls back to `LLM_DEFAULT_*` for an unmapped runtime — a
comment described this as safe because it is not zero. It is not safe. The cap
in `ensure_budget_available` is computed from the same number, so real spend
runs past the limit by whatever multiple the guess was wrong by. A frontier
open model at $3/$15 metered against the $0.30/$1.20 default overshoots roughly
tenfold: the budget reports headroom while the balance drains. Production now
refuses to start when any configured runtime is unpriced, and the runtime logs
once per unpriced model rather than silently absorbing it.

Two things surfaced while checking the work, both about the checks rather than
the code:

- **The first version of the tests passed with the guard unwired.** Every
  assertion called `_validate_llm_pricing_production` directly, so deleting the
  single line that invoked it from `validate_startup` changed nothing. There is
  now a test that drives real startup validation and asserts the problem
  surfaces there.
- **Validating the configured name was not enough.** The client requests
  `normalize_llm_model_name(...)`, which strips a `[variant]` suffix, so pricing
  the display label would validate cleanly and still meter at the default. The
  check now normalises first.

Residual, and stated rather than papered over: usage is recorded against the
name the provider echoes in its response, falling back to the requested one. An
echoed name cannot be known before a call, so startup validation closes the
deterministic half only; where the echo differs, the runtime warning is the
remaining signal. Closing that properly means reconciling echoed names against
the price map after the fact, which is a metering feature rather than a guard.

**This time the size gate was obeyed rather than raised.** The new check pushed
`config.py` to 723 lines against the default limit of 700. Yesterday a ratchet
was raised for `bot/commands.py` because the extractable block was pinned by
seven test seams; here nothing pinned anything, and the file already contained
`graph_backend_problems` as a module-level rule taking the values it judges.
Validation policy now lives in `config_validation.py` alongside it, and
`config.py` is 682 lines. The rule these two decisions share is that the budget
is a prompt to look for an extraction, not a number to satisfy: when one exists
it gets taken, and when it does not the growth gets recorded with its reason.

A side benefit worth noting, since it argues for the shape: the extracted
function takes the runtimes it judges as an argument, so its tests pass models
directly instead of monkeypatching three class attributes on `Config`.

## Closed In The 2026-08-19 CI Integrity Pass

**CI had been red for three days, and the cause was the previous pass.** The
last green run was 2026-08-15; the price-map guard landed 2026-08-16 and every
run since failed on "Production configuration smoke". The guard was correct. The
mistake was that the synthetic production environment it needed existed in two
places — `release_check._production_check_env` and an inline `env:` block in the
workflow — and only the first was updated. Every open Dependabot pull request
inherited the failure, so eleven dependency updates sat unmergeable.

The two lists had already drifted by **twenty-six keys** before this. That drift
was survivable only because nothing had required a new key in a while; the guard
did not create the problem, it collected on it. There is one definition now, in
`scripts/production_smoke_env.py`, used by the local gate and by
`scripts/check_production_config_shape.py`, which is what the workflow runs.

**The same class of mistake was already sitting there a second time.**
`check_optional_extra_dependencies.py` was added on 2026-08-16 after Dependabot
found an advisory in the 127 packages outside the production lock — and it was
wired into the local gate only. CI audited `requirements-prod.lock` and reported
clean on a subset, which is the exact blind spot that check exists to close. It
now runs in CI.

Both were the same error: adding a check to the runner in front of you and not
to the one that guards the repository. `tests/test_ci_runs_the_security_gates.py`
pins the checks that must run in CI by name, with the reason each one matters.
The list is deliberately not derived from what the local gate runs — deriving it
would accept the current state as correct, which is the thing in question.

Three silently swallowed exceptions were also closed. The clearest: a user who
selects the mirror personality, derived from their own writing, falls back to
the default profile when that file cannot be read — correct behaviour, but the
handler was `except Exception: pass`, so there was no way to tell it had
happened. It now narrows to the errors that reading a JSON file can raise and
logs the exception type, never the contents. Two `chmod(0o600)` failures on a
stored recording and a staged vault file were also silent; the write has already
succeeded in both cases so failing would be worse, but a file that kept the
directory's default permissions instead of owner-only is worth saying out loud.

## Closed Or Controlled Items

- Native UI is feature-sliced: SwiftUI separates the review shell, screens,
  model, providers, and brand components; Compose separates app composition,
  authentication/consent, navigation, feature screens, account, state, theme,
  reusable components, and the view model. Both consume dedicated core clients.
- Static analysis explicitly targets every production and operational Python
  module, checks typed and untyped function bodies, and reports unreachable
  code, redundant casts, implicit optionals, strict-equality issues, and stale
  suppressions. Third-party implementation internals are skipped. Ruff enforces
  canonical formatting, all Pyflakes findings, import order, and bugbear
  correctness rules across the public tree in both CI and the local release gate.
- The Python maintainability gate scans every production and release function,
  rejects cyclomatic complexity above 30 without legacy exceptions, validates
  UTF-8 source, and runs a high-confidence dead-code check. The current full
  scan covers 2,365 functions with mean complexity below 4.7.
- `uv.lock` resolves every optional Python dependency graph;
  `requirements-prod.lock` is a hash-locked worker/runtime projection consumed
  by the non-root container. A release gate proves both artifacts are current.
- Apache-2.0 is declared in the package metadata and standard project license.
  The owner must still confirm that legal choice before publication.
- Runtime secrets and local data are ignored and scanned out of public exports.
- Local Qdrant remains a founder/development convenience only. Production
  validation requires an authenticated shared Qdrant service and live probe;
  API and worker containers no longer contend over a shared SQLite-backed
  vector directory. Account deletion also fails closed if point deletion
  cannot be confirmed.
- Founder-only integration state is isolated from public product code.
- Database changes are versioned through Alembic.
- PostgreSQL tenant isolation has both application scoping and RLS verification
  paths using a non-owner application role.
- Refresh sessions use atomic compare-and-set consumption, with a forced-race
  test proving that simultaneous rotation has exactly one winner.
- Derived vector candidates are tenant-filtered before retrieval and deletion
  is implemented for every supported local backend. External graph adapters
  remain evaluation-only because their tenant deletion contract is not yet
  verified; production validation rejects their promotion.
- Sanitized exports use an allowlisted tree and exclude runtime state, secrets,
  private founder state, and generated package metadata such as `*.egg-info`.
- Account export/deletion, request IDs, error envelopes, rate limiting, async
  work, health checks, and maintenance behavior have release-gate coverage.

## September 2026 capacity and evidence review

The API's event-loop isolation is covered by held-dependency tests. Worker
admission now also accounts for nested SQL sessions: a finite PostgreSQL pool
caps shared AnyIO workers at half its connection capacity, never increasing a
previously lower worker limit. The actual app lifespan is tested against a
four-connection pool with held outer transactions, nested usage transactions,
one background connection, queued cancellation and responsive health. Removing
the limit makes that regression fail with connection-pool exhaustion. See
`tests/test_api_worker_budget.py` and the operational limits in
[`RUNNING.md`](../operations/RUNNING.md).

Idempotency hashing and reservation share one worker call. Both ordinary and
streaming response contracts are tested; completed responses still replay
without repeating the mutation. Lifecycle extraction also shrank `api.py` to
334 lines and tightened its architecture ratchet accordingly.

The following debt remains explicit:

- **Typing:** CI and release checks now additionally use `--strict` and normal
  import following for the three request-runtime modules. A repository-wide
  normal-import probe exposes legacy SQLAlchemy `Column` instance annotations
  and test-double typing gaps. Retain the existing global gate while migrating
  those boundaries; do not blanket-ignore diagnostics to claim full strictness.
- **Retrieval concurrency:** collectors share a session and mutable candidate
  map. Parallelizing them requires separate transactions/maps, tenant context,
  deterministic merging, resource admission and a measured latency benefit.
  Sequential execution is deliberate until that change earns its complexity.
- **Exception boundaries:** retain best-effort provider/shutdown handling where
  it has a defined contract. SQL failures now abort retrieval and provider
  channel warnings exclude exception payloads. The number of broad catches
  alone does not establish safety; further audit must examine what each one hides.
- **Architecture evidence:** the frozen study does not establish that the
  serving ranking heuristic beats simple fusion. A full-channel comparison and
  end-to-end answer evaluation remain prerequisites for that claim. No scoring
  weights or benchmark outcomes changed in this reliability work.
- **Product evidence and scope:** prioritize observed tasks with consenting web
  users and their failure/completion rates. More client surfaces or test counts
  cannot establish adoption, usability or an overall product grade. Production
  capacity still requires the deployed PostgreSQL/Redis topology and background
  writers; the local pool test and loopback load rehearsal do not establish it.

## December 2026 final review (v1.1.0)

Before the final release the code was reviewed end to end for data loss,
privacy, security, abuse by one account, and long-term operation. What was
fixed is in [`CHANGELOG.md`](../../CHANGELOG.md), each with a regression test.
These were found and deliberately left, because each fix is larger or riskier
than a final release should carry:

- **Time zones.** Dates come from the server-wide `LOCAL_TIMEZONE`
  (`America/New_York` by default). The account time-zone setting is stored but
  not used, so a note written early in the morning in Tokyo is dated the day
  before. A fix touches every date the app derives, including dates already
  stored.
- **Keyword search across alphabets.** Accents fold (José matches Jose), but
  Chinese, Japanese, Korean and other non-Latin text produce no keyword terms,
  so such journals rely on meaning-based search alone.
- **Content-Security-Policy.** The web app keeps its session tokens in
  `localStorage` and sends no CSP. No injection path was found (all user and
  model text renders as text), but a policy would limit the damage of a future
  one. It needs every browser suite run with the policy enforced.
- **`PRIVATE_ALLOW_LLM` on.** With private recall allowed, names and facts from
  private entries reach answer context, earlier replies that used private
  memories are replayed, the browse and report screens ignore the flag, and
  derived text is not encrypted. Production keeps the setting off, and
  [`RUNNING.md`](../operations/RUNNING.md) says why.
- **Row-level security is not forced on 20 of the 26 tenant tables.** It still
  applies, because the app's database role owns no table; in production that
  role is not a superuser and cannot bypass row security (checked December
  2026). Forcing it everywhere needs a migration.
- **Shared AI budget.** Spend is capped per account and in total, and
  registration is open, so many new accounts could use up the month's shared
  budget. AI features would then pause until the month turns; the cost stays
  capped.
- **Sign-in hardening.** Reuse of an old refresh token is refused but not
  treated as theft, the Google sign-in nonce is optional, and sign-in timing and
  registration replies reveal whether an address has an account.
- **Edge limits.** There is no per-account limit on concurrent requests, and
  flood protection beyond the per-account rate limits belongs at the proxy. The
  URL fetcher checks an address before the HTTP client resolves it again; ports
  are limited to 80 and 443. The client address is the last entry of
  `X-Forwarded-For`, which is right for one trusted proxy (Railway's edge); a
  read-only check of recent sessions on 10 December 2026 found ordinary client
  addresses, none from a CDN. Putting a CDN in front of the API would need a
  trusted-hop setting.
- **Remaining cost.** Events in the context's navigation map still cost about
  two queries each, and the report path builds its context twice.

## Review Cadence

Review this register before each minor release and after any security incident,
data migration, store rejection, or major feature slice. Closing an item
requires executable evidence, not only a documentation update.
