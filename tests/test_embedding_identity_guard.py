"""A dedicated encoder's identity names its vector collection; a mismatch is refused, never resized.

Vectors from two encoders are not comparable even at equal dimension. Changing
the hosted model (or the local weights, preprocessing or runtime) must leave the
old vectors unserved and the memories missing, so the repair sweep reindexes
them, instead of answering new queries from old vectors.
"""

from __future__ import annotations

from typing import Any

import pytest

DIMENSION = 3


@pytest.fixture
def hosted(monkeypatch, tmp_path):
    """EMBEDDING_PROVIDER=openai on local Qdrant, with a deterministic stand-in for the provider."""
    pytest.importorskip("qdrant_client")
    from thoughtpins.config import config

    def configure(**settings) -> None:
        for target in (config, type(config)):
            for key, value in settings.items():
                monkeypatch.setattr(target, key, value)

    configure(
        EMBEDDING_PROVIDER="openai",
        OPENAI_EMBEDDING_MODEL="text-embedding-3-small",
        OPENAI_EMBEDDING_DIMENSIONS=DIMENSION,
        VECTOR_MODE="qdrant_local",
        QDRANT_PATH=str(tmp_path / "qdrant"),
    )
    state: dict[str, Any] = {"calls": 0, "fail": False}

    def embed(texts: list[str]) -> list[list[float]]:
        state["calls"] += 1
        if state["fail"]:
            raise ConnectionError("provider unavailable")
        return [[1.0, float(len(text) % 5), 2.0] for text in texts]

    monkeypatch.setattr("thoughtpins.memory.vector_store._embed_openai", embed)
    state["configure"] = configure
    return state


def _store():
    from thoughtpins.memory.vector_store import VectorStore

    store = VectorStore()
    store.initialize()
    return store


def test_the_collection_is_named_by_embedding_identity(hosted):
    store = _store()
    try:
        identity = store._encoder.identity
        assert store._collection_name == f"journal_memories_{DIMENSION}_{identity[:16]}"
        store.add(["memory"], ["Walked the harbour market"], [{"user_id": "owner"}])
        assert [hit["id"] for hit in store.search("Walked the harbour market", user_id="owner")] == ["memory"]
    finally:
        store.close()


def test_a_changed_encoder_serves_none_of_the_old_vectors_and_reports_them_missing(hosted):
    store = _store()
    try:
        store.add(["memory"], ["Walked the harbour market"], [{"user_id": "owner"}])
        before = store._collection_name
    finally:
        store.close()

    # Same dimension, different model: the dimension guard alone would mix them.
    hosted["configure"](OPENAI_EMBEDDING_MODEL="text-embedding-3-large")
    store = _store()
    try:
        assert store._collection_name != before
        assert store.search("Walked the harbour market", user_id="owner") == []
        # missing_ids is what the repair sweep reindexes from.
        assert store.missing_ids(["memory"]) == ["memory"]
        store.add(["memory"], ["Walked the harbour market"], [{"user_id": "owner"}])
        assert store.missing_ids(["memory"]) == []
        # Deletion still reaches the retired collection, which holds the memory's text.
        store.delete(["memory"])
        backend = store._require_object_backend()
        assert all(backend.count(collection_name=name).count == 0 for name in store._qdrant_collection_names())
    finally:
        store.close()


def test_a_mismatched_index_is_refused_and_the_store_is_closed(hosted, tmp_path):
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, VectorParams

    from thoughtpins.memory import vector_store
    from thoughtpins.memory.embeddings import EmbeddingUnavailable

    store = _store()
    name = store._collection_name
    store.close()
    client = QdrantClient(path=str(tmp_path / "qdrant"))
    client.delete_collection(collection_name=name)
    client.create_collection(collection_name=name, vectors_config=VectorParams(size=5, distance=Distance.COSINE))
    client.close()

    vector_store.close_vector_store()
    with pytest.raises(EmbeddingUnavailable, match="controlled reindex"):
        vector_store.get_vector_store()
    # The failed store released local Qdrant's storage lock instead of leaking it.
    QdrantClient(path=str(tmp_path / "qdrant")).close()
    vector_store.close_vector_store()


def test_vectors_of_another_shape_are_refused_not_resized(hosted):
    from thoughtpins.memory.embeddings import EmbeddingUnavailable

    store = _store()
    try:
        with pytest.raises(EmbeddingUnavailable, match="controlled reindex"):
            store.add(["memory"], ["text"], [{"user_id": "owner"}], vectors=[[1.0, 0.0, 0.0, 0.0]])
        with pytest.raises(EmbeddingUnavailable):
            store.add(["memory"], ["text"], [{"user_id": "owner"}], vectors=[[0.0, 0.0, 0.0]])
        assert store.missing_ids(["memory"]) == ["memory"]
        assert store._dimension == DIMENSION
    finally:
        store.close()


def test_a_failed_embedding_writes_nothing_and_search_skips_the_semantic_channel(hosted):
    from thoughtpins.memory.embeddings import EmbeddingUnavailable

    store = _store()
    try:
        store.add(["kept"], ["Walked the harbour market"], [{"user_id": "owner"}])
        hosted["fail"] = True
        with pytest.raises(EmbeddingUnavailable):
            store.add(["unembedded"], ["Planned the launch"], [{"user_id": "owner"}])
        assert store.missing_ids(["kept", "unembedded"]) == ["unembedded"]
        assert store.search("Walked the harbour market", user_id="owner") == []
    finally:
        store.close()


def test_an_unavailable_local_encoder_does_not_fall_back_to_another_model(hosted, tmp_path):
    from thoughtpins.memory.embeddings import EmbeddingUnavailable

    hosted["configure"](EMBEDDING_PROVIDER="local", LOCAL_EMBEDDING_PATH=str(tmp_path / "absent"), VECTOR_MODE="memory")
    store = _store()
    try:
        assert store._encoder.reason == "local_encoder_unavailable"
        assert store.search("anything", user_id="owner") == []
        with pytest.raises(EmbeddingUnavailable):
            store.add(["memory"], ["text"], [{"user_id": "owner"}])
        assert store.count() == 0
        assert hosted["calls"] == 0
    finally:
        store.close()


def test_the_default_llm_provider_keeps_its_collection_name(monkeypatch):
    from thoughtpins.config import config
    from thoughtpins.memory.vector_store import VectorStore

    for target in (config, type(config)):
        monkeypatch.setattr(target, "EMBEDDING_PROVIDER", "llm")
    store = VectorStore()
    store._init_embedding_model()
    store._set_qdrant_collection_for_dimension()
    assert (store._encoder, store._collection_name) == (None, "journal_memories_256")
