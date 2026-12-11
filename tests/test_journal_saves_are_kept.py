"""A note saved to the journal is stored, whatever its wording.

Explicit journal saves (Capture, the journal composer, offline draft sync,
Chat's journal save and journal uploads) reached the worker without
`force_journal`, so the worker classified each note again. Keyword rules read
ordinary notes as questions, report requests, corrections or ambiguous thoughts
and returned without storing them, while the job was marked completed and the
app had already said "saved". The suite missed it because the test setup
processes entries synchronously; these tests turn asynchronous processing on,
as production runs.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

DROPPED_BEFORE = [
    "When I was a kid, my grandmother taught me to bake bread.",
    "Monthly budget meeting went well.",
    "Took a photograph of the sunset at the pier.",
    "Actually, dinner with Priya was great tonight.",
    "I think the new job is going to be good for me.",
    "How lucky I am to have friends like Sam and Maya.",
]


@pytest.fixture
def async_worker(isolated_db, monkeypatch):
    """Production's shape: the API queues a job, and the worker runs it."""
    import thoughtpins.api as api_module
    from thoughtpins.config import config
    from thoughtpins.llm import ExtractedMemory, ExtractionResult

    for target in (config, type(config)):
        monkeypatch.setattr(target, "PROCESS_ENTRIES_ASYNC", True)
    queued: list[str] = []
    monkeypatch.setattr(api_module, "enqueue_ingestion_job", lambda job_id, user_id=None: queued.append(job_id))
    monkeypatch.setattr(
        "thoughtpins.chat.actions.dispatch_ingestion_job", lambda session, job, user_id=None: queued.append(job.id)
    )
    monkeypatch.setattr(
        "thoughtpins.ingestion.pipeline.extract_from_entry",
        lambda text, local_datetime: ExtractionResult(memories=[ExtractedMemory(memory_type="event", text=text)]),
    )
    return queued


def _run_and_find(job_id: str, text: str):
    from thoughtpins.crypto import maybe_decrypt_text
    from thoughtpins.db import IngestionJob, RawEntry
    from thoughtpins.jobs import run_ingestion_job
    from thoughtpins.store import get_session

    with get_session() as session:
        user_id = session.get(IngestionJob, job_id).user_id
    run_ingestion_job(job_id, user_id)
    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        entry = session.get(RawEntry, job.entry_id) if job.entry_id else None
        return job.status, entry is not None and maybe_decrypt_text(entry.raw_text) == text


@pytest.mark.parametrize("text", DROPPED_BEFORE)
def test_a_note_saved_to_the_journal_is_stored_whatever_its_wording(async_worker, text) -> None:
    from thoughtpins.api import app

    response = TestClient(app).post("/v1/entries", json={"text": text, "message_id": f"m-{hash(text) & 0xFFFF}"})
    assert response.status_code == 202, response.text

    status, stored = _run_and_find(response.json()["job_id"], text)
    assert (status, stored) == ("completed", True)


def test_the_async_entries_route_stores_the_note_too(async_worker) -> None:
    from thoughtpins.api import app

    text = DROPPED_BEFORE[0]
    response = TestClient(app).post("/v1/entries/async", json={"text": text})
    assert response.status_code == 202, response.text

    status, stored = _run_and_find(response.json()["id"], text)
    assert (status, stored) == ("completed", True)


def test_a_note_chat_saves_as_journal_is_stored(async_worker) -> None:
    from thoughtpins.chat.engine import execute_chat_message
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    text = "When we got to the beach, Maya told me about her new job."
    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
        result = execute_chat_message(
            session, "journal: " + text, user_id=user_id, surface="web", conversation_id="main"
        )
    assert result.status == "queued" and result.job_id

    status, stored = _run_and_find(result.job_id, text)
    assert (status, stored) == ("completed", True)


@pytest.mark.parametrize(
    "text",
    ["Send me the weekly digest", "show my monthly report", "Can I get a weekly summary?"],
)
def test_report_requests_are_still_recognised(text) -> None:
    from thoughtpins.ingestion.classify import _looks_like_report_request

    assert _looks_like_report_request(text.lower())


@pytest.mark.parametrize(
    "text",
    [
        "Monthly budget meeting went well.",
        "Took a photograph of the sunset at the pier.",
        "Weekly run with Sam, 10k in 52 minutes.",
        "The quarterly report was finally approved today.",
    ],
)
def test_a_note_containing_a_report_word_is_not_a_report_request(text) -> None:
    from thoughtpins.ingestion.classify import _looks_like_report_request

    assert not _looks_like_report_request(text.lower())


def test_a_note_chat_queues_stays_linked_to_its_conversation(async_worker) -> None:
    """The worker kept the note but dropped which conversation saved it, so
    editing that turn never said the entry was kept, and undo could not find it."""
    from thoughtpins.api import app
    from thoughtpins.db import RawEntry
    from thoughtpins.store import get_session

    client = TestClient(app)
    base = {"surface": "web", "conversation_id": "main"}
    saved = client.post("/v1/chat", json={**base, "text": "journal: Dinner with Priya at the harbour."}).json()
    assert saved["status"] == "queued" and saved["job_id"]
    _run_and_find(saved["job_id"], "Dinner with Priya at the harbour.")

    with get_session() as session:
        entry = session.query(RawEntry).one()
        entry_id, chat_key = entry.id, entry.telegram_chat_id
    assert chat_key == saved["metadata"]["conversation_key"]

    edited = client.post(
        "/v1/chat",
        json={**base, "text": "/replacement-fixture", "supersedes_message_id": saved["user_message_id"]},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["orphaned_entry_ids"] == [entry_id]
