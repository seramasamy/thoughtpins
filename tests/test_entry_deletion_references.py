"""Deleting one entry works for entries saved in the background, and leaves nothing behind.

Ingestion jobs and chat messages point at the entry they saved without a
cascade, so `DELETE /v1/entries/{id}` failed its foreign key (a 500) for every
entry a background job had saved, which is how the hosted service saves all of
them. The job also kept its own copy of the entry's text.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def saved_by_a_job(isolated_db, monkeypatch):
    from thoughtpins.db import ChatConversation, ChatMessage, IngestionJob
    from thoughtpins.jobs import create_ingestion_job, run_ingestion_job
    from thoughtpins.llm import ExtractedMemory, ExtractionResult
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    monkeypatch.setattr("thoughtpins.ingestion.pipeline.classify_message", lambda text: {"type": "journal_entry"})
    monkeypatch.setattr(
        "thoughtpins.ingestion.pipeline.extract_from_entry",
        lambda text, local_datetime: ExtractionResult(memories=[ExtractedMemory(memory_type="event", text=text)]),
    )
    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
        job_id = create_ingestion_job(
            session, user_id=user_id, text="The spare key is under the blue pot.", source="api"
        ).id
    run_ingestion_job(job_id, user_id)
    with get_session() as session:
        entry_id = session.get(IngestionJob, job_id).entry_id
        conversation = ChatConversation(user_id=user_id, conversation_key="main")
        session.add(conversation)
        session.flush()
        message = ChatMessage(
            user_id=user_id, conversation_id=conversation.id, role="user", text="Save: spare key", raw_entry_id=entry_id
        )
        session.add(message)
        session.commit()
        return user_id, job_id, entry_id, message.id


def test_deleting_an_entry_a_job_saved_succeeds_and_keeps_no_copy(saved_by_a_job):
    from fastapi.testclient import TestClient

    from thoughtpins.api import app
    from thoughtpins.db import ChatMessage, IngestionJob, Memory, RawEntry
    from thoughtpins.store import get_session

    user_id, job_id, entry_id, message_id = saved_by_a_job

    response = TestClient(app).delete(f"/v1/entries/{entry_id}")

    assert response.status_code == 200
    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        assert session.get(RawEntry, entry_id) is None
        assert session.query(Memory).filter(Memory.raw_entry_id == entry_id).count() == 0
        assert (job.entry_id, job.raw_text, job.status) == (None, "", "completed")
        assert session.get(ChatMessage, message_id).raw_entry_id is None


def test_a_job_waiting_to_retry_cannot_bring_a_deleted_entry_back(isolated_db, monkeypatch):
    from fastapi.testclient import TestClient

    from thoughtpins.api import app
    from thoughtpins.db import IngestionJob, RawEntry
    from thoughtpins.jobs import create_ingestion_job, run_ingestion_job
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    class Outage(RuntimeError):
        status_code = 503

    monkeypatch.setattr("thoughtpins.ingestion.pipeline.classify_message", lambda text: {"type": "journal_entry"})
    monkeypatch.setattr(
        "thoughtpins.ingestion.pipeline.extract_from_entry",
        lambda text, local_datetime: (_ for _ in ()).throw(Outage("provider unavailable")),
    )
    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
        job_id = create_ingestion_job(session, user_id=user_id, text="A note deleted mid-outage.", source="api").id
    run_ingestion_job(job_id, user_id)
    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        assert job.status == "retry"
        entry_id = job.entry_id

    assert TestClient(app).delete(f"/v1/entries/{entry_id}").status_code == 200
    run_ingestion_job(job_id, user_id)  # the relay's next delivery

    with get_session() as session:
        assert session.query(RawEntry).filter(RawEntry.user_id == user_id).count() == 0
        assert session.get(IngestionJob, job_id).status == "completed"
