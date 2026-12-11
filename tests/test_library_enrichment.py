from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize("queue_available", [True, False])
def test_source_is_saved_before_derived_processing_and_survives_queue_failure(
    isolated_db, monkeypatch, queue_available
):
    from thoughtpins import jobs, library
    from thoughtpins.api import app
    from thoughtpins.config import config
    from thoughtpins.db import DocumentSource, IngestionJob
    from thoughtpins.store import get_session

    monkeypatch.setattr(config, "PROCESS_ENTRIES_ASYNC", True)

    def enqueue(_job_id, user_id=None):
        if not queue_available:
            raise ConnectionError("fixture broker unavailable")

    monkeypatch.setattr(jobs, "enqueue_ingestion_job", enqueue)

    def no_inline_enrichment(*args, **kwargs):
        raise AssertionError("The save request must not wait for derived model work")

    monkeypatch.setattr(library, "_extract_document_graph", no_inline_enrichment)
    monkeypatch.setattr(library, "schedule_document_memory_indexing", no_inline_enrichment)
    client = TestClient(app)
    response = client.post(
        "/v1/library", json={"text": "I kept a violet compass beside the orchard notebook.", "title": "Fixture"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["document_id"] and body["job_id"]
    with get_session() as session:
        document = session.get(DocumentSource, body["document_id"])
        owner = document.user_id
        assert "violet compass" in document.raw_text
        job = session.get(IngestionJob, body["job_id"])
        assert job.status == ("queued" if queue_available else "retry")
        assert job.raw_text == ""  # Do not duplicate the source in the queue payload.
    monkeypatch.setattr(library, "_extract_document_graph", lambda *a, **k: {"entities_created": 0})
    monkeypatch.setattr(library, "_mirror_document_to_graph_backend", lambda *a, **k: None)
    for target in (config, type(config)):
        monkeypatch.setattr(target, "VECTOR_INDEX_ON_INGEST", True)
    indexed = []

    class VectorStore:
        def embed_documents(self, texts):
            return [[1.0] for _ in texts]

        def add(self, ids, texts, metadata, *, vectors=None):
            assert all(item["user_id"] == owner for item in metadata)
            indexed.extend(ids)

        def delete(self, ids):
            raise AssertionError("No memory was deleted during this job")

    monkeypatch.setattr("thoughtpins.memory.vector_store.get_vector_store", lambda: VectorStore())
    jobs.run_ingestion_job(body["job_id"], owner)
    jobs.run_ingestion_job(body["job_id"], owner)  # Duplicate delivery is inert.
    with get_session() as session:
        assert session.get(IngestionJob, body["job_id"]).status == "completed"
        assert session.get(DocumentSource, body["document_id"]).metadata_json["enrichment_status"] == "completed"
    assert indexed and len(indexed) == len(set(indexed))


def test_an_embedding_failure_completes_enrichment_and_leaves_vectors_to_the_repair_sweep(isolated_db, monkeypatch):
    from thoughtpins import jobs, library
    from thoughtpins.config import config
    from thoughtpins.db import DocumentSource, IngestionJob, Memory, RawEntry
    from thoughtpins.library_enrichment import stage_document_enrichment
    from thoughtpins.store import get_session
    from thoughtpins.users import register_user
    from thoughtpins.utils import local_today

    monkeypatch.setattr(library, "_extract_document_graph", lambda *a, **k: {"entities_created": 0})
    monkeypatch.setattr(library, "_mirror_document_to_graph_backend", lambda *a, **k: None)
    for target in (config, type(config)):
        monkeypatch.setattr(target, "VECTOR_INDEX_ON_INGEST", True)

    class VectorStore:
        def embed_documents(self, texts):
            raise ConnectionError("fixture embedding provider out of credit")

    monkeypatch.setattr("thoughtpins.memory.vector_store.get_vector_store", lambda: VectorStore())
    with get_session() as session:
        owner = register_user(email="source-credit@example.invalid", session=session, bypass_system_lock=True)
        raw = RawEntry(user_id=owner.id, raw_text="fixture", content_hash="fixture", local_date=local_today())
        session.add(raw)
        session.flush()
        session.add(Memory(user_id=owner.id, raw_entry_id=raw.id, memory_type="fact", text="A violet compass."))
        source = DocumentSource(
            user_id=owner.id,
            raw_entry_id=raw.id,
            title="Fixture",
            source_type="text",
            raw_text="fixture",
            content_hash="fixture",
            status="processed",
        )
        session.add(source)
        session.flush()
        job = stage_document_enrichment(session, source)
        session.commit()
        owner_id, job_id, source_id = owner.id, job.id, source.id

    jobs.run_ingestion_job(job_id, owner_id)

    with get_session() as session:
        assert session.get(IngestionJob, job_id).status == "completed"
        assert session.get(DocumentSource, source_id).metadata_json["enrichment_status"] == "completed"


def test_enrichment_cannot_read_another_owners_source(isolated_db, monkeypatch):
    from thoughtpins.db import DocumentSource, RawEntry
    from thoughtpins.library_enrichment import run_document_enrichment
    from thoughtpins.store import get_session
    from thoughtpins.users import register_user
    from thoughtpins.utils import local_today

    with get_session() as session:
        owner = register_user(email="source-owner@example.invalid", session=session, bypass_system_lock=True)
        other = register_user(email="source-other@example.invalid", session=session, bypass_system_lock=True)
        raw = RawEntry(user_id=owner.id, raw_text="fixture", content_hash="fixture", local_date=local_today())
        session.add(raw)
        session.flush()
        source = DocumentSource(
            user_id=owner.id,
            raw_entry_id=raw.id,
            title="Private",
            source_type="text",
            raw_text="fixture",
            content_hash="fixture",
        )
        session.add(source)
        session.commit()
        assert run_document_enrichment(session, user_id=other.id, document_id=source.id)["type"] == "skipped"


def test_a_saved_article_adds_no_expenses_or_to_dos_and_its_memories_read_as_a_document(isolated_db, monkeypatch):
    """An article's prices and requests were stored as the user's own expenses and to-dos, labelled journal."""
    from thoughtpins import library
    from thoughtpins.config import config
    from thoughtpins.db import ActionItem, Expense, Memory
    from thoughtpins.memory.search_support import _mem_to_result
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    for target in (config, type(config)):
        monkeypatch.setattr(target, "LIBRARY_EXTRACT_GRAPH", True)
    monkeypatch.setattr(library, "_index_document_memories", lambda memories: None)
    monkeypatch.setattr(library, "_mirror_document_to_graph_backend", lambda *a, **k: None)
    prompts: list[str] = []

    class Model:
        def extract_json(self, system_prompt, user_prompt, schema_json):
            prompts.append(user_prompt)
            return {
                "memories": [{"memory_type": "fact", "text": "The iPhone 15 cost $799 at launch."}],
                "action_items": [{"description": "sign up at example.com"}],
                "expenses": [{"amount": 799, "merchant_or_place": "Apple Store"}],
            }

    monkeypatch.setattr("thoughtpins.ingestion.extraction.get_llm_client", Model)
    text = (
        "The iPhone 15 cost $799 at launch from Apple Store. "
        "Remind me to sign up at example.com for the launch newsletter today."
    )
    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
        entry_id = library.ingest_document_text(session, text, user_id=user_id, title="Phone launch recap").raw_entry_id

    with get_session() as session:
        assert session.query(Expense).filter(Expense.raw_entry_id == entry_id).count() == 0
        assert session.query(ActionItem).filter(ActionItem.raw_entry_id == entry_id).count() == 0
        extracted = session.query(Memory).filter(Memory.raw_entry_id == entry_id, Memory.memory_type == "fact").one()
        found = _mem_to_result(extracted)
    assert (found.source_kind, found.source_title) == ("document", "Phone launch recap")
    assert '"I", "me", "my" refer to its author, never to the user.' in prompts[0]
