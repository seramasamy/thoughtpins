"""A correction hides the memory it names and nothing else, and taking it back brings that memory back.

A correction marks the memories it replaces as no longer valid, which takes them
out of recall. Matching the wrong value as a substring, and falling back to the
newest candidates when the context matched nothing, hid unrelated memories:
"Actually it was Tuesday, not Monday" hid the five newest memories mentioning
Monday, and "/correct Al -> Alan" hid "Also bought milk" and "Natalie called".
Deleting the correction, through the API or chat undo, left them hidden.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

MONDAY_MEMORIES = [
    "Gym every Monday morning with Priya",
    "Dentist appointment on Monday the 14th",
    "Called Mom on Monday evening",
    "Lunch with Bob at the Thai place on Monday",
    "Mondays are for laundry",
    "Had the launch review call on Monday",
]
AL_MEMORIES = ["Also bought milk", "Really tired today", "Natalie called", "Sally visited", "Lunch with Al"]


@pytest.fixture
def journal(isolated_db, monkeypatch):
    """An account with the memories above, each saved in its own entry."""
    from thoughtpins.memory import corrections
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    monkeypatch.setattr(corrections, "_refresh_correction_vectors", lambda session, result: None)
    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
    return user_id, _save_memories(user_id, [*MONDAY_MEMORIES, *AL_MEMORIES])


def _save_memories(user_id: str, texts: list[str]) -> dict[str, str]:
    from thoughtpins.db import Memory, RawEntry
    from thoughtpins.store import get_session
    from thoughtpins.utils import hash_text

    ids: dict[str, str] = {}
    with get_session() as session:
        for index, text in enumerate(texts):
            entry = RawEntry(
                user_id=user_id,
                raw_text=text,
                content_hash=hash_text(text),
                processed_status="completed",
                local_date=date(2026, 11, 1 + index),
                created_at_utc=datetime(2026, 11, 1 + index, 9, 0),
            )
            session.add(entry)
            session.flush()
            memory = Memory(user_id=user_id, raw_entry_id=entry.id, memory_type="event", text=text)
            session.add(memory)
            session.flush()
            ids[text] = memory.id
        session.commit()
    return ids


def _correct(user_id: str, text: str):
    from thoughtpins.memory.corrections import store_and_apply_correction
    from thoughtpins.store import get_session

    with get_session() as session:
        return store_and_apply_correction(
            session, text, user_id=user_id, source="web_chat", telegram_chat_id="web:main"
        )


def _hidden(ids: dict[str, str]) -> set[str]:
    from thoughtpins.db import Memory
    from thoughtpins.store import get_session

    with get_session() as session:
        hidden = session.query(Memory.id).filter(Memory.id.in_(ids.values()), Memory.valid_to.is_not(None)).all()
    by_id = {memory_id: text for text, memory_id in ids.items()}
    return {by_id[row[0]] for row in hidden}


def test_a_correction_with_no_usable_context_is_stored_and_hides_nothing(journal) -> None:
    user_id, ids = journal

    result = _correct(user_id, "Actually it was Tuesday, not Monday")

    assert _hidden(ids) == set()
    assert result.superseded_memory_ids == []
    assert len(result.correction_memory_ids) == 1


def test_a_short_wrong_value_matches_whole_words_not_parts_of_other_words(journal) -> None:
    user_id, ids = journal

    _correct(user_id, "Al -> Alan")
    _correct(user_id, "Actually the lunch was with Alan, not Al")

    assert _hidden(ids) == {"Lunch with Al"}


def test_a_specific_context_hides_the_one_memory_it_names(journal) -> None:
    user_id, ids = journal

    result = _correct(user_id, "Actually the launch review was Tuesday, not Monday")

    assert _hidden(ids) == {"Had the launch review call on Monday"}
    assert result.superseded_memory_ids == [ids["Had the launch review call on Monday"]]


def test_a_context_that_shares_one_word_with_a_memory_hides_nothing(journal) -> None:
    user_id, ids = journal
    ids |= _save_memories(user_id, ["Dad called on Monday"])

    _correct(user_id, "Actually Dad's birthday lunch was on Tuesday, not Monday")

    assert _hidden(ids) == set()


def test_a_tie_hides_its_memories_only_when_each_holds_the_whole_context(journal) -> None:
    user_id, ids = journal
    ids |= _save_memories(user_id, ["Dad's birthday on Monday", "Birthday lunch on Monday for Sam"])

    _correct(user_id, "Actually Dad's birthday lunch was on Tuesday, not Monday")
    assert _hidden(ids) == set()

    ids |= _save_memories(user_id, ["Steve's kid is Jeff.", "Steve's kid Jeff turned five."])
    _correct(user_id, "Actually Steve's kid is Geoff, not Jeff")
    assert _hidden(ids) == {"Steve's kid is Jeff.", "Steve's kid Jeff turned five."}


def test_deleting_a_correction_through_the_api_restores_and_reindexes_what_it_hid(journal, monkeypatch) -> None:
    from thoughtpins.api import app

    user_id, ids = journal
    reindexed: list[str] = []
    deleted: list[str] = []
    monkeypatch.setattr(
        "thoughtpins.memory.entry_vectors.index_owned_memories",
        lambda owned: reindexed.extend(memory_id for memory_id, _owner in owned),
    )

    class VectorStore:
        def delete(self, memory_ids):
            deleted.extend(memory_ids)

    monkeypatch.setattr("thoughtpins.memory.vector_store.get_vector_store", lambda: VectorStore())
    result = _correct(user_id, "Actually the launch review was Tuesday, not Monday")
    assert _hidden(ids) == {"Had the launch review call on Monday"}

    response = TestClient(app).delete(f"/v1/entries/{result.raw_entry_id}")

    assert response.status_code == 200
    assert _hidden(ids) == set()
    assert reindexed == [ids["Had the launch review call on Monday"]]
    assert deleted == result.correction_memory_ids


def test_undoing_a_correction_in_chat_restores_what_it_hid(journal, monkeypatch) -> None:
    from thoughtpins.api import app
    from thoughtpins.db import RawEntry
    from thoughtpins.store import get_session

    user_id, ids = journal
    monkeypatch.setattr("thoughtpins.memory.entry_vectors.index_owned_memories", lambda owned: list(owned))
    result = _correct(user_id, "Actually the launch review was Tuesday, not Monday")
    client = TestClient(app)

    pending = client.post("/v1/chat", json={"text": "undo that", "surface": "web", "conversation_id": "main"})
    confirmed = client.post(
        "/v1/chat",
        json={
            "text": "confirm",
            "surface": "web",
            "conversation_id": "main",
            "pending_action_id": pending.json()["metadata"]["pending_action_id"],
            "confirm_action": True,
        },
    )

    assert confirmed.status_code == 200
    assert confirmed.json()["metadata"]["entry_id"] == result.raw_entry_id
    assert _hidden(ids) == set()
    with get_session() as session:
        assert session.get(RawEntry, result.raw_entry_id) is None
