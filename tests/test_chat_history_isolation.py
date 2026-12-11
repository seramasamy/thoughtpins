"""Each account's chat prompt holds only that account's conversation.

The API keyed the process-wide conversation cache by surface and conversation
("web:main"), with no account in the key. Every request wrote its own history
there and read it back, so two users' requests interleaving between those two
steps could put one user's recent chat into the other's prompt, and the cache
was also written to disk. The API now passes each account's stored history to
the reply directly and leaves the shared cache alone.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

PASSPHRASE = "correct horse battery staple"


def _sign_in(client: TestClient, email: str) -> dict[str, str]:
    assert client.post("/v1/auth/register", json={"email": email, "password": PASSPHRASE}).status_code == 200
    token = client.post("/v1/auth/login", json={"identifier": email, "password": PASSPHRASE}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    client.post("/v1/legal/acceptances", headers=headers, json={"document": "ai_disclosure", "version": "2026-07-13"})
    return headers


def test_a_chat_prompt_never_contains_another_accounts_history(isolated_db, monkeypatch) -> None:
    from thoughtpins.api import app
    from thoughtpins.chat import conversation_state
    from thoughtpins.chat.models import ChatRouteDecision

    prompts: list[list[dict]] = []

    class RecordingLLM:
        def chat(self, messages, **kwargs):
            prompts.append(messages)
            return "A fictional reply."

    monkeypatch.setattr("thoughtpins.chat.reply.get_llm_client", lambda: RecordingLLM())
    monkeypatch.setattr(
        "thoughtpins.chat.engine.route_chat_message",
        lambda text: ChatRouteDecision(route_type="conversation", routed_text=text, classification={}),
    )
    written: list[object] = []
    monkeypatch.setattr(conversation_state, "save_conversation_cache", lambda *a, **k: written.append(1))
    client = TestClient(app)
    alice, bob = _sign_in(client, "alice@example.com"), _sign_in(client, "bob@example.com")

    client.post(
        "/v1/chat", headers=alice, json={"text": "Alice's private plan is QX-ALICE-7.", "conversation_id": "main"}
    )
    # A leftover entry under the shared key, as another request would have written it.
    monkeypatch.setitem(
        conversation_state.CONVERSATION_CACHE, "web:main", [{"role": "user", "content": "QX-ALICE-7 leaked"}]
    )
    client.post("/v1/chat", headers=bob, json={"text": "What did I plan?", "conversation_id": "main"})

    bob_prompt = " ".join(str(m.get("content")) for m in prompts[-1])
    assert "QX-ALICE-7" not in bob_prompt
    assert "What did I plan?" in bob_prompt
    assert written == [], "the API must not write chat history to the shared cache file"
