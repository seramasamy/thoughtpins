"""The relationship channel follows the private-recall setting like every other channel.

A relationship fact ("A -[relation]-> B") comes from the entry it was extracted
from. With private recall off, search left out private entries' memories but
still returned their relationships through `graph_evidence`. Production never extracts private
entries (PRIVATE_ALLOW_LLM is off), so nothing leaked there, but an operator who
turned that setting on would have broken the promise that private memories stay
out of search while the control is off.
"""

from __future__ import annotations

from datetime import date

from thoughtpins.db import Entity, RawEntry, Relationship
from thoughtpins.memory.search import graph_search_hits, search
from thoughtpins.store import get_session
from thoughtpins.users import get_or_create_user_for_telegram
from thoughtpins.utils import hash_text


def _entry(user_id: str, text: str, *, is_private: bool) -> RawEntry:
    return RawEntry(
        user_id=user_id,
        raw_text=text,
        content_hash=hash_text(text),
        local_date=date(2026, 7, 21),
        local_time="12:00",
        source="app",
        is_private=is_private,
        processed_status="completed",
    )


def _seed(session):
    user = get_or_create_user_for_telegram("graph-evidence-privacy", session=session)
    public_entry = _entry(user.id, "Ilse started at the Harbor Clinic.", is_private=False)
    private_entry = _entry(user.id, "Ilse confided something about Northgate.", is_private=True)
    session.add_all([public_entry, private_entry])
    session.flush()
    ilse = Entity(user_id=user.id, type="person", canonical_name="Ilse")
    clinic = Entity(user_id=user.id, type="organization", canonical_name="Harbor Clinic")
    northgate = Entity(user_id=user.id, type="place", canonical_name="Northgate")
    session.add_all([ilse, clinic, northgate])
    session.flush()
    session.add_all(
        [
            Relationship(
                user_id=user.id,
                source_entity_id=ilse.id,
                target_entity_id=clinic.id,
                relation_type="works_at",
                raw_entry_id=public_entry.id,
                notes="public detail",
            ),
            Relationship(
                user_id=user.id,
                source_entity_id=ilse.id,
                target_entity_id=northgate.id,
                relation_type="visited",
                raw_entry_id=private_entry.id,
                notes="private detail",
            ),
        ]
    )
    session.commit()
    return user.id


def test_graph_evidence_leaves_out_private_entries_unless_private_recall_is_on(isolated_db) -> None:
    session = get_session()
    try:
        user_id = _seed(session)

        hidden = [hit.text for hit in graph_search_hits(session, "Ilse", user_id=user_id)]
        shown = [hit.text for hit in graph_search_hits(session, "Ilse", user_id=user_id, include_private=True)]

        assert any("Harbor Clinic" in text for text in hidden)
        assert not any("Northgate" in text or "private detail" in text for text in hidden)
        assert any("Northgate" in text for text in shown)
    finally:
        session.close()


def test_search_passes_the_private_recall_setting_to_the_relationship_channel(isolated_db) -> None:
    session = get_session()
    try:
        user_id = _seed(session)

        def graph_texts(include_private: bool) -> list[str]:
            results = search("Ilse", session=session, user_id=user_id, include_private=include_private)
            return [r.text for r in results if r.memory_type == "graph_evidence"]

        assert not any("private detail" in text for text in graph_texts(False))
        assert any("private detail" in text for text in graph_texts(True))
    finally:
        session.close()
