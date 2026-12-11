"""People, types and links are decided by whole names, not by letters a name happens to contain.

Substring checks merged two people who share a first name ("Sam Patel" became
"Sam Lee", "Al" became "Alice"), typed common first names as things ("Vincent"
holds "inc", "Barbara" holds "bar"), and linked memories to people who were
never mentioned ("I will call the dentist" was about Will, "supermarket" about
Mark).
"""

from __future__ import annotations

import pytest


class _NoModelReview:
    def chat(self, *args, **kwargs):
        raise AssertionError("These names are settled without a model review")


@pytest.fixture
def owner(isolated_db):
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    with get_session() as session:
        return get_or_create_default_user(session=session).id


def _person(session, owner: str, name: str):
    from thoughtpins.ingestion.entity_resolution import create_or_get_entity

    return create_or_get_entity(session, name, name, "person", user_id=owner)


def test_two_people_who_share_a_first_name_stay_separate(owner) -> None:
    from thoughtpins.store import get_session

    with get_session() as session:
        sam_lee = _person(session, owner, "Sam Lee")
        alice = _person(session, owner, "Alice")

        assert _person(session, owner, "Sam Patel").id != sam_lee.id
        assert _person(session, owner, "Al").canonical_name == "Al"
        assert "Al" not in (alice.aliases_json or [])


def test_a_bare_first_name_still_means_the_one_person_who_has_it(owner) -> None:
    from thoughtpins.store import get_session

    with get_session() as session:
        sam_lee = _person(session, owner, "Sam Lee")
        aunt_mary = _person(session, owner, "Aunt Mary")

        assert _person(session, owner, "Sam").id == sam_lee.id
        assert _person(session, owner, "Mary").id == aunt_mary.id
        assert _person(session, owner, "Aunt").id != aunt_mary.id


@pytest.mark.parametrize("name", ["Vincent", "Lincoln", "Samira", "Mira", "Barbara", "Barry"])
def test_a_friend_whose_name_contains_a_type_word_stays_a_person(owner, monkeypatch, name) -> None:
    from thoughtpins.ingestion import extraction
    from thoughtpins.ingestion.entity_resolution import create_or_get_entity
    from thoughtpins.llm import ExtractedEntity, ExtractionResult
    from thoughtpins.store import get_session

    monkeypatch.setattr(extraction, "get_llm_client", _NoModelReview)
    raw_text = f"My friend {name} said hi."
    result = extraction.correct_entity_types(
        ExtractionResult(entities=[ExtractedEntity(surface_name=name, type="person")]), raw_text
    )

    with get_session() as session:
        stored = create_or_get_entity(session, name, name, result.entities[0].type, raw_text=raw_text, user_id=owner)
    assert stored.type == "person"


def test_type_words_still_retype_a_name_when_they_are_whole_words(monkeypatch) -> None:
    from thoughtpins.ingestion import extraction
    from thoughtpins.ingestion.entity_resolution import _normalize_entity_type
    from thoughtpins.llm import ExtractedEntity, ExtractionResult

    monkeypatch.setattr(extraction, "get_llm_client", _NoModelReview)
    result = extraction.correct_entity_types(
        ExtractionResult(entities=[ExtractedEntity(surface_name="Acme Capital", type="person")]),
        "Pitched Acme Capital.",
    )

    assert result.entities[0].type == "organization"
    assert _normalize_entity_type("Team Meetings", "Team Meetings", "person") == "event"
    assert _normalize_entity_type("Blue Bar", "Blue Bar", "person") == "place"


def test_a_memory_is_linked_only_to_a_person_it_names(owner) -> None:
    from thoughtpins.db import Memory, RawEntry
    from thoughtpins.ingestion.entity_resolution import create_or_get_entity
    from thoughtpins.ingestion.postprocess import _auto_link_entities_to_memories
    from thoughtpins.store import get_session

    texts = [
        "I will call the dentist tomorrow.",
        "Bought groceries at the supermarket.",
        "Will called about the lease.",
        "Jordan sent the photos.",
    ]
    with get_session() as session:
        will = _person(session, owner, "Will")
        _person(session, owner, "Mark")
        _person(session, owner, "Jordan")
        create_or_get_entity(session, "Jordan", "Jordan", "place", user_id=owner)
        entry = RawEntry(user_id=owner, raw_text=" ".join(texts), content_hash="whole-name-links")
        session.add(entry)
        session.flush()
        memories = [Memory(user_id=owner, raw_entry_id=entry.id, memory_type="event", text=text) for text in texts]
        session.add_all(memories)
        session.flush()

        _auto_link_entities_to_memories(session, entry.id)

        links = {memory.text: (memory.subject_entity_id, memory.object_entity_id) for memory in memories}
    assert links == {
        "I will call the dentist tomorrow.": (None, None),
        "Bought groceries at the supermarket.": (None, None),
        "Will called about the lease.": (will.id, None),
        "Jordan sent the photos.": (None, None),
    }
