"""Properties hybrid retrieval has to hold regardless of which channel breaks.

A hybrid retriever earns its name by losing a channel gracefully. These tests
assert the three things that were previously untrue: the session is released on
every path, one failing provider costs recall rather than the whole query, and
candidate identities are reproducible across processes.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from thoughtpins.memory import search as search_module
from thoughtpins.memory.search import _stable_key, search


class RecordingSession:
    """A stand-in that reports whether it was closed."""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def owned_session(monkeypatch) -> RecordingSession:
    """Make `search` open its own session so ownership is under test."""
    session = RecordingSession()
    monkeypatch.setattr(search_module, "get_session", lambda: session)
    monkeypatch.setattr(search_module, "_attach_user_importance", lambda *a, **k: None)
    monkeypatch.setattr(search_module, "rerank_results", lambda candidates, **k: list(candidates))
    return session


def _break_every_channel(monkeypatch) -> None:
    def explode(*args, **kwargs):
        raise RuntimeError("provider down")

    for name in (
        "_memory_query",
        "_token_search_memories",
        "_graph_memory_expansion",
        "_document_title_search",
        "_raw_entry_search",
        "graph_search_hits",
        "get_vector_store",
    ):
        monkeypatch.setattr(search_module, name, explode)


# ------------------------------------------------------------------- ownership


def test_a_session_this_call_opened_is_closed(owned_session, monkeypatch):
    _break_every_channel(monkeypatch)
    search("anything")
    assert owned_session.closed


def test_the_session_is_closed_even_when_a_channel_raises(owned_session, monkeypatch):
    """The original code closed on the success path only, so a raising channel
    leaked the connection — under load, the pool."""
    _break_every_channel(monkeypatch)

    def explode_late(*args, **kwargs):
        raise RuntimeError("ranking blew up")

    monkeypatch.setattr(search_module, "rerank_results", explode_late)

    with pytest.raises(RuntimeError):
        search("anything")
    assert owned_session.closed, "session leaked when ranking raised"


def test_a_caller_supplied_session_is_left_open(monkeypatch):
    """Closing a session we were handed would break the caller's transaction."""
    caller_session = RecordingSession()
    monkeypatch.setattr(search_module, "_attach_user_importance", lambda *a, **k: None)
    monkeypatch.setattr(search_module, "rerank_results", lambda candidates, **k: list(candidates))
    _break_every_channel(monkeypatch)

    search("anything", session=caller_session)
    assert not caller_session.closed


# ----------------------------------------------------------------- degradation


def test_every_channel_failing_still_returns_an_answer(owned_session, monkeypatch):
    """Fewer candidates is a worse answer. Raising is no answer at all."""
    _break_every_channel(monkeypatch)
    assert search("what did I decide") == []


def test_one_failing_channel_does_not_hide_the_others(owned_session, monkeypatch):
    """Only the vector channel used to be guarded; the rest took the query down."""
    from thoughtpins.memory.search_types import SearchResult

    survivor = SearchResult(
        memory_id="m1",
        text="the copper lantern",
        memory_type="event",
        local_date="2026-01-01",
        confidence="observed_by_user",
        sensitivity="personal",
        source_entry_id="e1",
        score=0.5,
    )

    _break_every_channel(monkeypatch)
    monkeypatch.setattr(
        search_module,
        "_token_search_memories",
        lambda *a, **k: [(type("M", (), {"id": "m1"})(), 0.5)],
    )
    monkeypatch.setattr(search_module, "_mem_to_result", lambda *a, **k: survivor)

    results = search("lantern")
    assert [r.memory_id for r in results] == ["m1"]


def test_database_failure_is_not_reported_as_empty_memory(owned_session, monkeypatch):
    import traceback

    from sqlalchemy.exc import OperationalError

    from thoughtpins.memory.search_types import SearchUnavailable

    reached_later_channel = []

    def database_failure(*args, **kwargs):
        raise OperationalError("SELECT synthetic private text", {}, RuntimeError("database unavailable"))

    monkeypatch.setattr(search_module, "_collect_exact_phrase", database_failure)
    monkeypatch.setattr(search_module, "_collect_keyword", lambda *a, **k: reached_later_channel.append(True))
    with pytest.raises(SearchUnavailable, match="OperationalError") as failure:
        search("lantern")
    assert "SELECT synthetic private text" not in "".join(traceback.format_exception(failure.value))
    assert not reached_later_channel
    assert owned_session.closed


def test_failed_database_transaction_is_left_for_its_owner(isolated_db, monkeypatch):
    from sqlalchemy import text

    from thoughtpins.memory.search_types import SearchUnavailable
    from thoughtpins.store import get_session

    def bad_statement(session, *args, **kwargs):
        session.execute(text("SELECT * FROM synthetic_table_that_does_not_exist"))

    monkeypatch.setattr(search_module, "_collect_exact_phrase", bad_statement)
    with get_session() as session:
        with pytest.raises(SearchUnavailable):
            search("lantern", session=session)
        # Search must not silently commit, roll back or close a caller's unit
        # of work, even when PostgreSQL marks that transaction as aborted.
        assert session.in_transaction()
        session.rollback()
        assert session.scalar(text("SELECT 1")) == 1


def test_provider_failure_warning_does_not_include_source_text(owned_session, monkeypatch):
    from loguru import logger

    messages = []

    def private_exception(*args, **kwargs):
        raise RuntimeError("synthetic private journal sentence")

    _break_every_channel(monkeypatch)
    monkeypatch.setattr(search_module, "get_vector_store", private_exception)
    sink = logger.add(lambda message: messages.append(str(message)))
    try:
        assert search("lantern") == []
    finally:
        logger.remove(sink)
    assert any("vector unavailable: RuntimeError" in message for message in messages)
    assert all("synthetic private journal sentence" not in message for message in messages)


# ---------------------------------------------------------------- determinism


def test_capped_entity_and_relationship_scans_are_ordered(isolated_db):
    """Past its cap, an unordered LIMIT lets the database choose which entities
    and relationships a search walks, so the same query could differ run to run."""
    from datetime import date

    from sqlalchemy import event

    from thoughtpins.db import Entity, Memory, RawEntry, Relationship
    from thoughtpins.memory.search_support import _graph_memory_expansion
    from thoughtpins.store import get_engine, get_session
    from thoughtpins.users import get_or_create_user_for_telegram

    session = get_session()
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_args) -> None:
        statements.append(" ".join(statement.split()))

    try:
        user = get_or_create_user_for_telegram("ordered-caps", session=session)
        priya = Entity(user_id=user.id, type="person", canonical_name="Priya")
        ben = Entity(user_id=user.id, type="person", canonical_name="Ben")
        entry = RawEntry(
            user_id=user.id, raw_text="Priya and Ben", content_hash="ordered-caps", local_date=date(2026, 12, 1)
        )
        session.add_all([priya, ben, entry])
        session.flush()
        session.add_all(
            [
                Relationship(
                    user_id=user.id,
                    source_entity_id=priya.id,
                    target_entity_id=ben.id,
                    relation_type="friend_of",
                    raw_entry_id=entry.id,
                ),
                Memory(
                    user_id=user.id, raw_entry_id=entry.id, memory_type="event", text="Ben", subject_entity_id=ben.id
                ),
            ]
        )
        session.commit()

        event.listen(get_engine(), "before_cursor_execute", record)
        try:
            hits = _graph_memory_expansion(
                session, "what about Priya", user_id=user.id, include_private=False, limit=10
            )
        finally:
            event.remove(get_engine(), "before_cursor_execute", record)
    finally:
        session.close()

    assert hits, "the walk from Priya should reach the memory about Ben"
    entity_scans = [statement for statement in statements if "FROM entities" in statement and "LIMIT" in statement]
    edge_scans = [statement for statement in statements if "FROM relationships" in statement and "LIMIT" in statement]
    assert entity_scans and edge_scans
    assert all("ORDER BY" in statement for statement in entity_scans + edge_scans)


def test_a_candidate_key_is_stable_within_a_process():
    assert _stable_key("graph", "Maya mentioned the festival") == _stable_key("graph", "Maya mentioned the festival")


def test_different_text_gets_a_different_key():
    assert _stable_key("graph", "Maya") != _stable_key("graph", "Nora")


def test_a_candidate_key_is_stable_across_processes():
    """The reason this exists: str hashing is salted per interpreter, so the
    previous key gave graph evidence one identity in the API and another in the
    worker. Two fresh interpreters must agree."""
    program = (
        "import sys; sys.path.insert(0, 'src');"
        "from thoughtpins.memory.search import _stable_key;"
        "print(_stable_key('graph', 'Maya mentioned the festival'))"
    )
    seen = {
        subprocess.run(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-c", program],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        for _ in range(3)
    }
    assert len(seen) == 1, f"candidate identity differed across processes: {seen}"


def test_the_builtin_hash_this_replaced_really_is_unstable():
    """Guards the premise. If CPython ever made str hashing stable by default
    this test fails and the fix above can be revisited rather than cargo-culted."""
    program = "print(hash('Maya mentioned the festival'))"
    seen = {
        subprocess.run(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-c", program],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        for _ in range(5)
    }
    assert len(seen) > 1, "str hashing appears stable; revisit _stable_key's rationale"
