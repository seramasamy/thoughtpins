"""Reopening a long chat shows where it left off, not how it began.

The web app restores the thread from one page of messages. Pages counted from
the first turn, so after about fifty exchanges a reload showed the oldest turns
and the recent ones could not be seen. ``latest=true`` counts pages back from
the newest turn; the default is unchanged for clients that page forward.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

CONVERSATION = "paging-conversation"


def _seed_turns(count: int) -> None:
    from thoughtpins.db import ChatConversation, ChatMessage
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    session = get_session()
    try:
        user = get_or_create_default_user(session=session)
        session.add(ChatConversation(id=CONVERSATION, user_id=user.id, conversation_key="web:main", surface="web"))
        start = datetime(2026, 12, 1, 9, 0)
        for number in range(1, count + 1):
            session.add(
                ChatMessage(
                    id=f"turn-{number:02d}",
                    user_id=user.id,
                    conversation_id=CONVERSATION,
                    role="user" if number % 2 else "assistant",
                    text=f"turn {number}",
                    created_at_utc=start + timedelta(minutes=number),
                )
            )
        session.commit()
    finally:
        session.close()


def _page(client: TestClient, query: str) -> dict:
    response = client.get(f"/v1/chat/conversations/{CONVERSATION}/messages?{query}")
    assert response.status_code == 200, response.text
    return response.json()


def test_the_latest_page_holds_the_newest_turns_in_the_order_they_happened(isolated_db):
    from thoughtpins.api import app

    _seed_turns(5)
    body = _page(TestClient(app), "limit=2&latest=true")

    assert [item["text"] for item in body["items"]] == ["turn 4", "turn 5"]
    assert body["has_next"] is True
    assert body["total"] == 5


def test_paging_back_from_the_latest_page_reaches_every_older_turn_once(isolated_db):
    from thoughtpins.api import app

    _seed_turns(5)
    client = TestClient(app)
    first = _page(client, "limit=2&latest=true")
    second = _page(client, f"limit=2&latest=true&cursor={first['next_cursor']}")
    third = _page(client, f"limit=2&latest=true&cursor={second['next_cursor']}")

    assert [item["text"] for item in second["items"]] == ["turn 2", "turn 3"]
    assert [item["text"] for item in third["items"]] == ["turn 1"]
    assert third["has_next"] is False
    assert third["next_cursor"] is None
    assert [item["text"] for item in _page(client, "limit=2&latest=true&page=2")["items"]] == ["turn 2", "turn 3"]


def test_without_latest_pages_still_start_from_the_first_turn(isolated_db):
    from thoughtpins.api import app

    _seed_turns(5)
    client = TestClient(app)
    first = _page(client, "limit=2")
    second = _page(client, f"limit=2&cursor={first['next_cursor']}")

    assert [item["text"] for item in first["items"]] == ["turn 1", "turn 2"]
    assert [item["text"] for item in second["items"]] == ["turn 3", "turn 4"]
