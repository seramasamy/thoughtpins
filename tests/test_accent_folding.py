"""Keyword matching reads accented names as their plain spelling.

The lexical tokenizers only match ``[a-z0-9]``, so "José" became "jos" and
"Zoë" produced no token at all: a journal full of accented names lost its
keyword, entity and identity matching, which is all that is left when the
embedding provider is unavailable. One shared fold now strips accents first.
ASCII text must tokenize exactly as before, because the published retrieval
study ranks ASCII corpora with these tokenizers.
"""

from __future__ import annotations

import random
import re
import string

import pytest

from thoughtpins.memory import social_relevance
from thoughtpins.memory.query_terms import QUERY_STOP_WORDS, context_tokens, fallback_tokens, fold_for_matching
from thoughtpins.memory.search_analysis import _token_score, _token_sequence, _tokens
from thoughtpins.memory.search_types import _STOP_WORDS, _TOKEN_RE


@pytest.mark.parametrize(
    ("text", "folded"),
    [
        ("José", "jose"),
        ("Zoë", "zoe"),
        ("Müller", "muller"),
        ("Möller", "moller"),
        ("Straße", "strasse"),
        ("İstanbul", "istanbul"),
        ("\ufb01nance", "finance"),
        ("Jose\u0301", "jose"),
    ],
)
def test_accents_and_case_fold_to_plain_lowercase(text: str, folded: str):
    assert fold_for_matching(text) == folded


def test_an_accented_name_matches_its_plain_spelling_both_ways():
    assert _token_score("Dinner with José", _tokens("Jose")) > 0
    assert _token_score("Dinner with Jose", _tokens("José")) > 0
    assert context_tokens("José García") == {"jose", "garcia"}
    assert social_relevance._tokens("Zoë") == {"zoe"}
    assert fallback_tokens("Zoë's café") == {"zoe", "cafe"}


def test_similar_accented_names_stay_distinct():
    assert _tokens("Müller") == {"muller"}
    assert _tokens("Möller") == {"moller"}
    assert _tokens("René") != _tokens("Renée")


def test_scripts_without_a_latin_form_still_produce_no_tokens():
    """A known limit: Chinese or Cyrillic names are left to vector search."""
    assert _tokens("王伟") == set()
    assert _tokens("Саша") == set()


# --- ASCII text is untouched: each tokenizer against its previous body -------------


def _old_token_sequence(text: str) -> tuple[str, ...]:
    return tuple(token for token in _TOKEN_RE.findall((text or "").lower()) if token not in _STOP_WORDS)


def _old_context_tokens(text: str) -> set[str]:
    return {
        token for token in re.findall(r"[a-z0-9][a-z0-9_-]{2,}", (text or "").lower()) if token not in QUERY_STOP_WORDS
    }


def _old_fallback_tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(token) > 2 and token not in QUERY_STOP_WORDS
    }


def _old_social_tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9][a-z0-9_-]{1,}", text.lower()))


def _ascii_texts(count: int) -> list[str]:
    rng = random.Random(20261210)
    words = ["Harbour", "MARKET", "q3-plan", "v2_notes", "Priya's", "the", "AND", "x", "7pm", "co-worker", "--"]
    alphabet = string.printable
    texts = ["", " ", "A", "Tom said: 'Tomorrow, then.'"]
    for _ in range(count):
        if rng.random() < 0.5:
            texts.append("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 80))))
        else:
            texts.append(" ".join(rng.choice(words) for _ in range(rng.randint(0, 15))))
    return texts


def test_ascii_text_tokenizes_exactly_as_before():
    for text in _ascii_texts(3000):
        assert fold_for_matching(text) == text.lower()
        assert _token_sequence(text) == _old_token_sequence(text), text
        assert context_tokens(text) == _old_context_tokens(text), text
        assert fallback_tokens(text) == _old_fallback_tokens(text), text
        assert social_relevance._tokens(text) == _old_social_tokens(text), text


# --- End to end ---------------------------------------------------------------------


def test_keyword_search_finds_an_accented_name_from_its_plain_spelling(isolated_db):
    from datetime import date

    from thoughtpins.db import Memory, RawEntry
    from thoughtpins.memory.search_support import _token_search_memories
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_user_for_telegram
    from thoughtpins.utils import hash_text

    session = get_session()
    try:
        user = get_or_create_user_for_telegram("accent-search", session=session)
        entry = RawEntry(
            user_id=user.id,
            raw_text="Dinner with José at the harbour",
            content_hash=hash_text("accent-search"),
            local_date=date(2026, 12, 1),
            is_private=False,
        )
        session.add(entry)
        session.flush()
        memory = Memory(
            user_id=user.id, raw_entry_id=entry.id, memory_type="event", text="Dinner with José at the harbour"
        )
        session.add(memory)
        session.commit()

        hits = _token_search_memories(session, "when did I see Jose", user_id=user.id, include_private=False, limit=5)
    finally:
        session.close()

    assert [hit.id for hit, _score in hits] == [memory.id]


def test_an_accented_query_still_reaches_memories_older_than_the_recent_window(isolated_db, monkeypatch):
    """Older memories are found through a database probe, which needs the word as stored."""
    from datetime import date, timedelta

    from thoughtpins.config import config
    from thoughtpins.db import Memory, RawEntry
    from thoughtpins.memory.search_support import _token_search_memories
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_user_for_telegram
    from thoughtpins.utils import hash_text

    monkeypatch.setattr(config, "MEMORY_HYBRID_KEYWORD_CANDIDATES", 100)
    session = get_session()
    try:
        user = get_or_create_user_for_telegram("accent-window", session=session)
        oldest = date(2025, 1, 1)
        for day in range(121):
            text = "Lunch with François by the canal" if day == 0 else f"Walked the dog, day {day}"
            entry = RawEntry(
                user_id=user.id,
                raw_text=text,
                content_hash=hash_text(f"accent-window-{day}"),
                local_date=oldest + timedelta(days=day),
                is_private=False,
            )
            session.add(entry)
            session.flush()
            session.add(
                Memory(
                    user_id=user.id,
                    raw_entry_id=entry.id,
                    memory_type="event",
                    text=text,
                    local_date=oldest + timedelta(days=day),
                )
            )
        session.commit()

        hits = _token_search_memories(session, "what about François", user_id=user.id, include_private=False, limit=5)
        found = [hit.text for hit, _score in hits]
    finally:
        session.close()

    assert "Lunch with François by the canal" in found
