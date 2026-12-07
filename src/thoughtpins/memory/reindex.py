"""Rebuild the derived vector index from relational memories."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, TypeVar

from loguru import logger
from sqlalchemy.orm import Session

from thoughtpins.db import Memory, RawEntry
from thoughtpins.memory.entry_vectors import vector_metadata
from thoughtpins.memory.vector_store import get_vector_store
from thoughtpins.store import get_session
from thoughtpins.users import lock_active_user_for_write

_Item = TypeVar("_Item")


@dataclass
class ReindexStats:
    scanned: int = 0
    indexed: int = 0
    batches: int = 0
    deleted_existing: int = 0
    reset_index: bool = False
    user_id: str | None = None
    include_private: bool = True


def reindex_vectors(
    *,
    session: Session | None = None,
    user_id: str | None = None,
    include_private: bool = True,
    batch_size: int = 128,
    reset: bool = True,
    limit: int | None = None,
) -> ReindexStats:
    """Reindex memories into the configured vector store.

    A global reindex can safely reset the whole derived vector store. A scoped
    user reindex deletes current vector rows for that user's live memory IDs
    before re-adding them, avoiding accidental cross-tenant index deletion.
    Database filtering remains the source of truth for tenant isolation.
    """
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    if limit is not None and limit <= 0:
        raise ValueError("limit must be positive when provided")

    owned_session = session is None
    if session is None:
        session = get_session()

    stats = ReindexStats(
        user_id=user_id,
        include_private=include_private,
    )
    vector_store = get_vector_store()

    try:
        query = _memory_query(session, user_id=user_id, include_private=include_private)
        if limit:
            query = query.limit(limit)
        memories = query.all()
        stats.scanned = len(memories)

        ids = [memory.id for memory in memories]
        if reset and user_id is None:
            vector_store.reset()
            stats.reset_index = True
        elif reset and ids:
            vector_store.delete(ids)
            stats.deleted_existing = len(ids)

        # Read everything first: each owner's write commits, which expires ORM rows.
        rows = [(memory.user_id, memory.id, memory.text, vector_metadata(memory)) for memory in memories]
        for batch in _batched(rows, batch_size):
            owners: dict[str, list[tuple[str, str, dict]]] = {}
            for owner, memory_id, text, metadata in batch:
                owners.setdefault(owner, []).append((memory_id, text, metadata))
            for owner, owned in owners.items():
                stats.indexed += _write_for_owner(session, vector_store, owner, owned)
            stats.batches += 1

        logger.info(
            "Vector reindex complete: scanned={}, indexed={}, batches={}, reset={}, user_id={}",
            stats.scanned,
            stats.indexed,
            stats.batches,
            stats.reset_index,
            user_id or "all",
        )
        return stats
    finally:
        if owned_session:
            session.close()


def _write_for_owner(session: Session, vector_store, user_id: str, owned: list[tuple[str, str, dict]]) -> int:
    """Write one account's vectors as a save does; return how many remain.

    The account-row share lock holds account deletion off during the write, and
    the liveness check after it removes vectors for memories deleted meanwhile,
    since a vector's payload holds its memory's text.
    """
    ids = [memory_id for memory_id, _, _ in owned]
    # Embed before taking the lock, so no lock is held across the provider call.
    vectors = vector_store.embed_documents([text for _, text, _ in owned])
    try:
        lock_active_user_for_write(session, user_id)
    except ValueError:
        session.rollback()  # The account is being deleted, with its vectors.
        return 0
    try:
        vector_store.add(
            ids,
            [text for _, text, _ in owned],
            [metadata for _, _, metadata in owned],
            vectors=vectors,
        )
        session.commit()
    except Exception:
        session.rollback()  # Release the share lock before the failure propagates.
        raise
    live = {row[0] for row in session.query(Memory.id).filter(Memory.id.in_(ids), Memory.valid_to.is_(None))}
    session.rollback()
    vanished = [memory_id for memory_id in ids if memory_id not in live]
    if vanished:
        vector_store.delete(vanished)
    return len(ids) - len(vanished)


def _memory_query(session: Session, *, user_id: str | None, include_private: bool):
    query = (
        session.query(Memory)
        .filter(Memory.valid_to.is_(None))
        .order_by(
            Memory.local_date.asc(),
            Memory.created_at_utc.asc(),
            Memory.id.asc(),
        )
    )
    if user_id:
        query = query.filter(Memory.user_id == user_id)
    if not include_private:
        query = query.join(RawEntry, Memory.raw_entry_id == RawEntry.id).filter(RawEntry.is_private == False)
    return query


def _batched(items: list[_Item], batch_size: int) -> Iterable[list[_Item]]:
    for start in range(0, len(items), batch_size):
        yield items[start : start + batch_size]
