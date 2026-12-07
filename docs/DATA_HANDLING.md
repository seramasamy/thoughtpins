# How your data is handled

Written against the code and the hosted service's settings as of 7 December
2026. Where something is not done yet, it says so. The legal terms are in the
[privacy policy](https://thoughtpins.com/privacy).

## Where your journal is kept

- **The main copy** is in a PostgreSQL database hosted on Railway. That covers
  your entries, the memories extracted from them, chat history and uploaded
  files.
- **Each account's rows are kept apart** by database row-level security, and
  the app connects with a database role that does not own the tables.
- **A copy of each memory's text** sits next to its search vector in Qdrant
  Cloud, so search can find it by meaning.
- **The app encrypts some things itself,** with a key held on the server:
  private entries, uploaded originals, kept voice recordings, and sign-in and
  push tokens.
- **Everything else,** including ordinary entries, memories and chat, is
  protected by access controls rather than by the app's own encryption.
- **The server can read your journal.** It has to, in order to answer you.

## What leaves the service, and when

| When | What is sent | To |
| --- | --- | --- |
| You save an entry | The entry's text, to classify it and extract memories | The hosted service's AI model provider |
| After a save | Each new memory's text, to make its search vector | OpenAI (`text-embedding-3-small`) |
| You search or chat | Your question, to search by meaning | OpenAI |
| You search or chat | Your question with the entries and memories that answer it | The AI model provider |
| You add a document | Its text, to summarise and connect it | The AI model provider |
| You record a voice note | The audio, to transcribe it; Thought Pins does not keep the audio | OpenAI (`whisper-1`) |
| You save a link | Nothing from your journal. The server fetches the page itself; for a scholarly article it may look up a free copy by the article's DOI | The linked site; Unpaywall |
| You sign in by email | Your email address and a one-time link | Resend (email delivery) |
| You sign in with Google | Nothing from your journal goes to Google; Thought Pins receives an account ID, your email address and whether it is verified | — |
| Something breaks | An error report, with request bodies, cookies, query strings, sign-in headers, user details, error messages and local variables stripped first | Sentry |

Also:
- Scanned PDFs are read on the server. Nothing leaves for OCR.
- The web app and site load no analytics or advertising trackers.
- The AI model provider is an operator setting; the hosted service names it in
  its app-store review disclosures.
- Thought Pins does not sell your data.
- What a provider may do with what it receives is set by that provider's
  terms. Those terms are not recorded in this repository.

## Private entries

- **Today only the Telegram bot can mark an entry private,** and Telegram is
  off in the hosted service. The web and mobile apps have no private toggle
  yet.
- **A private entry is encrypted** and, in the hosted service, never sent to
  the AI model provider. It therefore produces no memories and no search
  vector.
- **Chat leaves private entries out.**

## Getting your data out

| Where | What you get |
| --- | --- |
| Web | A JSON export of your account, and an Obsidian-compatible vault: Markdown plus your original uploads, as a ZIP |
| iOS | The JSON export, saved as a file |
| Android | **Not yet.** The app prepares the export but does not save it as a file |

The server keeps your most recent vault export until you delete your account.

## Deleting

**Deleting your account** works in this order:
1. If you used Sign in with Apple, that sign-in is revoked.
2. Search vectors are deleted from every collection.
3. Graph data, the voice archive and your files (uploads, exports and reports)
   are deleted.
4. Your rows are deleted from every database table that holds them.

What's left is a placeholder account row with no personal fields. **If search
or graph cleanup fails, your account is not deleted and you are asked to try
again.** Leftover files are removed on a best-effort basis.
Tests check that no table or column still holds your journal text afterwards.

**Deleting one entry** removes it and everything extracted from it, with two
known gaps:
- **Its uploaded original stays** until you delete your account.
- **Removing its search vectors is best-effort.** If that step fails, they stay
  until account deletion.

**What deletion does not reach:**
- copies a provider already received, which follow that provider's retention;
- error reports in Sentry, which are stripped of content before they are sent;
- backups: there are none on the hosted service today. It keeps no database
  backups, and the daily file archive runs only on local and self-hosted
  installs, where it keeps up to 14 unencrypted copies.

## Running it yourself

You can host Thought Pins yourself so that less of your data leaves your
machine:
- SQLite or PostgreSQL for storage;
- a local Qdrant for search;
- the built-in local embedding model, a pinned file loaded offline, so no text
  leaves for embeddings;
- local Whisper for voice;
- the server fetching links itself.

**An AI model is still required** to extract memories and answer questions. Any
OpenAI-compatible endpoint works, including one you run, but no local model is
documented or tested here. See [RUNNING.md](operations/RUNNING.md).

## Known gaps

- There is no private toggle in the web and mobile apps.
- Android export doesn't produce a file.
- Deleting an entry leaves its uploaded original, and possibly its search
  vectors, until account deletion.
- The apps ask for consent before AI processing, but the server does not check
  that consent itself.
- Providers' data-use terms are not recorded in this repository.
- The hosted service has no database backups yet. If its database volume were
  lost, saved journals would be lost with it.
