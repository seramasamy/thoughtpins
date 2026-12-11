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


def test_deleting_an_entry_removes_the_facts_it_added_to_a_shared_person(isolated_db, monkeypatch):
    """Attributes live on the person, not the entry, so the entry's cascade never reached them."""
    from fastapi.testclient import TestClient

    from thoughtpins.api import app
    from thoughtpins.db import Entity
    from thoughtpins.ingestion.pipeline import process_message
    from thoughtpins.llm import EntityAttribute, ExtractedEntity, ExtractedMemory, ExtractionResult
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    facts = {"Maya started at Acme.": ("works_at", "Acme"), "Maya moved to Lisbon.": ("lives_in", "Lisbon")}

    def extract(text, local_datetime):
        key, value = facts[text]
        maya = ExtractedEntity(surface_name="Maya", type="person", attributes=[EntityAttribute(key=key, value=value)])
        return ExtractionResult(entities=[maya], memories=[ExtractedMemory(memory_type="fact", text=text)])

    class NoTypeCorrections:
        def chat(self, *args, **kwargs):
            return '{"corrections": []}'

    monkeypatch.setattr("thoughtpins.ingestion.pipeline.classify_message", lambda text: {"type": "journal_entry"})
    monkeypatch.setattr("thoughtpins.ingestion.pipeline.extract_from_entry", extract)
    monkeypatch.setattr("thoughtpins.ingestion.extraction.get_llm_client", lambda: NoTypeCorrections())
    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
        first, second = (process_message(session, text, user_id=user_id)["entry_id"] for text in facts)

    assert TestClient(app).delete(f"/v1/entries/{first}").status_code == 200

    with get_session() as session:
        maya = session.query(Entity).filter(Entity.user_id == user_id, Entity.canonical_name == "Maya").one()
        assert [(item["key"], item["source_entry_id"]) for item in maya.attributes_json] == [("lives_in", second)]


def test_deleting_an_uploaded_document_removes_its_stored_original(isolated_db, monkeypatch):
    """The original was only purged with the whole account, and the vault export brought it back."""
    import base64

    from fastapi.testclient import TestClient

    from thoughtpins import library
    from thoughtpins.api import app
    from thoughtpins.db import StoredAttachment
    from thoughtpins.store import get_session

    monkeypatch.setattr(library, "_index_document_memories", lambda memories: None)
    monkeypatch.setattr(library, "schedule_document_memory_indexing", lambda memories: None)
    client = TestClient(app)
    uploaded = client.post(
        "/v1/uploads",
        json={
            "filename": "orchard-protocol.txt",
            "media_type": "text/plain",
            "destination": "library",
            "content_base64": base64.b64encode(b"The silver orchard marker is behind the second gate.").decode(),
        },
    ).json()
    with get_session() as session:
        assert session.query(StoredAttachment).filter(StoredAttachment.reference == uploaded["attachment_ref"]).count()

    assert client.delete(f"/v1/entries/{uploaded['entry_id']}").status_code == 200

    with get_session() as session:
        assert session.query(StoredAttachment).count() == 0
