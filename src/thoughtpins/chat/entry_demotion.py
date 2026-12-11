"""Turn a processed journal entry back into a plain chat message.

Demoting an entry deletes everything extraction derived from it and revives the
memories it had superseded, so recall stops answering from a version of the past
the user has withdrawn. The caller is responsible for refreshing the vector index
with the ids this returns.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from thoughtpins.chat.message_memory import CHAT_SOURCE, CHAT_STATUS
from thoughtpins.db import Entity, EntityMention, Memory, RawEntry
from thoughtpins.memory.context_scope import scope_user

__all__ = ["demote_entry_to_chat", "remove_entry_attributes", "restore_superseded_memories"]

_DERIVED_ATTRS = (
    "entity_mentions",
    "relationships_ref",
    "action_items",
    "expenses",
    "document_sources",
    "events",
    "memories",
)


def demote_entry_to_chat(
    session: Session,
    entry: RawEntry,
    *,
    user_id: str,
) -> tuple[list[str], list[Memory]]:
    memory_ids = [memory.id for memory in entry.memories]
    restored_memories = restore_superseded_memories(session, entry, user_id=user_id)
    remove_entry_attributes(session, entry, user_id=user_id)

    for attr in _DERIVED_ATTRS:
        for item in list(getattr(entry, attr, []) or []):
            session.delete(item)

    entry.source = CHAT_SOURCE
    entry.processed_status = CHAT_STATUS
    entry.sensitivity = "personal"
    entry.processing_error = None
    return memory_ids, restored_memories


def restore_superseded_memories(session: Session, entry: RawEntry, *, user_id: str) -> list[Memory]:
    """Revive the memories this entry's corrections had hidden.

    Demoting or deleting an entry runs this, so a correction that is taken
    back stops hiding what it replaced.
    """
    superseded_ids = [memory.supersedes_memory_id for memory in entry.memories if memory.supersedes_memory_id]
    if not superseded_ids:
        return []
    restored = scope_user(session.query(Memory), Memory, user_id).filter(Memory.id.in_(superseded_ids)).all()
    for memory in restored:
        memory.valid_to = None
    return restored


def remove_entry_attributes(session: Session, entry: RawEntry, *, user_id: str) -> None:
    """Remove the facts this entry added to the people and places it mentions.

    Extraction appends them to the shared entity, tagged with the entry, so no
    cascade from the entry reaches them. The entity stays: other entries may
    name it too.
    """
    mentioned = scope_user(session.query(EntityMention.entity_id), EntityMention, user_id)
    entity_ids = {row[0] for row in mentioned.filter(EntityMention.raw_entry_id == entry.id).all()}
    for entity in scope_user(session.query(Entity), Entity, user_id).filter(Entity.id.in_(entity_ids)).all():
        attributes = list(entity.attributes_json or [])
        kept = [item for item in attributes if not (isinstance(item, dict) and item.get("source_entry_id") == entry.id)]
        if len(kept) != len(attributes):
            entity.attributes_json = kept
