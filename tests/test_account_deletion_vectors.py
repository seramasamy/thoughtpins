"""Account deletion removes every vector the account owns, not only those SQL still lists.

Entry deletion removes its memory rows and then deletes their vectors best effort.
When that second step fails, the vector keeps the memory's text but no row names
it any more, so deleting by memory id can never reach it. Account deletion also
purges by the payload's user_id, the field search already filters on.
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


@pytest.fixture(params=["memory", "qdrant_local"])
def store(request, isolated_db, monkeypatch, tmp_path):
    from thoughtpins.config import config
    from thoughtpins.memory.vector_store import close_vector_store, get_vector_store

    for target in (config, type(config)):
        monkeypatch.setattr(target, "EMBEDDING_PROVIDER", "llm")
        monkeypatch.setattr(target, "VECTOR_MODE", request.param)
        monkeypatch.setattr(target, "QDRANT_PATH", str(tmp_path / "qdrant"))
    monkeypatch.setattr("thoughtpins.llm.client.get_embeddings", lambda texts: [_vector(t) for t in texts])
    close_vector_store()
    store = get_vector_store()
    assert store._is_qdrant_backend() is (request.param == "qdrant_local")
    yield store
    close_vector_store()


def _account_with_memories(store, *texts: str) -> tuple[str, list[str]]:
    from thoughtpins.db import Memory, RawEntry
    from thoughtpins.memory.entry_vectors import vector_metadata
    from thoughtpins.store import get_session
    from thoughtpins.users import register_user
    from thoughtpins.utils import local_today

    with get_session() as session:
        user = register_user(email=f"{uuid.uuid4().hex}@example.invalid", session=session, bypass_system_lock=True)
        raw = RawEntry(user_id=user.id, raw_text="fixture", content_hash=uuid.uuid4().hex, local_date=local_today())
        session.add(raw)
        session.flush()
        memories = [Memory(user_id=user.id, raw_entry_id=raw.id, memory_type="fact", text=text) for text in texts]
        session.add_all(memories)
        session.commit()
        store.add([m.id for m in memories], list(texts), [vector_metadata(m) for m in memories])
        return user.id, [m.id for m in memories]


def _remove_rows_but_not_vectors(memory_ids: list[str]) -> None:
    """The state a failed entry-deletion vector step leaves: rows gone, vectors kept."""
    from thoughtpins.db import Memory
    from thoughtpins.store import get_session

    with get_session() as session:
        session.query(Memory).filter(Memory.id.in_(memory_ids)).delete(synchronize_session=False)
        session.commit()


def _delete_account(user_id: str) -> None:
    from thoughtpins.data_lifecycle import delete_user_data
    from thoughtpins.store import get_session

    with get_session() as session:
        delete_user_data(session, user_id)
        session.commit()


def test_account_deletion_removes_a_vector_an_entry_deletion_left_behind(store):
    user_id, (orphan, kept) = _account_with_memories(store, "Lent Priya the atlas", "Walked the harbour market")
    other_id, (sentinel,) = _account_with_memories(store, "Another person's note")
    _remove_rows_but_not_vectors([orphan])
    assert store.missing_ids([orphan, kept]) == []

    _delete_account(user_id)

    assert store.missing_ids([orphan, kept, sentinel]) == [orphan, kept]


def test_account_deletion_purges_vectors_when_no_memory_row_is_left(store):
    user_id, (first, second) = _account_with_memories(store, "Lent Priya the atlas", "The blue door")
    _other_id, (sentinel,) = _account_with_memories(store, "Another person's note")
    _remove_rows_but_not_vectors([first, second])

    _delete_account(user_id)

    assert store.missing_ids([first, second, sentinel]) == [first, second]


def test_deleting_an_owner_twice_is_harmless(store):
    user_id, (memory_id,) = _account_with_memories(store, "Lent Priya the atlas")
    _other_id, (sentinel,) = _account_with_memories(store, "Another person's note")

    store.delete_owner(user_id)
    store.delete_owner(user_id)

    assert store.missing_ids([memory_id, sentinel]) == [memory_id]


def test_an_unreachable_store_still_refuses_the_account_deletion(store, monkeypatch):
    from thoughtpins.data_lifecycle import DataDeletionUnavailable
    from thoughtpins.db import User
    from thoughtpins.store import get_session

    user_id, (memory_id,) = _account_with_memories(store, "Lent Priya the atlas")
    _remove_rows_but_not_vectors([memory_id])

    def unreachable(_user_id):
        raise ConnectionError("fixture vector store unavailable")

    monkeypatch.setattr(store, "delete_owner", unreachable)
    with pytest.raises(DataDeletionUnavailable):
        _delete_account(user_id)

    with get_session() as session:
        assert session.get(User, user_id).is_active
    assert store.missing_ids([memory_id]) == []
