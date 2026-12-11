from __future__ import annotations

from fastapi.testclient import TestClient


def test_chat_endpoint_replies_and_persists_style_memory(isolated_db, monkeypatch):
    from thoughtpins.api import app
    from thoughtpins.db import RawEntry, User
    from thoughtpins.store import get_session

    class FakeLlm:
        def chat(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
            assert "USER STYLE MEMORY" in messages[0]["content"]
            assert "Friendly & Professional" in messages[0]["content"]
            assert "Casual markers the user uses" not in messages[0]["content"]
            return "Keep in mind this is a demo excerpt, bro - not a complete tally."

    monkeypatch.setattr("thoughtpins.chat.reply.get_llm_client", lambda: FakeLlm())

    client = TestClient(app)
    response = client.post(
        "/v1/chat",
        json={"text": "yo bro whats up", "surface": "web", "conversation_id": "main"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "replied"
    assert body["route_type"] == "chat"
    assert body["reply"] == "Keep in mind this is a demo excerpt - not a complete tally."

    session = get_session()
    try:
        user = session.query(User).one()
        entry = session.query(RawEntry).filter(RawEntry.user_id == user.id).one()
        assert entry.source == "web_chat"
        assert entry.processed_status == "conversation"
        assert entry.telegram_chat_id == "web:main"
        assert entry.raw_text == "yo bro whats up"
        assert "bro" in user.preferences_json["style_profile"]["casual_marker_counts"]
    finally:
        session.close()


def test_a_chat_reply_builds_its_memory_context_once(isolated_db, monkeypatch):
    """The reported context size is the reply's own context, not a second build of it."""
    from thoughtpins.api import app
    from thoughtpins.chat import engine, reply
    from thoughtpins.memory.context_package import build_memory_context_package

    builds: list[str] = []

    def counting_build(*args, **kwargs) -> str:
        builds.append(build_memory_context_package(*args, **kwargs))
        return builds[-1]

    monkeypatch.setattr(reply, "build_memory_context_package", counting_build)
    monkeypatch.setattr(engine, "build_memory_context_package", counting_build)

    class FakeLlm:
        def chat(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
            return "Sounds like a good week."

    monkeypatch.setattr("thoughtpins.chat.reply.get_llm_client", lambda: FakeLlm())

    response = TestClient(app).post(
        "/v1/chat",
        json={"text": "yo bro whats up", "surface": "web", "conversation_id": "main"},
    )

    assert response.status_code == 200
    assert response.json()["route_type"] == "chat"
    assert len(builds) == 1
    assert response.json()["context_size_chars"] == len(builds[0]) > 0


def test_chat_endpoint_only_mirrors_direct_address_when_explicitly_selected(isolated_db, monkeypatch):
    from thoughtpins.api import app

    class FakeLlm:
        def chat(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
            assert "Match My Style" in messages[0]["content"]
            assert "Casual markers the user uses: yo, bro" in messages[0]["content"]
            return "Got it, bro."

    monkeypatch.setattr("thoughtpins.chat.reply.get_llm_client", lambda: FakeLlm())
    client = TestClient(app)
    updated = client.patch("/v1/preferences", json={"response_style": "mirror"})
    assert updated.status_code == 200

    response = client.post(
        "/v1/chat",
        json={"text": "yo bro whats up", "surface": "web", "conversation_id": "main"},
    )

    assert response.status_code == 200
    assert response.json()["reply"] == "Got it, bro."


def test_chat_endpoint_can_force_journal_save(isolated_db, monkeypatch):
    from thoughtpins.api import app
    from thoughtpins.db import RawEntry
    from thoughtpins.utils import hash_text, local_now, utcnow

    def fake_process_message(session, text, **kwargs):
        assert text == "today I met Maya at Koyo"
        assert kwargs["source"] == "web_chat"
        assert kwargs["telegram_chat_id"] == "web:main"
        now_local = local_now()
        session.add(
            RawEntry(
                id="entry-chat-1",
                user_id=kwargs["user_id"],
                created_at_utc=utcnow(),
                local_date=now_local.date(),
                local_time=now_local.strftime("%H:%M"),
                source=kwargs["source"],
                telegram_chat_id=kwargs["telegram_chat_id"],
                raw_text=text,
                content_hash=hash_text(text),
                processed_status="completed",
            )
        )
        session.flush()
        return {
            "type": "journal_stored",
            "entry_id": "entry-chat-1",
            "stats": {"entities": 1, "events": 1, "memories": 2, "relationships": 0},
        }

    monkeypatch.setattr("thoughtpins.chat.engine.process_message", fake_process_message)

    client = TestClient(app)
    response = client.post(
        "/v1/chat",
        json={"text": "journal: today I met Maya at Koyo", "surface": "web", "conversation_id": "main"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["route_type"] == "journal_entry"
    assert body["entry_id"] == "entry-chat-1"
    assert "Captured: 2 memories, 1 entity, 1 event." in body["reply"]


def test_chat_endpoint_returns_confirmation_for_risky_natural_command(isolated_db):
    from thoughtpins.api import app

    client = TestClient(app)
    response = client.post(
        "/v1/chat",
        json={"text": "undo that", "surface": "web", "conversation_id": "main"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "confirmation_required"
    assert body["requires_confirmation"] is True
    assert "confirm undo" in body["confirmation_prompt"]
    assert body["metadata"]["pending_action_id"]


def test_chat_endpoint_persists_conversation_and_messages(isolated_db, monkeypatch):
    from thoughtpins.api import app

    class FakeLlm:
        def chat(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
            return "I can work with that memory."

    monkeypatch.setattr("thoughtpins.chat.reply.get_llm_client", lambda: FakeLlm())

    client = TestClient(app)
    response = client.post(
        "/v1/chat",
        json={"text": "hey can you remember what I said about Koyo?", "surface": "web", "conversation_id": "main"},
    )

    assert response.status_code == 200
    conversation_id = response.json()["metadata"]["conversation_db_id"]

    conversations = client.get("/v1/chat/conversations?surface=web")
    assert conversations.status_code == 200
    assert conversations.json()["items"][0]["id"] == conversation_id
    assert conversations.json()["items"][0]["conversation_key"] == "web:main"

    messages = client.get(f"/v1/chat/conversations/{conversation_id}/messages")
    assert messages.status_code == 200
    items = messages.json()["items"]
    assert [item["role"] for item in items] == ["user", "assistant"]
    assert items[0]["text"] == "hey can you remember what I said about Koyo?"
    assert items[1]["text"] == "I can work with that memory."


def test_chat_pending_action_can_be_confirmed_durably(isolated_db):
    from thoughtpins.api import app
    from thoughtpins.db import RawEntry
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user
    from thoughtpins.utils import hash_text, local_now, utcnow

    session = get_session()
    try:
        user = get_or_create_default_user(session=session)
        now_local = local_now()
        entry = RawEntry(
            user_id=user.id,
            created_at_utc=utcnow(),
            local_date=now_local.date(),
            local_time=now_local.strftime("%H:%M"),
            source="web_chat",
            telegram_chat_id="web:main",
            raw_text="today I wrote the launch memo",
            content_hash=hash_text("undo-test-launch-memo"),
            processed_status="completed",
        )
        session.add(entry)
        session.commit()
        entry_id = entry.id
    finally:
        session.close()

    client = TestClient(app)
    pending_response = client.post(
        "/v1/chat",
        json={"text": "undo that", "surface": "web", "conversation_id": "main"},
    )
    assert pending_response.status_code == 200
    pending_id = pending_response.json()["metadata"]["pending_action_id"]

    confirm_response = client.post(
        "/v1/chat",
        json={
            "text": "confirm",
            "surface": "web",
            "conversation_id": "main",
            "pending_action_id": pending_id,
            "confirm_action": True,
        },
    )
    assert confirm_response.status_code == 200
    body = confirm_response.json()
    assert body["status"] == "undone"
    assert body["metadata"]["entry_id"] == entry_id

    session = get_session()
    try:
        assert session.get(RawEntry, entry_id) is None
    finally:
        session.close()


def test_chat_endpoint_runs_natural_doctor_and_audit(isolated_db, monkeypatch):
    from thoughtpins.api import app
    from thoughtpins.founder import ops as founder_ops
    from thoughtpins.memory import audit as memory_audit

    def fake_doctor(session, *, user_id: str, chat_id: str):
        assert user_id
        assert chat_id == "web:main"
        return "Thought Pins Doctor\nOK database: reachable", True

    class FakeAudit:
        pass

    monkeypatch.setattr(founder_ops, "build_doctor_report", fake_doctor)
    monkeypatch.setattr(memory_audit, "audit_memory_system", lambda session, *, user_id: FakeAudit())
    monkeypatch.setattr(memory_audit, "format_audit_report", lambda report: "Memory Audit\nGrade: A+")

    client = TestClient(app)
    doctor = client.post(
        "/v1/chat",
        json={"text": "run a health check", "surface": "web", "conversation_id": "main"},
    )
    assert doctor.status_code == 200
    doctor_body = doctor.json()
    assert doctor_body["route_type"] == "natural_command"
    assert doctor_body["metadata"]["natural_action"] == "doctor"
    assert doctor_body["metadata"]["doctor_ok"] is True
    assert "Thought Pins Doctor" in doctor_body["reply"]

    audit = client.post(
        "/v1/chat",
        json={"text": "audit my memory system", "surface": "web", "conversation_id": "main"},
    )
    assert audit.status_code == 200
    audit_body = audit.json()
    assert audit_body["route_type"] == "natural_command"
    assert audit_body["metadata"]["natural_action"] == "audit"
    assert "Memory Audit" in audit_body["reply"]


def test_chat_endpoint_runs_source_and_context_diagnostics_naturally(isolated_db, monkeypatch):
    from datetime import datetime, timezone

    from thoughtpins.api import app
    from thoughtpins.db import DocumentChunk, DocumentSource, RawEntry
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user
    from thoughtpins.utils import hash_text

    monkeypatch.setattr(
        "thoughtpins.chat.engine.describe_memory_context_package",
        lambda *args, **kwargs: {
            "configured_mode": "smart",
            "effective_mode": "smart",
            "forced_full": False,
            "include_private": False,
            "active_chars": 1200,
            "prompt_budget_chars": 10000,
            "nav_map_chars": 300,
            "full_context_chars": 5000,
            "full_inline_threshold_chars": 20000,
            "full_context_inline": False,
            "vault_inline": False,
            "sections": [{"title": "QUERY-RELEVANT MEMORY", "chars": 700}],
        },
    )

    session = get_session()
    try:
        user = get_or_create_default_user(session=session)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        raw = RawEntry(
            user_id=user.id,
            created_at_utc=now,
            local_date=now.date(),
            local_time="12:00",
            source="test",
            raw_text="Source fixture.",
            content_hash=hash_text("source fixture"),
            processed_status="processed",
        )
        session.add(raw)
        session.flush()
        doc = DocumentSource(
            user_id=user.id,
            raw_entry_id=raw.id,
            source_type="text",
            title="Memory Systems Essay",
            content_hash=hash_text("memory systems essay"),
            raw_text="A source about memory systems.",
            summary="A short summary about memory systems.",
            status="processed",
            local_date=now.date(),
            access_method="user_paste",
            rights_basis="user_provided",
        )
        session.add(doc)
        session.flush()
        session.add(
            DocumentChunk(
                user_id=user.id,
                document_id=doc.id,
                chunk_index=0,
                text="First source excerpt about retrieval diagnostics.",
            )
        )
        session.commit()
    finally:
        session.close()

    client = TestClient(app)
    source = client.post(
        "/v1/chat",
        json={"text": "show source Memory Systems Essay", "surface": "web", "conversation_id": "main"},
    )
    assert source.status_code == 200
    assert "Source: Memory Systems Essay" in source.json()["reply"]
    assert "retrieval diagnostics" in source.json()["reply"]

    context = client.post(
        "/v1/chat",
        json={
            "text": "show context diagnostics for retrieval diagnostics",
            "surface": "web",
            "conversation_id": "main",
        },
    )
    assert context.status_code == 200
    assert "Context diagnostics" in context.json()["reply"]
    assert "QUERY-RELEVANT MEMORY" in context.json()["reply"]


def test_chat_endpoint_returns_ambiguity_route_hint(isolated_db, monkeypatch):
    from thoughtpins.api import app
    from thoughtpins.bot import commands

    class FakeLlm:
        def chat(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
            return "yeah, let's talk through that thought."

    monkeypatch.setattr(commands, "get_llm_client", lambda: FakeLlm())

    client = TestClient(app)
    response = client.post(
        "/v1/chat",
        json={"text": "I think memory is mostly attention", "surface": "web", "conversation_id": "main"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["route_type"] == "chat"
    assert body["metadata"]["classification"]["type"] == "ambiguous"
    assert "Replying as chat" in body["metadata"]["routing_hint"]


def test_chat_endpoint_natural_mark_that_as_chat_demotes_latest_save(isolated_db):
    from datetime import datetime, timezone

    from thoughtpins.api import app
    from thoughtpins.chat.style_memory import CHAT_STATUS
    from thoughtpins.db import RawEntry
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user
    from thoughtpins.utils import hash_text

    session = get_session()
    try:
        user = get_or_create_default_user(session=session)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        entry = RawEntry(
            user_id=user.id,
            created_at_utc=now,
            local_date=now.date(),
            local_time="12:30",
            source="web_chat",
            telegram_chat_id="web:main",
            raw_text="I think this might have been too casual to save as journal.",
            content_hash=hash_text("mark-chat-fixture"),
            processed_status="completed",
        )
        session.add(entry)
        session.commit()
        entry_id = entry.id
    finally:
        session.close()

    client = TestClient(app)
    response = client.post(
        "/v1/chat",
        json={"text": "that was just chat", "surface": "web", "conversation_id": "main"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "marked_chat"
    assert body["metadata"]["entry_id"] == entry_id

    session = get_session()
    try:
        entry = session.get(RawEntry, entry_id)
        assert entry is not None
        assert entry.processed_status == CHAT_STATUS
    finally:
        session.close()


def _save_chat_entry(user_id: str, text: str, *, hour: int, status: str = "completed", private: bool = False) -> str:
    from datetime import datetime

    from thoughtpins.db import RawEntry
    from thoughtpins.store import get_session
    from thoughtpins.utils import hash_text

    with get_session() as session:
        entry = RawEntry(
            user_id=user_id,
            created_at_utc=datetime(2026, 12, 1, hour, 0),
            source="web_chat",
            telegram_chat_id="web:main",
            raw_text=text,
            content_hash=hash_text(text),
            is_private=private,
            processed_status=status,
        )
        session.add(entry)
        session.commit()
        return entry.id


def _confirm(client: TestClient, text: str):
    pending = client.post("/v1/chat", json={"text": text, "surface": "web", "conversation_id": "main"})
    return client.post(
        "/v1/chat",
        json={
            "text": "confirm",
            "surface": "web",
            "conversation_id": "main",
            "pending_action_id": pending.json()["metadata"]["pending_action_id"],
            "confirm_action": True,
        },
    )


def test_chat_undo_deletes_an_entry_a_background_job_saved(isolated_db):
    """Undo cleared nothing that pointed at the entry, so the job's link failed its foreign key."""
    from thoughtpins.api import app
    from thoughtpins.db import IngestionJob, RawEntry
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
    entry_id = _save_chat_entry(user_id, "The spare key is under the blue pot.", hour=9)
    with get_session() as session:
        job = IngestionJob(
            user_id=user_id,
            source="web_chat",
            raw_text="The spare key is under the blue pot.",
            entry_id=entry_id,
            status="completed",
        )
        session.add(job)
        session.commit()
        job_id = job.id

    response = _confirm(TestClient(app), "undo that")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "undone"
    with get_session() as session:
        assert session.get(RawEntry, entry_id) is None
        job = session.get(IngestionJob, job_id)
        assert (job.entry_id, job.raw_text) == (None, "")


def test_a_queue_outage_while_chat_saves_a_note_still_answers_queued(isolated_db, monkeypatch):
    """The job row is already saved, so a 500 would only make the app send a second copy."""
    from thoughtpins import jobs
    from thoughtpins.api import app
    from thoughtpins.config import config
    from thoughtpins.db import IngestionJob
    from thoughtpins.store import get_session

    for target in (config, type(config)):
        monkeypatch.setattr(target, "PROCESS_ENTRIES_ASYNC", True)

    def broker_down(job_id, user_id=None):
        raise ConnectionError("fixture broker unavailable")

    monkeypatch.setattr(jobs, "enqueue_ingestion_job", broker_down)

    response = TestClient(app).post(
        "/v1/chat",
        json={"text": "journal: Walked to the lake with Maya.", "surface": "web", "conversation_id": "main"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "queued"
    with get_session() as session:
        assert session.get(IngestionJob, body["job_id"]).status == "retry"


def test_that_was_just_chat_and_save_that_leave_private_entries_alone(isolated_db, monkeypatch):
    """Demoting a private entry, or saving it again as a journal turn, would make its text ordinary."""
    from thoughtpins.api import app
    from thoughtpins.chat.style_memory import CHAT_STATUS
    from thoughtpins.crypto import maybe_decrypt_text
    from thoughtpins.db import RawEntry
    from thoughtpins.llm import ExtractedMemory, ExtractionResult
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    monkeypatch.setattr(
        "thoughtpins.ingestion.pipeline.extract_from_entry",
        lambda text, local_datetime: ExtractionResult(memories=[ExtractedMemory(memory_type="event", text=text)]),
    )
    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
    journal_id = _save_chat_entry(user_id, "Booked the flights for March.", hour=8)
    _save_chat_entry(user_id, "Thinking about painting the hallway green.", hour=9, status=CHAT_STATUS)
    private_id = _save_chat_entry(user_id, "A private note.", hour=10, status="stored_private", private=True)
    _save_chat_entry(user_id, "A private chat turn.", hour=11, status=CHAT_STATUS, private=True)
    client = TestClient(app)

    marked = client.post("/v1/chat", json={"text": "that was just chat", "surface": "web", "conversation_id": "main"})
    saved = client.post("/v1/chat", json={"text": "save that", "surface": "web", "conversation_id": "main"})

    assert marked.json()["metadata"]["entry_id"] == journal_id
    with get_session() as session:
        assert session.get(RawEntry, private_id).processed_status == "stored_private"
        saved_entry = session.get(RawEntry, saved.json()["entry_id"])
        assert maybe_decrypt_text(saved_entry.raw_text) == "Thinking about painting the hallway green."


def test_that_was_just_chat_removes_the_facts_the_entry_added_to_a_person(isolated_db, monkeypatch):
    """Demotion deleted the entry's mentions but left its facts on the person, still shown and sent to the model."""
    from thoughtpins.api import app
    from thoughtpins.db import Entity
    from thoughtpins.ingestion.pipeline import process_message
    from thoughtpins.llm import EntityAttribute, ExtractedEntity, ExtractedMemory, ExtractionResult
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    class NoTypeCorrections:
        def chat(self, *args, **kwargs):
            return '{"corrections": []}'

    maya = ExtractedEntity(
        surface_name="Maya", type="person", attributes=[EntityAttribute(key="works_at", value="Acme")]
    )
    monkeypatch.setattr(
        "thoughtpins.ingestion.pipeline.extract_from_entry",
        lambda text, local_datetime: ExtractionResult(
            entities=[maya], memories=[ExtractedMemory(memory_type="fact", text=text)]
        ),
    )
    monkeypatch.setattr("thoughtpins.ingestion.extraction.get_llm_client", lambda: NoTypeCorrections())
    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
        process_message(
            session, "Maya works at Acme now.", user_id=user_id, telegram_chat_id="web:main", force_journal=True
        )

    response = TestClient(app).post(
        "/v1/chat", json={"text": "that was just chat", "surface": "web", "conversation_id": "main"}
    )

    assert response.json()["status"] == "marked_chat"
    with get_session() as session:
        person = session.query(Entity).filter(Entity.user_id == user_id, Entity.canonical_name == "Maya").one()
        assert person.attributes_json == []


def test_undoing_a_private_entry_does_not_repeat_its_text_into_chat_history(isolated_db):
    from thoughtpins.api import app
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user

    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
    _save_chat_entry(
        user_id, "Private: the test results came back clear.", hour=9, private=True, status="stored_private"
    )

    response = _confirm(TestClient(app), "undo that")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "undone"
    assert "test results" not in response.text


def _remember(text: str) -> None:
    from datetime import date

    from thoughtpins.db import Memory, RawEntry
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user
    from thoughtpins.utils import hash_text

    with get_session() as session:
        user_id = get_or_create_default_user(session=session).id
        entry = RawEntry(user_id=user_id, raw_text=text, content_hash=hash_text(text), processed_status="completed")
        session.add(entry)
        session.flush()
        session.add(
            Memory(user_id=user_id, raw_entry_id=entry.id, memory_type="event", text=text, local_date=date.today())
        )
        session.commit()


class _ProviderDown(RuntimeError):
    status_code = 503


def test_ask_answers_from_saved_memory_when_the_model_provider_is_down(isolated_db, monkeypatch):
    from thoughtpins.api import app

    class DownLlm:
        def chat(self, *args, **kwargs):
            raise _ProviderDown("upstream unavailable")

    monkeypatch.setattr("thoughtpins.chat.memory_answer.get_llm_client", lambda: DownLlm())
    _remember("Walked the harbour with Priya.")

    response = TestClient(app).get("/v1/ask", params={"q": "When did I walk the harbour?"})

    assert response.status_code == 200, response.text
    assert "Walked the harbour with Priya." in response.json()["answer"]


def test_ask_still_reports_a_failure_that_is_not_an_outage(isolated_db, monkeypatch):
    from thoughtpins.api import app

    class BrokenLlm:
        def chat(self, *args, **kwargs):
            raise TypeError("a bug, not an outage")

    monkeypatch.setattr("thoughtpins.chat.memory_answer.get_llm_client", lambda: BrokenLlm())

    response = TestClient(app, raise_server_exceptions=False).get("/v1/ask", params={"q": "Anything?"})

    assert response.status_code == 500
