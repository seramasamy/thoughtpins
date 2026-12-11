"""Telegram keeps private entries private, as the web API does.

With PRIVATE_ALLOW_LLM off, the web API refuses private context, but the bot's
confidential mode still sent private entries to the model, `/today` listed them
decrypted, and `/mark_chat` then `/save_last_chat` could turn one into a public
entry. These drive the command handlers with stand-in Telegram objects, so they
need no Telegram package.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

CHAT_ID = "chat-private"


class _Message:
    def __init__(self, chat_id: str = CHAT_ID):
        self.chat_id = chat_id
        self.message_id = 7
        self.from_user = type("User", (), {"id": 42})()
        self.chat = self
        self.replies: list[tuple[str, dict]] = []
        self.documents: list[bytes] = []

    async def send_action(self, action: str) -> None:
        pass

    async def reply_text(self, text: str, **kwargs) -> None:
        self.replies.append((text, kwargs))

    async def reply_document(self, document, **kwargs) -> None:
        self.documents.append(document.read())


class _Update:
    def __init__(self):
        self.message = _Message()


def _context(*args: str):
    return type("Context", (), {"args": list(args)})()


def _set(monkeypatch, key: str, value) -> None:
    from thoughtpins.config import config

    monkeypatch.setattr(config, key, value)
    monkeypatch.setattr(type(config), key, value)


@pytest.fixture
def disclosure(monkeypatch):
    from thoughtpins.bot import disclosure

    path = Path(".tmp") / "test-disclosure" / f"{uuid4().hex}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(disclosure, "_state_path", lambda: path)
    monkeypatch.setattr(disclosure, "_disclosure_state", {})
    monkeypatch.setattr(disclosure, "_pending_confirmation", set())
    _set(monkeypatch, "CONFIDENTIAL_ACCESS_CODE", "local-code")
    return disclosure


def _entry(*, text: str, private: bool, source: str = "telegram", status: str = "completed") -> str:
    from thoughtpins.crypto import encrypt_for_storage
    from thoughtpins.db import RawEntry
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_user_for_telegram
    from thoughtpins.utils import hash_text, local_today

    with get_session() as session:
        user = get_or_create_user_for_telegram(CHAT_ID, session=session)
        entry = RawEntry(
            user_id=user.id,
            raw_text=encrypt_for_storage(text) if private else text,
            content_hash=hash_text(text),
            is_private=private,
            telegram_chat_id=CHAT_ID,
            source=source,
            processed_status=status,
            local_date=local_today(),
            local_time="09:00",
        )
        session.add(entry)
        session.commit()
        return entry.id


def test_confidential_mode_stays_off_while_private_entries_are_kept_from_the_model(disclosure, monkeypatch):
    _set(monkeypatch, "PRIVATE_ALLOW_LLM", False)
    disclosure._disclosure_state[CHAT_ID] = True  # switched on before the setting changed

    assert disclosure.is_disclosure_mode(CHAT_ID) is False
    assert disclosure.try_enable(CHAT_ID, "local-code") is False
    assert "unavailable" in disclosure.start_confirmation(CHAT_ID)
    assert disclosure.is_pending_confirmation(CHAT_ID) is False

    _set(monkeypatch, "PRIVATE_ALLOW_LLM", True)
    assert disclosure.is_disclosure_mode(CHAT_ID) is True
    assert disclosure.try_enable(CHAT_ID, "local-code") is True


async def test_today_lists_private_entries_only_in_confidential_mode(isolated_db, disclosure, monkeypatch):
    from thoughtpins.bot.memory_commands import cmd_today

    _set(monkeypatch, "PRIVATE_ALLOW_LLM", True)
    _entry(text="Lunch with Sam.", private=False)
    _entry(text="The private diagnosis.", private=True)

    standard = _Update()
    await cmd_today(standard, _context())
    assert "Lunch with Sam." in standard.message.replies[0][0]
    assert "The private diagnosis." not in standard.message.replies[0][0]

    disclosure.set_disclosure_mode(CHAT_ID, True)
    confidential = _Update()
    await cmd_today(confidential, _context())
    assert "The private diagnosis." in confidential.message.replies[0][0]


async def test_mark_chat_leaves_a_private_entry_alone(isolated_db):
    from thoughtpins.bot.journal_commands import cmd_mark_chat
    from thoughtpins.db import RawEntry
    from thoughtpins.store import get_session

    entry_id = _entry(text="The private diagnosis.", private=True, status="stored_private")

    update = _Update()
    await cmd_mark_chat(update, _context())

    assert "could not find" in update.message.replies[0][0]
    with get_session() as session:
        assert session.get(RawEntry, entry_id).processed_status == "stored_private"


async def test_save_last_chat_never_saves_a_private_entry_as_public(isolated_db, monkeypatch):
    from thoughtpins.bot import journal_commands
    from thoughtpins.chat.style_memory import CHAT_SOURCE, CHAT_STATUS

    _entry(text="The private diagnosis.", private=True, source=CHAT_SOURCE, status=CHAT_STATUS)
    saved: list[str] = []

    async def process_and_reply(update, text):
        saved.append(text)

    monkeypatch.setattr(journal_commands, "_process_and_reply", process_and_reply)
    update = _Update()
    await journal_commands.cmd_save_last_chat(update, _context())

    assert saved == []
    assert "could not find" in update.message.replies[0][0]


async def test_a_private_save_that_was_a_duplicate_does_not_claim_it_was_stored(monkeypatch):
    from thoughtpins.bot import journal_commands

    monkeypatch.setattr(journal_commands, "process_message", lambda *args, **kwargs: {"type": "duplicate"})
    update = _Update()
    await journal_commands.cmd_private(update, _context("Already", "saved", "publicly."))

    reply = update.message.replies[0][0]
    assert "Private entry stored" not in reply and "Already saved" in reply


async def test_model_answers_go_out_without_link_previews(isolated_db, monkeypatch):
    from thoughtpins.bot import commands, journal_commands

    answer = "Your notes mention https://example.com/report?ref=abc."
    monkeypatch.setattr(journal_commands, "answer_with_llm", lambda *args, **kwargs: answer)
    monkeypatch.setattr(commands, "generate_conversation_reply", lambda **kwargs: answer)
    monkeypatch.setattr(commands, "_remember_conversation_turn", lambda *args, **kwargs: None)

    asked = _Update()
    await journal_commands.cmd_ask(asked, _context("what", "did", "I", "read?"))
    chatted = _Update()
    await commands.handle_conversation(chatted, "what did I read?")

    for update in (asked, chatted):
        text, options = update.message.replies[-1]
        assert answer in text
        assert options.get("disable_web_page_preview") is True


async def test_the_account_export_file_is_removed_once_sent(isolated_db):
    from thoughtpins.bot.journal_commands import cmd_export
    from thoughtpins.config import config

    _entry(text="Lunch with Sam.", private=False)
    update = _Update()
    await cmd_export(update, _context("data"))

    assert len(update.message.documents) == 1 and b"Lunch with Sam." in update.message.documents[0]
    leftover = config.resolve_path(".tmp/telegram-exports") / f"thoughtpins_account_export_{CHAT_ID}.json"
    assert not leftover.exists()


async def test_a_failed_graph_export_does_not_echo_the_exception(isolated_db, monkeypatch):
    from thoughtpins.bot import journal_commands

    def fail(**kwargs):
        raise RuntimeError("could not write /srv/data/graphs/owner-7.html")

    monkeypatch.setattr(journal_commands, "export_all_graphs", fail)
    update = _Update()
    await journal_commands.cmd_graph(update, _context())

    assert all("/srv/data" not in text for text, _ in update.message.replies)


def test_a_telegram_photo_is_still_read_once_the_originals_allowance_is_used(isolated_db, monkeypatch):
    """The cap refused the original, and the uncaught refusal stopped the text being saved too."""
    from thoughtpins.bot import photos
    from thoughtpins.media.attachments import AttachmentStorageFull
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id

    def full(*args, **kwargs):
        raise AttachmentStorageFull("allowance used")

    monkeypatch.setattr(photos, "telegram_user_id", lambda update, session: user_id)
    monkeypatch.setattr(photos, "save_media_attachment", full)

    kept = photos._save_attachment(None, b"fictional image bytes", category="photos", filename="telegram_fixture.jpg")

    assert kept is False
