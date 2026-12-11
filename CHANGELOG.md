# Changelog

All notable changes to Thought Pins are documented here. The format follows
Keep a Changelog, and the project uses semantic versioning for public releases.

## [Unreleased]

Nothing yet.

## [1.1.0] - 2026-12-11

The final release: fixes from an end-to-end review of the code, and
documentation changes, mostly to the README. No new product features; the API
gains an optional paging parameter, a sign-in response field and a readiness
endpoint, all backwards compatible, which is why this is a minor version. Code fixes come with
regression tests; [the review log](docs/release/V1_1_0_REVIEW_LOG.md) records each fix,
where it lives and the test that covers it.

### Fixed: saved data

- **A journal note could be discarded while the app said "saved".** Saves from
  the journal, the quick composer, offline sync and Chat were classified again
  on the worker, and keyword rules dropped ordinary notes that read like a
  question, a report request or a correction ("Monthly budget meeting went
  well"). Journal saves are now always stored, and the report rule matches whole
  words. A read-only check of production on 10 December 2026 found no note lost
  this way.
- **A correction hid unrelated memories.** "Actually it was Tuesday, not Monday"
  could hide the five newest memories that mention Monday. A correction now
  hides only a memory that holds the wrong value as a whole word and matches its
  context, and otherwise hides nothing. Deleting or undoing a correction brings
  back what it hid.
- **Two people with the same first name were merged** ("Sam Patel" into "Sam
  Lee"), common first names were stored as places or organisations ("Barbara",
  "Vincent"), and words inside other words linked memories to people ("will",
  "supermarket").
- **A saved article became the user's own expenses and to-dos.** Its memories
  are now marked as the document's, and first-person text is read as the
  author's.
- **Deleting an entry left data behind:** the facts it added to people and
  places, and its uploaded original.
- **Reaching the monthly AI budget failed entries for good.** They now wait and
  resume when the budget resets. An entry left "Processing" by a stopped worker
  is resumed instead of reported as a duplicate.
- **In production, notes saved from Chat were not linked to their
  conversation**, so editing a turn or "undo" could not find them, and undo
  failed on a foreign key.
- Model output with empty fields no longer fails an entry after it was paid for,
  and "$1,200" is no longer read as $1.

### Fixed: search

- **Ranking a chat question took seconds to tens of seconds of CPU** for an
  account with a few hundred memories. The reranker now updates each
  candidate's similarity incrementally: the same results, about 40 times faster
  (500 candidates: 19 s to 0.4 s). Chat also builds its context once instead of
  twice, with grouped counts instead of seven queries per person or place.
- Accented names match their plain spelling (José and Jose); other alphabets
  are unchanged.
- Fewer false matches: "Tom" no longer matches "Tomorrow", a person lookup for
  "Al" no longer returns Natalie, `_` and `%` are matched literally, and an
  entity's type no longer counts as its name.
- When the vector store cannot be reached at start-up, search uses its other
  channels at once for the next minute instead of each request waiting on it,
  and a failed embedding call is retried later instead of storing a placeholder
  vector.
- When the AI model provider is down, a question is answered from saved
  memories instead of failing.

### Fixed: privacy and security

- **An account could be taken over by registering its address first.**
  Registration does not prove the inbox. The first sign-in that does (Google, or
  an emailed link or code) now removes a password nobody proved and ends its
  sessions. Someone who registered with a password and then signs in that way
  for the first time is signed out elsewhere; the app tells them, and they can
  set a new password from Sign-in methods with an emailed code.
- **Web chat history could cross accounts.** Every web conversation shared one
  in-memory cache key; a reply now uses only its own conversation's history.
- **Request metrics showed every account's request paths to any signed-in
  user.** They are now for the operator and keyed by route, not by raw path, and
  system status shows people only states.
- **Private entries:** search left out private entries' memories but not their
  relationship facts; it now leaves out both. An entry resumed after a crash
  now meets the private check, and the Telegram commands that could show or re-save a private entry no
  longer do.
- People no longer see raw error text from failed jobs, imports or deletions.
- Smaller items: sign-in codes and links are checked atomically against reuse,
  session IP addresses come from the proxy, a malformed credential header gets
  401 instead of 500, a NUL byte in a request is a 400 instead of a 500 with an
  error report, 422 errors no longer echo the submitted input, API
  responses are not cached by the browser, an unused graph page that did not
  escape names is removed, crash reports redact names in URLs, and production
  refuses the example files' placeholder secrets.
- Files and links: a Substack feed is fetched through the same checked,
  size-capped reader as other pages; links to an original keep only web
  addresses; a downloaded vault export is not kept on the server; asset paths
  cannot leave the site's assets folder; the status count covers only the
  caller's own export files; and the Telegram export file is deleted once
  sent.

### Fixed: one account could slow the service for everyone

- Patterns whose time grew with the square of a note's length could hold an
  import or export for hours. They are now linear.
- Fetching a saved URL has a 30-second total deadline, and URL saves share the
  upload rate limit.
- The request size limit counts the bytes that arrive, so a body sent without a
  length can no longer exceed it.
- Vault imports: the direct route holds at most 64 MB of notes, an account has
  one import being processed at a time (a new upload replaces an unfinished
  one), large uploads wait out the rate limit instead of failing, failed imports
  delete their staged data, and an import that keeps failing stops being
  retried.
- Photo text recognition reads a downscaled copy and shares the PDF reader's
  limit, uploaded originals are capped at 100 MB per account, and transcription
  is billed by the length the provider reports.
- Rate limits count per route, so a different id in a path no longer starts a
  fresh allowance. The readiness check, which reaches every dependency, has a
  public allowance too; an IPv6 client is counted by its network, not by each
  of its addresses; reading the journal list is no longer counted as an upload;
  and a shared deployment no longer writes a file per report request.
- An hourly cleanup removes expired sign-in links, replay records, old sessions
  and abandoned uploads, and clears a job's copy of an entry's text a week after
  the entry was saved (the entry keeps the text; the account export's job rows
  no longer repeat it).

### Fixed: web app

- After a reload, Chat showed the oldest 100 messages instead of the newest.
- A retried save looked like a new note to the server; it now keeps its first
  message id, so it is not stored twice.
- Deleting an entry asks first.
- A brief network error no longer shows the AI consent screen to someone who
  already agreed.
- Long imports and offline sync continue after the session renews, and a second
  tab no longer signs the first one out.
- Smaller fixes to Chat labels, upload bubbles, the message editor, account
  export, search and links. After a delete confirmation, keyboard focus returns
  to the list instead of the top of the page. The Android client signs out when
  its session is refused, as the other clients do.

### Fixed: long-term operation

- **CI would have failed on its own from 18 March 2027**, when the store-policy
  review dates turned 120 days old, and every deploy needs a green CI run. The
  age is now a warning, and fails only a store-release run.
- Railway's deploy health check covers only what the API needs (the database
  and Redis), so a stopped worker or a suspended vector store no longer blocks
  shipping a fix. The API waits for a slow database at start-up, and the worker
  starts while Redis is still coming back, instead of using up the ten restarts
  the Railway configuration allows.
- CI's Linux jobs run on a pinned runner image. The bundled encoder and fonts now
  carry their licence notices. The operations guides describe the migration path, backups,
  monitoring and yearly upkeep as they are.

### Changed

- **A new README demo, 48 seconds on the live service** with a fictional demo
  account that was deleted afterwards. The video shows:
  - a note written in the journal and a note told to Chat, both saved;
  - a question asked from the journal page, answered from several notes. The
    answer uses a deadline that a later note moved, and a date it worked out
    from the party day;
  - a question in Chat that brings in details from other notes;
  - the people cards built from the notes.

  Five notes were saved beforehand through the same journal and Chat screens.
  Step captions, added for the demo, explain each step. The waits while notes
  are processed and answers are written are cut. It replaces the demo added
  after v1.0.3, which imported a journal.
- **Results at a glance.** The README now opens its evidence with the published
  retrieval results as a chart. It names the system that produced them, says
  what supports them, and says what they do not show.
- **A new retrieval diagram** covering both saving a note and answering a
  question, with dark and light versions that follow the viewer's theme. It
  shows the reciprocal rank fusion formula as the code computes it.
- The README describes the evidence budget in characters, not tokens.

## [1.0.3] - 2026-12-08

A display fix in the web app. No new features.

### Fixed

- **Times loaded from the server show in the viewer's time zone.** The API
  sends UTC timestamps without an offset, and the web app read them as local
  time. After a reload, chat messages, entry dates and job times moved by the
  viewer's offset: a message sent at 11:12 PM in New York showed as 4:12 AM,
  under the next day. The web app now reads them as UTC. The API and the
  native clients are unchanged.

### Changed

- The README demo is re-recorded on the fixed build with a new fictional
  account. It shows both ways to save a note (typed into Chat, and written
  as a journal entry) before the question that uses them.

## [1.0.2] - 2026-12-08

A fix for long-term operation. No new features.

### Fixed

- **The worker keeps the vector store's cluster in use.** Qdrant Cloud
  suspends a free cluster after a week without use and later deletes it. A
  repair run reached the cluster only when it had memories to check: the
  15-minute runs look back 72 hours, so they usually found none, and once no
  memories were stored the daily full pass found none either. The only other
  regular use was the GitHub heartbeat, which GitHub turns off after 60 days
  without repository activity. Every repair run now reads the cluster (the
  collection, and one point lookup, with no embedding call), so it stays in
  use for as long as the worker runs. Each run's log line reports
  `index_read`.

## [1.0.1] - 2026-12-08

Fixes from an independent review of v1.0.0. No new features.

### Fixed

- **A provider outage no longer strands a saved entry.** When extraction hit
  a temporary provider failure, the entry was saved and queued but its job was
  marked completed, so nothing retried it, and a second delivery met the saved
  text as a duplicate. The job now retries (three attempts, then a visible
  dead letter under Processing activity), and each retry resumes the same
  saved entry. An explicit retry of a failed entry re-extracts it, and startup
  recovery resumes failed entries instead of storing a second copy.
- **Deleting a single entry works for entries saved in the background.** Jobs
  and chat messages referenced the entry without a cascade, so deleting any
  entry a job had saved (every entry saved on the hosted service) failed with
  a server error. Deletion now detaches them, clears the job's copy of the
  text, and closes any job still waiting, so a retry cannot bring the entry
  back.
- **Two tabs saving offline drafts at once keep both.** Each save read and
  rewrote the whole encrypted queue, so one of two simultaneous saves was
  lost after both said "Saved locally". Writes now take turns across tabs,
  only a writer creates the key, and an unreadable queue refuses a new draft
  instead of being replaced.
- An idle capture screen enables "Sync queued" when an interrupted draft
  becomes retryable, and a profile answered after a sign-out or account switch
  no longer labels the next account's drafts.

### Changed

- The operations guide covers pricing a new model in `LLM_PRICING_JSON`
  before switching to it, the separate voice key, how the index is rebuilt,
  reactivating a suspended Qdrant cluster, Qdrant's free-tier idle policy,
  unpinned OCR system packages, and an external uptime check.
- README, the security page and SECURITY.md: Chat answers are described
  without implying inline citations; the hosted service is not described as
  having backups; SECURITY.md states the v1.0.x support policy.

## [1.0.0] - 2026-12-08

The finished state of the project, deployed at thoughtpins.com. Everything
since 0.2.0 is below. In short:
- a pinned, offline local encoder;
- a published retrieval study that replays without an API key, and the
  corrections to how retrieval is measured;
- account deletion that reaches every store;
- offline drafts scoped to their owner;
- public pages that say what the service does;
- a guide to running it unattended.

### Added

- A 45-second demo recorded on the live service with a fictional account
  that was then deleted (`docs/assets/demo/`), shown at the top of the README
  with a project-status section: what runs, what is measured, and what is
  not established.
- `docs/operations/LONG_TERM_OPERATION.md`: what stays fixed in a deployment
  left running without code changes, what can change on its own (a retired
  model, a removed vector cluster, a lapsed key, plan or domain), how each
  shows up, and the setting that fixes it.
- A per-case ranking digest. `scripts/ranking_fingerprint.py --cases-output`
  writes each rerank's order, and `--compare BASE HEAD` names the reranks
  that changed between two runs, with where each first differs. A changed
  fingerprint now says which cases moved, not only that something did.
- A plain page, [How your data is handled](docs/DATA_HANDLING.md), linked from
  the README. It covers where data is kept, what leaves the service and when
  (from the hosted service's settings), private entries, export, deletion and
  what deletion does not reach, self-hosting, and five known gaps stated as
  gaps.
- Scanned PDF pages are read with the local OCR engine. Only pages with almost
  no embedded text that draw a page-sized image are read, so embedded text is
  never replaced. Text extraction, decoding and OCR share a 40-second budget,
  OCR reads at most 20 pages per upload and runs for at most two uploads at
  once (others are told it is busy), and every page not read is reported with
  its reason. Images are found by a bounded, cycle-safe walk of what each page
  draws; JPEG and JPEG 2000 scans are sized from their own headers before
  decoding; OCR output that holds no words is discarded. Pages are read upright
  whether turned by `/Rotate` or by the drawing matrix itself; pages stored as
  strips or tiles are reassembled and read whole, and layered (masked) pages
  that cannot be reassembled are reported as partly read. JBIG2 and JPEG 2000
  decoding runs in a subprocess under the remaining budget as a hard timeout,
  with none of the server's secrets in its environment; pypdf's own JBIG2 path,
  which has none, is never used. A compression filter in front of JBIG2 is
  undone first, and a filter chain hiding a codec is refused. A bilevel page
  decoded with reversed polarity is inverted before OCR, judged on the whole
  page. A malformed `/Rotate` is read as none, as viewers do, and a page that
  cannot be planned fails alone instead of ending the upload. Other encodings
  are decoded at the size the pixel limit checked: an image's soft mask is
  never decoded, LZW and ASCII85 data is read as samples rather than as an
  embedded PNG or TIFF of any size, and CCITT data must be as wide as its
  image. A page drawing more images than the walk takes is reported as partly
  read, and a page whose text cannot be extracted no longer discards the text
  of every other page.
  The image installs `jbig2dec` for JBIG2 scans, and the image build proves
  Tesseract reads generated scanned pages: plain, turned upright by the drawing
  matrix, JPEG 2000, and JBIG2 decoded by the installed `jbig2dec`.
- The Android file picker offers Word and PowerPoint files, matching the web
  app; iOS already accepted any file.
- Word (`.docx`) and PowerPoint (`.pptx`) uploads. Paragraphs, tables,
  footnotes and endnotes are read from Word files; slides are read in
  presentation order with speaker notes and labelled by number. Tracked
  deletions, field codes and duplicate fallback renderings are excluded.
  Parsing uses only the standard library, refuses DTDs at the parser, never
  follows external relationships, and is bounded by entry count, part size,
  total bytes, slide count and text length. Password-protected and legacy
  `.doc`/`.ppt` files are identified as such rather than failing generically.
- Deployment provenance. `/health` reports the commit the API was built from,
  and `/ready` reports the API's and the worker's. The worker publishes its
  revision beside its heartbeat, and Sentry events carry it as the release.
- `scripts/deploy_railway.py`, which deploys one commit from `origin/main` with
  a green `ci.yml` run, refuses when migrations were added since the deployed
  builds, uploads a `git archive` export instead of a working tree, and waits
  until each service reports the new revision. Production had been running
  builds 14 and 18 commits behind `main` with no record of which.
- An independent accuracy audit of the frozen September retrieval backtest,
  with separate metric/statistical code, hand-worked tests, raw-data mapping
  verification and clearer README comparisons against tuned BM25 and prior GLM.
  Reported scores and frozen artifacts are unchanged.
- A public, offline-replayable September retrieval study with numeric features,
  fitted weights, source-ID judgments, predictions, paired statistics and
  experimental ranking tests. The report distinguishes the supported
  model-assisted LongMemEval gain over tuned BM25 from inconclusive local and
  prior-model comparisons. No serving ranker or deployment change.
- The closed-beta invite gate in both native apps: status and redemption in each
  mobile core, a gate screen routed after the consent step, and account deletion
  reachable from behind the gate — an account that cannot use the product yet
  can still leave it.
- Android release signing via a gitignored `keystore.properties` or environment
  variables, registered only when the material is present so an unsigned local
  release build still works. Verified end to end with a signed App Bundle.
- Public pages answer `HEAD` as well as `GET`, so uptime monitors and link
  checkers see the same 200 a browser does instead of a 405.
- A documentation link-integrity gate: every relative Markdown link in the tree
  must resolve, in CI and the release gate.

### Fixed

- Fixes from an independent engineering review of `2fd95fb`.
  - **Account deletion removes every vector the account owns.** It deleted
    vectors only by the memory ids SQL still listed. A vector left behind by
    a failed entry deletion had lost its row, so it survived account
    deletion with the memory's text in its payload, which the data page said
    could not happen. Deletion now also purges by the payload's `user_id` in
    every collection generation, and still refuses to report success when
    the store cannot be reached.
  - **A failed vault export keeps the previous complete archive.** The ZIP
    is written beside the target and swapped in only when complete.
  - **Offline drafts belong to the account that wrote them.** The web
    app kept one draft queue per browser: a later account on the same
    browser could see or send an earlier writer's unsent drafts. The queue
    is now stored under the account's id, which a token renewal does not
    change; account deletion clears it; drafts queued before this change,
    whose owner nothing records, are removed rather than shown to the next
    sign-in.
  - **An interrupted draft sync can be retried.** A reload mid-sync left
    the draft marked "submitting" with the retry button disabled. After two
    minutes it counts as interrupted and is sent again with its original
    idempotency key.
  - **A full draft queue refuses instead of dropping.** At 250 unsent drafts
    the queue silently discarded the oldest; it now keeps them all and
    leaves the new note in the editor with a message.
  - **A token renewal no longer erases the chat draft.** Renewing the same
    account's session re-ran the consent and invite checks, which unmounted
    the open screen.
  - **A refused full vector repair stays due.** The scheduler recorded the
    pass before the queue accepted it, so a broker outage at start-up
    deferred the next full pass by a day.
- The public pages now match what the hosted service does.
  - **Backups.** The privacy and account-deletion pages promised encrypted
    backups kept for up to 14 days. The hosted service keeps no database
    backups today (Railway's require a paid plan), and the server's daily
    archive held container files, not database rows, unencrypted and lost on
    every deploy. The pages say so, the data page lists it as a known gap,
    and the archive is off on shared deployments, where it only kept copies
    of users' exports that deletion could not reach.
  - **Claims that went further than the code:** a per-entry choice about AI
    processing (consent is all or nothing), a "Forgot password?" link the
    web app does not have, deleted account records (a record with no personal
    details is kept), and deleting an entry (its uploaded original stays
    until account deletion).
  - **Store wording on a web-only service:** references to a public store
    configuration, the iOS app and submitted builds now describe the hosted
    service, and the README states that the native apps are not released.
  - **Registration is open.** For a few hours on 7 December the homepage,
    README and store files said signing up needed an invite code. Production
    runs with `INVITE_ONLY=false` and `/v1/client-config` reports
    `invite_required: false`, so they now say registration is open.
  - **Providers are named,** through a link from the privacy policy and AI
    disclosure to the data page.
  - **Security reports:** SECURITY.md pointed to GitHub private reporting,
    which was switched off; it is on now, and both SECURITY.md and the
    security page give both channels.
- Follow-ups from an independent review of the ranking, measurement and
  vector-write changes.
  - **Source enrichment indexes its memories after it commits.** It wrote
    vectors inside its own transaction: under the account lock across the
    embedding call, before the memories were committed, and with no check
    afterwards. An entry deleted meanwhile could leave its text in the
    index. The job runner now hands the entry to the same indexer saves use,
    after the commit.
  - **The reindex tool embeds before it takes the account lock**, and
    releases the lock if the write fails.
  - **The social benchmark replays from the full-precision base**, as the
    rerank replay already does. Rankings, scores and reports are unchanged.
  - A Telegram undo test could pick either of two entries saved in the same
    instant; its entries now have distinct times.
- The homepage opens without a jump. Its hero takes its final size only
  after the constellation script runs, so visitors first saw a provisional
  layout that then snapped to the window. The page now holds on its
  background colour until the layout is final and fades in over 0.6
  seconds. If the script never runs, the page appears after 1.5 seconds
  anyway, and Reduce Motion skips the fade because the hero does not
  change size there.
- Fixes for issues found in the encoder-hardening reviews.
  - **Account deletion now wins over every concurrent vector write.**
    Document indexing, corrections, restored memories and the Telegram undo
    wrote vectors without the account-row lock that saves take. A write that
    landed after the account was deleted left memory text that nothing would
    ever purge. They now index the way saves do: live rows only, under the
    lock, checked again after the write.
  - **The reindex tool** takes the lock per account, and removes vectors for
    memories deleted while it ran.
  - **A local Qdrant store that fails to start** now closes its client before
    falling back to the in-memory index. That releases the storage lock for
    the next process.
  - **The browser accessibility checks** now wait until no CSS transition is
    running before axe reads colours. A colour change still in flight
    intermittently failed contrast in CI. In a reproduction with stretched
    transitions, 85 were running at the moment the old check scanned, and
    none are now.
- Retrieval measurement: two corrections and one documented limit.
  - **The public-domain evaluator leaked the answer's position.** It placed
    each target first in its candidate pool and passed that position to the
    ranker as a retrieval rank. Pools are now ranked by BM25 over the pool
    texts. On the same 300 Project Gutenberg books, Recall@1 is 0.993
    (298/300) and MRR 0.997, down from 1.000. Recall@5, Recall@10 and
    attribution retention stay at 1.000. These supersede the July figures,
    and the architecture docs say so.
  - **A rerank from recorded signals used the 4-decimal display value of
    each base score.** Near-equal bases then replayed as a tie, and the order
    could flip with input order. `ranking_signals` now keeps a full-precision
    `base_exact` for replay, and signals recorded earlier still replay from
    `base`.
  - **A known limit, left in place:** benchmark BM25 sums term scores in
    set order. The last bit of a LongMemEval base score can therefore change
    with the process's hash seed (436 of 12,493 in a 120-case probe).
    Rankings and reports do not change. The code is a pinned input of the
    published study, so it stays byte-identical, and
    `scripts/ranking_fingerprint.py` says to fix `PYTHONHASHSEED` when
    comparing score bits.
- "Continue with Google" works for everyone. The button opened Google One Tap,
  which Google and browsers skip when the visitor is not already signed in to
  Google in that browser, dismissed it recently, or blocks third-party cookies.
  For most people the button then said sign-in "could not open".
  - It now redirects to Google's own sign-in page (OpenID Connect with a
    single-use state and nonce) and returns to the app. The server is unchanged:
    it still verifies the same ID token and nonce.
  - The token is removed from the address bar at once.
  - Google's sign-in script is no longer loaded.
  - The web client needs the app's address under Authorized redirect URIs.
- An embedding-provider failure (an invalid key, or credit running out) no
  longer writes blank vectors or makes up search results.
  - Library sources, corrections and restored memories embedded through the
    vector store stored an all-zero vector when the provider failed. The repair
    sweep counted it as indexed, so it was never retried. Now nothing is
    written, and the sweep indexes those memories once the provider is back.
  - Source enrichment completes even when the provider fails, so its job is
    not retried and the graph extraction is not repeated.
  - A search whose query cannot be embedded skips the semantic channel. A
    zero query vector ranked arbitrary memories as semantic hits.
  - Production held no zero vectors when this shipped.
- Entries saved through the web and mobile apps now reach semantic search.
  Saving stopped at the database, so the vector channel only held memories
  from Telegram or a manual reindex (TD-008). After a save commits, the worker
  indexes its memories as a separate task, and an embedding failure leaves the
  entry saved. A repair sweep indexes any live memory the index is missing:
  all of them when the worker starts and once a day, and the last 72 hours
  every 15 minutes
  (`VECTOR_INDEX_ON_INGEST`, `VECTOR_REPAIR_INTERVAL_SECONDS`,
  `VECTOR_REPAIR_LOOKBACK_HOURS`). Storing a vector no longer falls back to a
  zero vector when the embedding provider fails, and deleting an entry or an
  account while it is being indexed leaves no vector behind.
- pypdf is upgraded to 6.19.0, and the dependency floor raised to match. Its
  recovery of damaged compressed PDF data now grows its output in linear time
  and caps how much input it will scan; 6.16 could hold an upload request for
  minutes on a small, damaged file.
- A damaged Word or PowerPoint file returned HTTP 500: a corrupt deflate or
  bzip2 stream raised from the decompressor, outside the handled errors. It
  now returns the unreadable-file result asking for pasted text.
- A small, highly compressible Office upload could inflate to 31 MiB of XML
  and cost the API 14 s and 277 MiB. Parts that expand more than 100:1 are
  refused before inflating, and part and package limits are 16 and 48 MiB.
- Production logs recorded entity names drawn from journal entries when an
  entity was created or its type corrected. Those lines now log an identifier
  and type. 41 further log calls printed exception text, which can quote SQL
  parameters, parser input, provider requests or file paths named after notes;
  they now log the exception type. The log-privacy gate fails on content-named
  arguments -- through slices, f-strings, `.format`, concatenation, containers
  and wrappers, including `logger.opt()` chains -- and on printed exceptions,
  except ten reviewed infrastructure messages.
- `logger.exception()` tracebacks ended with the exception's message, which a
  call-site rule cannot see. A Loguru patcher now replaces each logged
  exception with a stand-in of the same type whose message is withheld,
  rebuilt along the cause chain (and through exception groups) with the
  original frames, so every sink -- text, JSON and Sentry's Loguru handler --
  keeps types and frames without text. uvicorn's own traceback for an
  unhandled 500, which Starlette re-raises for the server to log, and Celery's
  task-failure line now pass through the same path: the standard `logging`
  tree is routed into Loguru, uvicorn no longer installs its own handlers, and
  Celery no longer replaces the root logger. From that tree only uvicorn's and
  Celery's INFO lines are kept, and nothing below INFO: httpx logs each
  request's full URL at INFO, which would have put saved article addresses and
  the Telegram bot token in the log, and uvicorn at TRACE logs each request's
  path and query string. Routed lines name the code that logged them, even
  through Sentry's wrapper, and neither the patcher nor the routing ever raises
  into the caller; if a faithful stand-in cannot be built, a generic one is
  logged instead.
- uvicorn's access log recorded every client IP address and each request's
  full path with its query string, including terms typed into library search.
  Access lines now keep method, route and status; a path segment that is not
  identifier-like is shown as `{redacted}`, and so is the name or title given
  to a people, places or library route. A test fails if a route adds a
  free-text path parameter the redaction does not cover.
- Sentry events carried stack-frame local variables and breadcrumbs, both on by
  default in sentry-sdk; on a content route the locals are the journal text.
  Both are now off, and exception messages are withheld before an event is
  sent, leaving the type, stack, route and status. One unhandled 500 reaches
  Sentry three ways -- Starlette, the handler's `logger.exception()` and
  uvicorn's re-log -- and withheld messages defeated Sentry's own
  deduplication, so a report of an exception already sent is now dropped.
- Sentry's own Loguru handlers were added with Loguru's defaults, which render
  local variable values into a logged traceback, and Sentry sent that
  rendering as the event's message: a `logger.exception()` on a content route
  could send what the person wrote. Those handlers are off; Sentry's event
  handler is added like every other sink and sends the log line alone, and a
  log event keeps only its first line. Standard-library messages routed into
  the log keep their first line too: asyncio's report of a failed task quotes
  the exception's text on the next. Those records reach Sentry once, through
  its logging integration, not again through the Loguru handler.
- Uploads held a database connection and the account's row lock while
  extracting text. Extraction now runs first, so OCR and transcription no
  longer block account deletion or hold a pooled connection.
- The Telegram bot ran document and photo extraction on its event loop, which
  a scanned PDF would have frozen for up to 40 s; both now run in a thread, and
  the shared OCR engine is built once under a lock.
- The worker heartbeat used `setex`, which redis-py 8 deprecates and warned
  about on every worker start; it now uses `set(..., ex=)`.
- `scripts/deploy_railway.py` accepted a matching revision beside a failing
  dependency. It now finishes only when `/ready` reports ready with every
  deployed service on the new revision, within `--ready-timeout`, and names
  only the checks the server itself counts as unhealthy.
- Blocking API transactions, authorization, rate limiting, and idempotency
  persistence run outside the event loop. Regression tests hold each boundary
  while an independent health request completes and verify tenant propagation.
- Web uploads report unreadable, partial, queued, and ready results instead of
  equating HTTP success with readable content. PDF extraction reports its
  100-page limit and missing text; photo OCR respects EXIF orientation.
- Voice recording now has playback, explicit save/discard, safe microphone
  cleanup, and an in-memory retry draft with a stable idempotency key.
- Source browsing supports pagination and server-side metadata search beyond
  100 items, with stale response protection. A slow save preserves newly typed
  text, and arriving chat replies do not force a reader away from older turns.
- The chat conversation is one column: the status row, transcript, date
  dividers, empty state, and composer all derive from a single measure instead
  of three that nearly agreed, and the empty state centres itself.
- A daily-ceiling test failed for the forty minutes after midnight UTC because
  it aged records across the boundary; its clock is pinned to midday.
- Edit and resend a chat turn. Rewinding a conversation discards the replies
  below it, as in any chat product; because a rewound turn may have saved a
  journal entry, retired turns are marked rather than deleted and any entries
  they wrote are reported so the interface can say what it kept.
- A private-launch invite wall with a throttled request queue and digest.
- Startup refuses voice retention on a shared deployment whose archive path is
  not durable, so consent to keep a recording cannot outlive the disk it is on.
- Public, content-minimal `/ready` and `/v1/health/ready` probes with bounded
  dependency evaluation and `503` fail-closed semantics for load balancers.
- Repeatable PostgreSQL logical dump/restore and authenticated multi-tenant
  load rehearsals, including cross-tenant probe denial, asynchronous queue
  drain, lifecycle cleanup, and deterministic JSON evidence.
- Scoped worker, Redis, PostgreSQL, and vector-service failure/recovery drills
  against the production-shaped local Compose topology.
- AES-256 private source backups with encrypted headers, a separately saved
  recovery key, outer checksum, embedded per-file manifest, and an independent
  full extraction verifier.
- Obsidian vault schema v2 with typed properties, four native Bases, a
  deterministic JSON Canvas memory map, Canvas-to-library import, and optional
  Obsidian CLI acceptance checks.
- Adjacent SHA-256 and private recovery sidecars for runtime and private source
  backups, with integrity verification before restore.
- Disposable evaluation-state isolation and a complete five-book Project
  Gutenberg retrieval regression covering duplicate import and tenant scope.
- A Mac/Xcode v1 execution checklist and signed-archive enforcement for native
  Google OAuth build identifiers.
- Durable Apple and Google OAuth account bindings with provider-subject hashing,
  encrypted Apple refresh tokens, nonce validation, and deletion-time revocation.
- Native Google sign-in wiring for Android and iOS source configuration.
- Reproducible Python dependency locks and stricter static-analysis gates.
- Social-episodic relevance scoring, provenance-aware response evidence plans,
  and claim lifecycle fields for attributed statements and corrections.
- Disposable 5,000-case contemporary social benchmark and a 300-book
  Project Gutenberg retrieval benchmark with source-header validation.
- Reproducible LongMemEval and LitBank adapters with pinned source manifests,
  license enforcement, deterministic train/validation/holdout partitions, a
  BM25 baseline, and MRR/nDCG/recall reporting.
- Python maintainability gate for UTF-8 encoding, high-confidence dead code,
  and a repository-wide cyclomatic-complexity ceiling of 30, with no
  grandfathered exceptions.

### Fixed

- Graph evidence carried a process-dependent identity, derived from Python's
  salted `hash()`. Candidate identity is now a content digest, which is what
  makes replaying an evaluation across runs meaningful.
- `memory.search` released a session only on the success path, and guarded only
  one of its eight retrieval channels against provider failure.
- The entity-resolution memo grew without bound in long-lived workers.
- LLM retries paused a constant interval, so a rate-limited provider was met
  with unchanging pressure and every worker returned to the wire together. Now
  exponential with full jitter.
- Public legal pages answered `401` when their URL carried a trailing slash,
  including the account-deletion page reached by people who cannot sign in.
- The mobile landing pages: an unswipeable card scrubber, a header that printed
  over headings, legal prose with no paragraph spacing, and touch targets
  between 23px and 41px.

### Changed

- Version 1.0.0, from 1.0.0-rc.1, in the backend, the web app, the API
  contract and the lock files. `docs/release/RELEASE_VERSIONING.md` defines
  v1.0.0 as the source, backend and web release; the native apps are not
  released.
- Dependabot opens no version-update pull requests (`open-pull-requests-limit:
  0`); GitHub security alerts still arrive.
- The ranker reads each candidate's evidence once instead of three times.
  Its lexical, phrase and proximity signals each tokenised the evidence, and
  the lexical signal recomputed the other two, so every candidate was
  tokenised three times and normalised twice. One pass now yields all three,
  and query-phrase weights are cached.
  - Rankings are unchanged. Across LongMemEval and LitBank (all partitions) and
    the 5,000-case social benchmark (5,949 reranks, 65,560 scored candidates),
    every calibrated score, ranking and report was byte-identical before and
    after, in two alternating runs each with `PYTHONHASHSEED` fixed.
  - Median rerank time fell 34.9% on LongMemEval (166.2 → 108.3 ms), 23% on
    LitBank and 17% on the social benchmark. Measured on one Windows machine.
  - `scripts/ranking_fingerprint.py` reproduces the comparison against any
    other tree.
- The Apple and Google store-policy review was redone on 2026-11-17 from the
  official pages; the July review had passed its 120-day limit.
  - Requirements now cite where the rules live today: Apple 5.1.1(i) for
    retention and deletion, 2.5.19 for hidden features (formerly 2.3.1), and
    1.2 as updated in October to cover AI content creation apps. Google's in-app
    reporting rule for AI output is at answer 13985936, now a tracked source.
  - Google's user-data policy now explicitly covers third-party AI
    integrations; the data-safety inventory records that location is never
    inferred from IP addresses.
  - New store-console steps for submission are listed: Apple's social-media
    age-rating questions, Apple 2.3.14 creative assets, and Google Play's
    trader status and content rating.
- Scanned PDFs are read with OCR by a background worker job, not during the
  upload (`PDF_OCR_IN_WORKER`, required outside local development).
  - The upload request reads embedded text only, and stops at the first page
    that needs OCR. A library upload is saved as a pending source with its
    document id, so the web, iOS and Android apps all show it as saved. The
    web app says its scanned pages are being read.
  - The worker reads the encrypted original back from the database, reads up to
    100 pages within 8 minutes under Celery's hard time limit, then finishes
    the source or saves the journal entry.
  - A PDF with no readable text, or one that outlives the limit twice, ends as
    "needs text" with the reason, never stuck in processing. Uploading the same
    scan again finds the same source.
  - OCR no longer holds an API request thread for up to 40 seconds, and a
    third concurrent scan is no longer told OCR is busy.
- Dependencies brought current, replacing eleven Dependabot pull requests:
  - Web: React and React DOM 19.3, lucide-react 1.49, Vite 8.3, Playwright 1.63
    and the Vite React plugin 6.1.1.
  - Android: OkHttp and MockWebServer 5.5, Compose BOM 2026.08.00 and
    fragment-ktx 1.9. Gradle 9.7.1, with the wrapper and its verification
    metadata regenerated and checked against Gradle's published checksums.
  - CI: actions/checkout 7.0.1, upload-artifact 7.0.1 and setup-java 6.0.1,
    pinned to commits checked against their release tags; uv 0.12.18.

  Node 25 and Python 3.14 were declined. Node 25 is not a long-term-support
  release, and Python 3.14 needs a planned runtime migration rather than a base
  image swap.
- Luminous Memory visual refresh across the public site, the six trust pages,
  the web app and the static fallback. The identity is unchanged (navy night,
  ember brain-pin mark, violet memory accent, native sans); it is rendered as
  light: lit hairlines, glass chrome, ember and violet atmosphere, and a
  memory-network motif. The homepage constellation keeps its 135 motes, pace
  and scroll-to-logo assembly, and adds glowing tones, travelling recall
  signals, a depth layer, a pointer node, floating memory pins and an ignition
  when the mark forms. Trust pages gain a navy dark palette (replacing warm
  brown tokens), reading progress and scrollspy. The app gains a living Chat
  welcome orbit, a night-sky sign-in pane and pointer-lit cards, and fixes
  near-invisible user bubbles in dark mode. Account settings list each
  accepted policy (Privacy Policy, Terms, AI Disclosure) as a link to its
  public page with the accepted version, offering Accept only when a newer
  version applies. New named motions (focus-in,
  signal, orbit, sheen) are documented in `DESIGN.md`; all respect Reduce
  Motion and the homepage pause control, and entrances fade and lift without
  animating blur, which crashed WebKit's software renderer in the browser
  tests. Site cache key `20260925-luminous-3`.
- Reranking derives query interpretation once per request instead of once per
  candidate, roughly halving rerank latency with byte-identical output.
- All nineteen ranking coefficients are declared and bounded in one validated
  structure; adding one without a bound now fails construction.

#### Earlier in this cycle

- Replaced the worker image's inherited API health probe with process-and-broker
  health checks and made Compose worker concurrency configurable.
- Made person-type correction conservative for multi-part names and preserved
  otherwise valid structured memories when an inference provider emits a null
  claim status.
- Verified the vault contract against Obsidian Desktop 1.12.7 and made the
  Windows CLI probe decode UTF-8 explicitly so Unicode names survive evidence
  capture and Base-query assertions.
- Split the ingestion transaction from typed extraction persistence while
  preserving the stable pipeline adapter used by API, worker, and Telegram.
- Made authorization, billing, and permission failures from a configured LLM
  fail immediately instead of consuming retry budget; retryable transport and
  service failures retain bounded backoff.
- Made refresh-token rotation an atomic compare-and-set operation, with an
  adversarial simultaneous-refresh test that proves one-time consumption.
- Added tenant filtering inside vector candidate generation and complete
  deletion behavior for in-memory, FAISS, Chroma, and Qdrant-derived indexes.
- Made asynchronous ingestion a database-backed outbox: broker publication is
  retryable, worker claims are atomic, stale queue handoffs carry an explicit
  timestamp, and the worker periodically relays recoverable jobs.
- Split vector deployment modes explicitly: founder development may use a
  local Qdrant index, while staging and production require an authenticated
  shared Qdrant service with live health verification.
- Made account deletion fail closed and remain retryable when the derived
  vector store cannot confirm cleanup, instead of reporting partial erasure.
- Coordinated account erasure with in-flight chat, journal, and document writes
  through PostgreSQL user-row locks and an active-state recheck before final
  ingestion commits.
- Extended Qdrant erasure across every application-owned embedding-dimension
  collection and made unexpected production dimension drift fail closed until
  a controlled reindex is run.
- Made failed Sign in with Apple token revocation retryable: local account and
  encrypted credential deletion no longer proceed when a remote revocation
  attempt fails.
- Kept external graph adapters evaluation-only in production until their
  tenant deletion lifecycle is verified.
- Removed an unused memory-provider prototype and excluded generated
  `*.egg-info` metadata from sanitized source archives.
- Strengthened mypy across every explicitly targeted project module with
  unreachable, redundant-cast, optional, equality, and stale-suppression
  diagnostics while excluding third-party implementation internals.
- Canonicalized the Python tree with Ruff formatting and made formatting a
  required CI and local-release invariant.
- Split pure lexical query analysis from SQL-backed retrieval orchestration.
- Hardened native session refresh, local logout, no-store networking, and safe
  API error handling.
- Made Android account selection handle missing credentials and cancellation
  explicitly, with a lint-clean Fragment compatibility floor.
- Expanded hybrid retrieval coverage for rare terms in long memory collections.
- Made the public-domain benchmark repair legacy Windows newline expansion,
  write normalized cache files atomically, and fail on partial requested samples.
- Added fail-fast release-environment preflight, exact architecture size
  ratchets, and allowlisted cleanup of generated review artifacts.
- Upgraded contextual prominence to `salience-v4`, bounding star influence by
  query relevance and adding causal, attributed, unresolved, and social-scene
  signals.
- Made structured extraction request provider-neutral JSON-object mode with a
  plain compatibility fallback, maintained syntax repair, and complete partial
  recovery of provenance-bearing fields.
- Added a bounded semantic retry for structurally empty extraction responses,
  a source-preserving final fallback, and high-precision recovery of explicit
  expenses and direct reminder requests, including named recipients and
  coordinated tasks without interpreting reported speech.
- Split deterministic evaluation persistence helpers from scoring orchestration
  to keep benchmark code inside architecture budgets.
- Split production configuration validation, full/smart context rendering,
  Canvas validation, iOS source checks, natural action dispatch, and importance
  actions into independently testable modules without raising architecture
  budgets.
- Calibrated relative-time and social-scene ranking on source-separated train
  and validation partitions; specific social queries now gate star influence
  by both requested-facet coverage and identity match.
- Preserved the reserved `User` graph anchor during provider-driven type
  correction, and decomposed classification, entity correction, vault import,
  library text shaping, Telegram help, salience evidence projection, and
  store-policy checks into bounded phases.

### Security

- Upgraded to clear 62 advisories published against the production lock:
  - pypdf 6.19.0 to 7.1.0, which reads every uploaded PDF;
  - Pillow 12.3.0 to 13.0.0, which handles image decoding for OCR and photos;
  - certifi to 2026.10.23.
  The floors are raised to match. The 117 PDF, OCR, image and upload tests and
  the full suite pass on the new versions.
- Vite is upgraded to 8.3.8. The frontend audit gate is now
  `scripts/check_npm_audit.py`, which still fails on every high or critical
  advisory but accepts a named advisory under a reviewed exception lasting at
  most 31 days (`deploy/security/npm-audit-exceptions.json`).
  - The first exception is GHSA-fc5q-39xc-vjpf in picomatch. No fixed version
    exists, and picomatch runs only at build time on this repository's own
    glob patterns.
  - It expires on 2026-12-17.
- PyJWT is upgraded to 2.15.1, with the dependency floor raised to match, and
  urllib3 to 2.8.0, clearing the advisories published against PyJWT 2.13.0
  and urllib3 2.7.0 that failed the production dependency audit.
- Portable vault projection now excludes every artifact derived solely from a
  private entry, including entity attributes, aliases, relationships, events,
  documents, counts, timestamps, Bases, and Canvas nodes.
- Vector search now applies the authenticated tenant boundary before candidate
  text leaves the derived index; SQL/RLS validation remains the final authority.
- Provider credentials are excluded from account exports and application logs.
- Unverified OAuth email addresses cannot link to an existing local account.
- Entry-processing failures return a stable public error instead of raw internal
  exception text.
- Report, graph, and vault JSON responses no longer expose server filesystem
  paths; unexpected route failures use stable public messages and request IDs.
- Distributed rate limiting now fails closed with a retryable `503` in staging
  and production when Redis is unavailable; process-local fallback remains a
  development-only convenience.
- Public-domain evaluation downloads now stream with a hard byte limit and
  reject redirects outside the approved HTTPS source hosts.
- Standard memory context now excludes private document titles and source
  counts; disclosure mode remains explicit and separately tested.

## [0.2.0] - 2026-07-13

### Added

- Versioned FastAPI backend, JWT session rotation, tenant-scoped data model,
  Alembic migrations, async ingestion, export/deletion, and audit events.
- Responsive React/PWA client, Android and iOS source shells, store-review
  metadata, and Obsidian-compatible vault import/export.
- Typed memory ontology, graph-assisted hybrid retrieval, source provenance,
  salience weighting, and deterministic memory-quality evaluations.
