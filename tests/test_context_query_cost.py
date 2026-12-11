"""Assembling context must not cost a query per memory.

Every rendered memory line reads `subject_entity`, `object_entity` and
`raw_entry`. Left lazy those are one SELECT each, so context assembly cost one
query per memory — on every message that built context, forever, growing with
the journal. A 400-memory fixture spent 411 queries here.

The defect is invisible from output: the text is identical either way, only
slower. So these assert the shape of the cost rather than the text. Each test
grows one dimension while holding the others fixed, because a test that grows
everything at once cannot say which relationship regressed.
"""

from __future__ import annotations

from collections import Counter
from datetime import date

import pytest
from sqlalchemy import event

from thoughtpins.db import (
    ActionItem,
    Entity,
    EntityMention,
    Event,
    EventParticipant,
    Expense,
    Memory,
    RawEntry,
    Relationship,
)
from thoughtpins.memory.full_context import build_full_context, build_navigational_map
from thoughtpins.store import get_engine, get_session
from thoughtpins.users import get_or_create_user_for_telegram
from thoughtpins.utils import hash_text


def _seed(session, user_id: str, *, count: int, tag: str, with_events: bool = True) -> None:
    person = Entity(user_id=user_id, type="person", canonical_name=f"Person {tag}")
    place = Entity(user_id=user_id, type="place", canonical_name=f"Place {tag}")
    session.add_all([person, place])
    session.flush()
    for index in range(count):
        entry = RawEntry(
            user_id=user_id,
            raw_text=f"{tag} entry {index}",
            content_hash=hash_text(f"{tag}-{index}"),
            local_date=date(2026, 7, 21),
            local_time="12:00",
            source="app",
            is_private=False,
            processed_status="completed",
        )
        session.add(entry)
        session.flush()
        session.add(
            Memory(
                user_id=user_id,
                raw_entry_id=entry.id,
                memory_type="user_action",
                text=f"{tag} memory {index}",
                subject_entity_id=person.id,
                local_date=date(2026, 7, 21),
            )
        )
        if with_events:
            happening = Event(
                user_id=user_id,
                name=f"{tag} event {index}",
                event_type="social",
                local_date=date(2026, 7, 21),
                place_entity_id=place.id,
                source_raw_entry_id=entry.id,
            )
            session.add(happening)
            session.flush()
            for role in ("attendee", "host"):
                session.add(
                    EventParticipant(
                        user_id=user_id,
                        event_id=happening.id,
                        entity_id=person.id,
                        role=role,
                    )
                )
    session.commit()


def _queries_to_build(session, user_id: str) -> int:
    counter = {"n": 0}
    engine = get_engine()

    def _count(*_args, **_kwargs) -> None:
        counter["n"] += 1

    event.listen(engine, "before_cursor_execute", _count)
    try:
        build_full_context(session, include_private=False, user_id=user_id)
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    return counter["n"]


def test_memories_do_not_each_cost_a_query(isolated_db):
    """Hold events fixed and triple the memories: the count must not follow."""
    session = get_session()
    try:
        user = get_or_create_user_for_telegram("query-cost-memories", session=session)

        _seed(session, user.id, count=5, tag="base", with_events=True)
        baseline = _queries_to_build(session, user.id)

        _seed(session, user.id, count=40, tag="more", with_events=False)
        grown = _queries_to_build(session, user.id)

        assert grown - baseline <= 4, (
            f"adding 40 memories cost {grown - baseline} extra queries ({baseline} -> {grown}). "
            "A lazy relationship on Memory is being read once per row."
        )
    finally:
        session.close()


def test_event_participants_do_not_each_cost_a_query(isolated_db):
    """Participants per event are batched, so widening an event stays flat.

    Events themselves still cost a fixed couple of queries each; that is
    recorded in the register. What must not happen is a query per participant.
    """
    session = get_session()
    try:
        user = get_or_create_user_for_telegram("query-cost-participants", session=session)
        _seed(session, user.id, count=5, tag="base", with_events=True)
        before = _queries_to_build(session, user.id)

        extra = Entity(user_id=user.id, type="person", canonical_name="Extra Guest")
        session.add(extra)
        session.flush()
        for happening in session.query(Event).all():
            for role in ("guest", "organiser", "speaker"):
                session.add(EventParticipant(user_id=user.id, event_id=happening.id, entity_id=extra.id, role=role))
        session.commit()

        after = _queries_to_build(session, user.id)
        assert after - before <= 2, (
            f"adding 15 participants cost {after - before} extra queries ({before} -> {after}). "
            "Participant entities are being resolved one at a time."
        )
    finally:
        session.close()


# --------------------------------------------------- navigation map and search


def _statements_during(build) -> int:
    counter = {"n": 0}
    engine = get_engine()

    def _count(*_args, **_kwargs) -> None:
        counter["n"] += 1

    event.listen(engine, "before_cursor_execute", _count)
    try:
        build()
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    return counter["n"]


def _entry(session, user_id: str, text: str, *, private: bool = False) -> RawEntry:
    entry = RawEntry(
        user_id=user_id,
        raw_text=text,
        content_hash=hash_text(f"{user_id}-{text}"),
        local_date=date(2026, 7, 21),
        local_time="12:00",
        source="app",
        is_private=private,
        processed_status="completed",
    )
    session.add(entry)
    session.flush()
    return entry


def _memory(user_id: str, entry: RawEntry, text: str, **fields) -> Memory:
    return Memory(user_id=user_id, raw_entry_id=entry.id, memory_type="event", text=text, **fields)


def _seed_entity_index(session, user_id: str) -> dict[str, Entity]:
    """One of each kind of reference, some of them only in a private entry."""
    names = {
        "ana": ("person", "Ana Lima"),
        "ben": ("person", "Ben Ode"),
        "cara": ("person", "Cara Hidden"),
        "dan": ("person", "Dan Unused"),
        "market": ("place", "Harbour Market"),
        "northstar": ("project", "Northstar"),
        "shop": ("organization", "Corner Shop"),
    }
    entities = {key: Entity(user_id=user_id, type=kind, canonical_name=name) for key, (kind, name) in names.items()}
    session.add_all(entities.values())
    session.flush()
    public = _entry(session, user_id, "A public day at the market")
    private = _entry(session, user_id, "A private evening", private=True)
    ana, ben, cara = entities["ana"].id, entities["ben"].id, entities["cara"].id
    session.add_all(
        [
            # Ana is both subject and object of one memory: one reference, not two.
            _memory(user_id, public, "Ana, reflecting", subject_entity_id=ana, object_entity_id=ana),
            _memory(user_id, public, "Ana and Ben", subject_entity_id=ana, object_entity_id=ben),
            _memory(user_id, private, "Ben, privately", subject_entity_id=ben),
            _memory(user_id, private, "Cara, privately", subject_entity_id=cara),
            Relationship(
                user_id=user_id,
                source_entity_id=ana,
                target_entity_id=ben,
                relation_type="friend_of",
                raw_entry_id=public.id,
            ),
            Relationship(
                user_id=user_id,
                source_entity_id=cara,
                target_entity_id=ben,
                relation_type="knows",
                raw_entry_id=private.id,
            ),
            EntityMention(
                user_id=user_id, raw_entry_id=public.id, entity_id=entities["northstar"].id, surface_text="Northstar"
            ),
            ActionItem(user_id=user_id, raw_entry_id=private.id, description="Call Cara", owner_entity_id=cara),
            Expense(user_id=user_id, raw_entry_id=public.id, amount=4, merchant_or_place_entity_id=entities["shop"].id),
        ]
    )
    for source in (public, private):
        happening = Event(
            user_id=user_id,
            name="Market visit",
            event_type="social",
            local_date=date(2026, 7, 21),
            place_entity_id=entities["market"].id,
            source_raw_entry_id=source.id,
        )
        session.add(happening)
        session.flush()
        session.add(EventParticipant(user_id=user_id, event_id=happening.id, entity_id=ben, role="attendee"))
    session.commit()
    return entities


def _entity_index(nav_map: str) -> list[str]:
    lines = nav_map.splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith("## ENTITY INDEX"))
    end = next(index for index in range(start + 1, len(lines)) if lines[index].startswith("## "))
    overview = next(line for line in lines if line.startswith("Overview:"))
    return [overview, *lines[start:end]]


# Rendered by the per-entity count queries before they were grouped.
PINNED_PUBLIC_INDEX = [
    "Overview: 1 entries, 5 entities, 2 memories, 1 relationships, 1 events, 0 sources",
    "## ENTITY INDEX",
    "### People (2)",
    "- Ana Lima  (memories: 2, links: 1)",
    "- Ben Ode  (memories: 1, links: 1)",
    "",
    "### Places (1)",
    "- Harbour Market (visits: 1)",
    "",
    "### Other (2)",
    "- Corner Shop [organization]",
    "- Northstar [project]",
    "",
]
PINNED_DISCLOSURE_INDEX = [
    "Overview: 2 entries, 7 entities, 4 memories, 2 relationships, 2 events, 0 sources",
    "## ENTITY INDEX",
    "### People (4)",
    "- Ana Lima  (memories: 2, links: 1)",
    "- Ben Ode  (memories: 2, links: 2)",
    "- Cara Hidden  (memories: 1, links: 1)",
    "- Dan Unused  (memories: 0, links: 0)",
    "",
    "### Places (1)",
    "- Harbour Market (visits: 2)",
    "",
    "### Other (2)",
    "- Corner Shop [organization]",
    "- Northstar [project]",
    "",
]


def test_the_navigation_map_lists_the_same_entities_and_counts(isolated_db):
    """Grouping the reference counts changes how they are queried, not what the map says."""
    session = get_session()
    try:
        user = get_or_create_user_for_telegram("nav-map-text", session=session)
        _seed_entity_index(session, user.id)

        public_index = _entity_index(build_navigational_map(session, include_private=False, user_id=user.id))
        disclosure_index = _entity_index(build_navigational_map(session, include_private=True, user_id=user.id))
    finally:
        session.close()

    assert public_index == PINNED_PUBLIC_INDEX
    assert disclosure_index == PINNED_DISCLOSURE_INDEX


@pytest.mark.parametrize("include_private", [False, True])
def test_grouped_reference_counts_equal_the_per_entity_counts(isolated_db, include_private: bool):
    from thoughtpins.memory.context_sections import _entity_reference_counts_by_id
    from thoughtpins.memory.entity_stats import entity_reference_counts

    session = get_session()
    try:
        user = get_or_create_user_for_telegram("nav-map-counts", session=session)
        other = get_or_create_user_for_telegram("nav-map-counts-other", session=session)
        entities = _seed_entity_index(session, user.id)
        _seed_entity_index(session, other.id)

        grouped = _entity_reference_counts_by_id(session, include_private, user.id)
        for entity in entities.values():
            expected = entity_reference_counts(session, entity.id, user.id, include_private=include_private)
            expected.pop("total")
            actual = {name: grouped.get(entity.id, Counter())[name] for name in expected}
            assert actual == expected, entity.canonical_name
    finally:
        session.close()


def test_the_navigation_map_does_not_query_once_per_entity(isolated_db):
    """Thirty more referenced people must not add thirty rounds of count queries."""
    session = get_session()
    try:
        user = get_or_create_user_for_telegram("nav-map-cost", session=session)
        _seed_entity_index(session, user.id)
        before = _statements_during(lambda: build_navigational_map(session, include_private=False, user_id=user.id))

        entry = _entry(session, user.id, "A crowded day")
        for index in range(30):
            person = Entity(user_id=user.id, type="person", canonical_name=f"Guest {index:02d}")
            session.add(person)
            session.flush()
            session.add(_memory(user.id, entry, f"Met guest {index}", subject_entity_id=person.id))
        session.commit()
        after = _statements_during(lambda: build_navigational_map(session, include_private=False, user_id=user.id))
    finally:
        session.close()

    assert after - before <= 2, f"30 more entities cost {after - before} extra queries ({before} -> {after})"


def test_raw_entry_search_checks_superseded_entries_in_one_query(isolated_db):
    from datetime import datetime

    from thoughtpins.memory.search_support import _raw_entry_search

    def search(session, user_id: str) -> list[RawEntry]:
        hits = _raw_entry_search(session, "harbour lantern", user_id=user_id, include_private=False, limit=60)
        return [entry for entry, _score in hits]

    retired = datetime(2026, 7, 22)
    session = get_session()
    try:
        user = get_or_create_user_for_telegram("raw-search-cost", session=session)
        for index in range(4):
            session.add(_memory(user.id, _entry(session, user.id, f"Harbour lantern walk {index}"), "walk"))
        session.commit()
        baseline = _statements_during(lambda: search(session, user.id))

        for index in range(40):
            session.add(_memory(user.id, _entry(session, user.id, f"Harbour lantern evening {index}"), "evening"))
        superseded = _entry(session, user.id, "Harbour lantern, since corrected")
        session.add(_memory(user.id, superseded, "old", valid_to=retired))
        partly = _entry(session, user.id, "Harbour lantern, partly corrected")
        session.add_all([_memory(user.id, partly, "old", valid_to=retired), _memory(user.id, partly, "new")])
        unextracted = _entry(session, user.id, "Harbour lantern, not yet extracted")
        session.commit()

        grown = _statements_during(lambda: search(session, user.id))
        found = {entry.id for entry in search(session, user.id)}
    finally:
        session.close()

    assert grown == baseline, f"41 more entries cost {grown - baseline} extra queries"
    # A fully superseded entry stays out; one with a live memory, or none yet, stays in.
    assert superseded.id not in found
    assert {partly.id, unextracted.id} <= found
