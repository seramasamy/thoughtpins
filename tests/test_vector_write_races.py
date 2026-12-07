"""Every vector write loses the race with account deletion, not just a save's.

A vector's payload holds its memory's text, so a write that lands after the
account is gone leaves text nothing will ever purge. Saves already index under
the account-row lock and re-check liveness afterwards (entry_vectors). Document
indexing, corrections, restored memories and the reindex tool did not. Each
test below closes the account (or deletes the memory) before the write and
asserts that nothing is left in the index.
"""

from __future__ import annotations

import uuid
import zlib

import pytest

DIMENSION = 64


def _vector(text: str) -> list[float]:
    vector = [0.0] * DIMENSION
    for word in text.lower().split():
        vector[zlib.crc32(word.encode()) % DIMENSION] += 1.0
    return vector


@pytest.fixture
def store(isolated_db, monkeypatch):
    from thoughtpins.config import config
    from thoughtpins.memory.vector_store import close_vector_store, get_vector_store

    for target in (config, type(config)):
        monkeypatch.setattr(target, "EMBEDDING_PROVIDER", "llm")
    monkeypatch.setattr("thoughtpins.llm.client.get_embeddings", lambda texts: [_vector(t) for t in texts])
    close_vector_store()
    yield get_vector_store()
    close_vector_store()


def _account_with_memory(text: str = "Walked the harbour market with Priya") -> tuple[str, str]:
    from thoughtpins.db import Memory, RawEntry
    from thoughtpins.store import get_session
    from thoughtpins.users import register_user
    from thoughtpins.utils import local_today

    with get_session() as session:
        user = register_user(email=f"{uuid.uuid4().hex}@example.invalid", session=session, bypass_system_lock=True)
        raw = RawEntry(user_id=user.id, raw_text="fixture", content_hash=uuid.uuid4().hex, local_date=local_today())
        session.add(raw)
        session.flush()
        memory = Memory(user_id=user.id, raw_entry_id=raw.id, memory_type="fact", text=text)
        session.add(memory)
        session.commit()
        return user.id, memory.id


def _close_account(user_id: str) -> None:
    """The state account deletion leaves a racing writer in: the account is no longer active."""
    from thoughtpins.db import User
    from thoughtpins.store import get_session

    with get_session() as session:
        session.get(User, user_id).is_active = False
        session.commit()


def test_a_reindex_embeds_before_taking_the_account_lock(store, monkeypatch):
    from thoughtpins.memory import reindex

    user_id, _ = _account_with_memory()
    events: list[str] = []
    real_embed = store.embed_documents
    real_add = store.add

    def recording_embed(texts):
        events.append("embed")
        return real_embed(texts)

    def recording_lock(session, uid):
        events.append("lock")

    def recording_add(ids, texts, metadata=None, **kwargs):
        events.append("add")
        assert kwargs.get("vectors") is not None  # vectors precomputed, not embedded under the lock
        return real_add(ids, texts, metadata, **kwargs)

    monkeypatch.setattr(store, "embed_documents", recording_embed)
    monkeypatch.setattr(store, "add", recording_add)
    monkeypatch.setattr(reindex, "lock_active_user_for_write", recording_lock)

    reindex.reindex_vectors(user_id=user_id, reset=False)

    assert events == ["embed", "lock", "add"]


def test_document_indexing_writes_nothing_for_a_closed_account(store):
    from thoughtpins import library

    open_user, open_memory = _account_with_memory()
    closed_user, closed_memory = _account_with_memory()
    _close_account(closed_user)

    library._index_document_memory_payloads(
        [(open_memory, "Walked the harbour market with Priya", open_user), (closed_memory, "text", closed_user)]
    )

    assert store.missing_ids([open_memory, closed_memory]) == [closed_memory]


def test_a_correction_writes_nothing_for_a_closed_account(store):
    from thoughtpins.memory.corrections import CorrectionResult, _refresh_correction_vectors
    from thoughtpins.store import get_session

    user_id, memory_id = _account_with_memory("Correction: the venue is Cedar Hall.")
    _close_account(user_id)

    with get_session() as session:
        _refresh_correction_vectors(session, CorrectionResult(raw_entry_id="r", correction_memory_ids=[memory_id]))

    assert store.count() == 0


def test_restored_memories_are_not_written_for_a_closed_account(store):
    from thoughtpins.db import Memory
    from thoughtpins.memory.vector_refresh import refresh_vectors_after_removed_memories
    from thoughtpins.store import get_session

    user_id, memory_id = _account_with_memory()
    _close_account(user_id)

    with get_session() as session:
        restored = session.query(Memory).filter(Memory.id == memory_id).all()
        refresh_vectors_after_removed_memories([], restored, "entry")

    assert store.count() == 0


def test_a_reindex_removes_what_it_wrote_for_a_memory_deleted_meanwhile(store, monkeypatch):
    from thoughtpins.db import Memory
    from thoughtpins.memory.reindex import reindex_vectors
    from thoughtpins.store import get_session

    user_id, memory_id = _account_with_memory()
    write = store.add

    def deleted_just_before_the_write(ids, texts, metadata=None, **kwargs):
        # Account or entry deletion commits after the reindex read its snapshot.
        with get_session() as session:
            session.query(Memory).filter(Memory.id == memory_id).delete()
            session.commit()
        write(ids, texts, metadata, **kwargs)

    monkeypatch.setattr(store, "add", deleted_just_before_the_write)

    reindex_vectors(user_id=user_id, reset=False)

    assert store.missing_ids([memory_id]) == [memory_id]


def _staged_enrichment(user_id: str, memory_id: str) -> str:
    from thoughtpins.db import DocumentSource, Memory
    from thoughtpins.library_enrichment import stage_document_enrichment
    from thoughtpins.store import get_session

    with get_session() as session:
        memory = session.get(Memory, memory_id)
        source = DocumentSource(
            user_id=user_id,
            raw_entry_id=memory.raw_entry_id,
            title="Fixture",
            source_type="text",
            raw_text="fixture",
            content_hash=uuid.uuid4().hex,
            status="processed",
        )
        session.add(source)
        session.flush()
        job = stage_document_enrichment(session, source)
        session.commit()
        return job.id


def test_document_enrichment_writes_no_vectors_inside_its_transaction(store, monkeypatch):
    from thoughtpins import library
    from thoughtpins.db import IngestionJob
    from thoughtpins.library_enrichment import run_document_enrichment
    from thoughtpins.store import get_session

    monkeypatch.setattr(library, "_extract_document_graph", lambda *a, **k: {"entities_created": 0})
    monkeypatch.setattr(library, "_mirror_document_to_graph_backend", lambda *a, **k: None)
    user_id, memory_id = _account_with_memory()
    job_id = _staged_enrichment(user_id, memory_id)

    with get_session() as session:
        document_id = session.get(IngestionJob, job_id).metadata_json["document_id"]
        result = run_document_enrichment(session, user_id=user_id, document_id=document_id)
        session.rollback()  # The runner's commit never happens.

    assert result["type"] == "library_enrichment"
    assert store.count() == 0


def test_document_enrichment_is_indexed_after_its_commit_without_a_memory_deleted_meanwhile(store, monkeypatch):
    from datetime import datetime, timezone

    from thoughtpins import jobs, library
    from thoughtpins.config import config
    from thoughtpins.db import IngestionJob, Memory, RawEntry
    from thoughtpins.store import get_session

    for target in (config, type(config)):
        monkeypatch.setattr(target, "VECTOR_INDEX_ON_INGEST", True)
    monkeypatch.setattr(library, "_extract_document_graph", lambda *a, **k: {"entities_created": 0})
    monkeypatch.setattr(library, "_mirror_document_to_graph_backend", lambda *a, **k: None)
    user_id, kept_id = _account_with_memory()
    with get_session() as session:
        raw_entry_id = session.get(Memory, kept_id).raw_entry_id
        deleted = Memory(user_id=user_id, raw_entry_id=raw_entry_id, memory_type="fact", text="Lent Priya the atlas")
        session.add(deleted)
        session.commit()
        deleted_id = deleted.id
    job_id = _staged_enrichment(user_id, kept_id)
    schedule = jobs.schedule_entry_vector_index
    seen: list[tuple[str, str, str]] = []

    def entry_deleted_before_indexing(owner_id, entry_id):
        with get_session() as session:
            seen.append((owner_id, entry_id, session.get(IngestionJob, job_id).status))
            session.get(Memory, deleted_id).valid_to = datetime.now(timezone.utc)
            session.commit()
        schedule(owner_id, entry_id)

    monkeypatch.setattr(jobs, "schedule_entry_vector_index", entry_deleted_before_indexing)

    jobs.run_ingestion_job(job_id, tenant_user_id=user_id)

    with get_session() as session:
        assert session.get(RawEntry, raw_entry_id) is not None
    assert seen == [(user_id, raw_entry_id, "completed")]  # Called once, after the commit.
    assert store.missing_ids([kept_id, deleted_id]) == [deleted_id]


def test_a_failed_local_qdrant_start_releases_the_client_before_falling_back(monkeypatch, tmp_path):
    pytest.importorskip("qdrant_client")
    import qdrant_client

    from thoughtpins.config import config
    from thoughtpins.memory.vector_store import VectorStore

    closed: list[bool] = []

    class FailingClient:
        def __init__(self, **kwargs):
            pass

        def get_collection(self, name):
            raise RuntimeError("storage unreadable")

        def create_collection(self, **kwargs):
            raise RuntimeError("storage unreadable")

        def close(self):
            closed.append(True)

    for target in (config, type(config)):
        monkeypatch.setattr(target, "EMBEDDING_PROVIDER", "llm")
        monkeypatch.setattr(target, "VECTOR_MODE", "qdrant_local")
        monkeypatch.setattr(target, "QDRANT_PATH", str(tmp_path / "qdrant"))
    monkeypatch.setattr(qdrant_client, "QdrantClient", FailingClient)

    store = VectorStore()
    store.initialize()

    assert not store._is_qdrant_backend()
    # The local storage lock goes with the client, or the next process falls back too.
    assert closed == [True]
