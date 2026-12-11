"""Names and words match whole, and user text never acts as a LIKE pattern.

Each case here was a substring or wildcard match that pulled in unrelated
evidence: the word "project" in a question named every project, "Tom" matched
"Tomorrow", a person lookup for "Al" returned Natalie, and a query of four
underscores matched every memory.
"""

from __future__ import annotations

import random
import re
import time
from datetime import date, datetime

import pytest

from thoughtpins.db import Entity, Memory, RawEntry
from thoughtpins.memory.search_types import SearchResult
from thoughtpins.store import get_session
from thoughtpins.users import get_or_create_user_for_telegram
from thoughtpins.utils import hash_text


def _entry(session, user_id: str, text: str) -> RawEntry:
    entry = RawEntry(
        user_id=user_id,
        raw_text=text,
        content_hash=hash_text(f"{user_id}-{text}"),
        local_date=date(2026, 12, 1),
        is_private=False,
    )
    session.add(entry)
    session.flush()
    return entry


def test_an_entity_type_word_does_not_match_every_entity_of_that_type(isolated_db):
    from thoughtpins.memory.search_analysis import _tokens
    from thoughtpins.memory.search_support import _matched_entity_ids

    session = get_session()
    try:
        user = get_or_create_user_for_telegram("entity-type-match", session=session)
        atlas = Entity(user_id=user.id, type="project", canonical_name="Project Atlas")
        others = [
            Entity(user_id=user.id, type="project", canonical_name="Website redesign"),
            Entity(user_id=user.id, type="project", canonical_name="Garden shed"),
            Entity(user_id=user.id, type="person", canonical_name="Priya"),
        ]
        session.add_all([atlas, *others])
        session.commit()

        matched = _matched_entity_ids(session, _tokens("which project am I behind on"), user_id=user.id)
    finally:
        session.close()

    assert matched == [atlas.id]


def test_the_query_relevant_fallback_matches_whole_words():
    from thoughtpins.memory.context_package import _rank_memories_for_query

    def memory(text: str, day: int) -> Memory:
        return Memory(
            id=f"m{day}",
            text=text,
            memory_type="event",
            local_date=date(2026, 12, day),
            created_at_utc=datetime(2026, 12, day),
        )

    tomorrow = memory("Tomorrow I start the custom shelf", 2)
    said = memory("Tom said the shelf was crooked", 1)

    assert _rank_memories_for_query([tomorrow, said], "What did Tom say?") == [said]


@pytest.mark.parametrize(
    ("name", "found"),
    [
        ("Al", None),
        ("%", None),
        ("_", None),
        ("Natalie Col_", None),
        ("natalie", "Natalie Cole"),
        ("Cole", "Natalie Cole"),
        ("Al Green", "Al Green"),
    ],
)
def test_person_lookup_matches_whole_names_and_treats_wildcards_literally(isolated_db, name: str, found: str | None):
    from thoughtpins.memory.store import MemoryStore

    session = get_session()
    try:
        user = get_or_create_user_for_telegram("person-lookup", session=session)
        session.add(Entity(user_id=user.id, type="person", canonical_name="Natalie Cole"))
        if found == "Al Green":
            session.add(Entity(user_id=user.id, type="person", canonical_name="Al Green"))
        session.commit()

        entity = MemoryStore(session, user_id=user.id).get_entity_by_name(name, "person")
    finally:
        session.close()

    assert (entity.canonical_name if entity else None) == found


def test_the_exact_phrase_channel_treats_wildcards_literally(isolated_db):
    from thoughtpins.memory.search import _collect_exact_phrase

    session = get_session()
    try:
        user = get_or_create_user_for_telegram("exact-phrase-wildcards", session=session)
        entry = _entry(session, user.id, "fixture")
        lunch = Memory(user_id=user.id, raw_entry_id=entry.id, memory_type="event", text="Lunch with Sam")
        deposit = Memory(user_id=user.id, raw_entry_id=entry.id, memory_type="event", text="Paid a 50% deposit")
        session.add_all([lunch, deposit])
        session.commit()

        def exact(query: str) -> set[str]:
            results: dict[str, SearchResult] = {}
            _collect_exact_phrase(session, results, query, user_id=user.id, include_private=False, limit=10)
            return set(results)

        underscores, percent = exact("____"), exact("50% deposit")
    finally:
        session.close()

    assert underscores == set()
    assert percent == {deposit.id}


@pytest.mark.parametrize(
    ("predicate", "is_place"),
    [
        ("father_of", False),
        ("dating", False),
        ("works_with", False),
        ("lives_at", True),
        ("located_in", True),
        ("visited", True),
    ],
)
def test_only_a_whole_word_in_a_relationship_label_is_place_evidence(predicate: str, is_place: bool):
    from thoughtpins.memory.social_relevance import FACET_PLACE, candidate_facets

    result = SearchResult(
        memory_id="m1",
        text="Dad",
        memory_type="relationship",
        local_date="",
        confidence="observed_by_user",
        sensitivity="personal",
        source_entry_id="e1",
        predicate=predicate,
    )

    assert (FACET_PLACE in candidate_facets(result)) is is_place


# --- Context diagnostics heading scan ------------------------------------------------

_OLD_HEADING = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)


def test_section_stats_stay_fast_on_a_long_line_of_spaces():
    """The old pattern took seconds here and grew with the square of the line."""
    from thoughtpins.memory.context_package import _context_section_stats

    text = "## RAW ENTRY EXCERPTS\n- note\n## a" + " " * 20_000 + "b\n## NEXT\nbody"

    started = time.perf_counter()
    stats = _context_section_stats(text)

    assert time.perf_counter() - started < 0.5
    assert [section["title"] for section in stats] == ["RAW ENTRY EXCERPTS", "a" + " " * 20_000 + "b", "NEXT"]


def test_section_stats_match_the_old_pattern_on_rendered_text():
    """Rendered context never ends in whitespace; on such text both patterns agree."""
    from thoughtpins.memory.context_package import _SECTION_HEADING_RE

    pieces = ["#", "##", "## ", " ", "\t", "\n", "\r", "\xa0", "\u2003", "title", "a b", "###"]
    rng = random.Random(20261210)
    for _ in range(20_000):
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 25))).rstrip()
        old = [(match.span(), match.group(1)) for match in _OLD_HEADING.finditer(text)]
        new = [(match.span(), match.group(1)) for match in _SECTION_HEADING_RE.finditer(text)]
        assert new == old, repr(text)
