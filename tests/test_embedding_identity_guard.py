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


@pytest.mark.parametrize(
    "schema",
    [
        {"size": 5, "distance": "Cosine"},
        {"size": DIMENSION, "distance": "Euclid"},
        {"named": "dense", "size": DIMENSION, "distance": "Cosine"},
    ],
    ids=["wrong-dimension", "euclidean", "named-vector"],
)
def test_an_incompatible_index_is_refused_and_the_store_is_closed(hosted, tmp_path, schema):
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, VectorParams

    from thoughtpins.memory import vector_store
    from thoughtpins.memory.embeddings import EmbeddingUnavailable

    store = _store()
    name = store._collection_name
    store.close()
    params = VectorParams(size=schema["size"], distance=Distance(schema["distance"]))
    client = QdrantClient(path=str(tmp_path / "qdrant"))
    client.delete_collection(collection_name=name)
    client.create_collection(
        collection_name=name, vectors_config={schema["named"]: params} if "named" in schema else params
    )
    client.close()

    vector_store.close_vector_store()
    # The error names the collection and the remedy; nothing is resized.
    with pytest.raises(EmbeddingUnavailable, match=f"'{name}' is incompatible"):
        vector_store.get_vector_store()
    # The failed store released local Qdrant's storage lock instead of leaking it.
    QdrantClient(path=str(tmp_path / "qdrant")).close()
    vector_store.close_vector_store()


def test_vectors_of_another_shape_are_refused_not_resized(hosted):
    from thoughtpins.memory.embeddings import EmbeddingUnavailable

    store = _store()
    try:
        with pytest.raises(EmbeddingUnavailable, match="nothing was written"):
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


def test_a_collection_created_first_by_another_process_is_validated_and_used(hosted, monkeypatch):
    from thoughtpins.memory.vector_store import VectorStore

    create = VectorStore._create_qdrant_collection

    def lose_the_race(self):
        create(self)  # The other process wins...
        raise RuntimeError("Collection already exists")  # ...so this create fails.

    monkeypatch.setattr(VectorStore, "_create_qdrant_collection", lose_the_race)
    store = _store()
    try:
        # Local mode would otherwise fall back to an in-process index and hide the failure.
        assert store._is_qdrant_backend()
        store.add(["memory"], ["Walked the harbour market"], [{"user_id": "owner"}])
        assert [hit["id"] for hit in store.search("Walked the harbour market", user_id="owner")] == ["memory"]
    finally:
        store.close()


class _FakeChromaCollection:
    def __init__(self) -> None:
        self.records: dict[str, list[float]] = {"from-an-earlier-encoder": [1.0, 0.0, 0.0]}

    def add(self, ids, embeddings, documents, metadatas):
        raise AssertionError("nothing may be written")

    def query(self, **kwargs):
        raise AssertionError("an unversioned collection must not be searched")

    def get(self, ids, include):
        return {"ids": [i for i in ids if i in self.records]}

    def delete(self, ids):
        for record_id in ids:
            self.records.pop(record_id, None)

    def count(self) -> int:
        return len(self.records)


def test_chroma_keeps_deletion_but_refuses_dense_use_for_a_dedicated_encoder(hosted, monkeypatch):
    import sys
    from types import SimpleNamespace

    from thoughtpins.memory.embeddings import EmbeddingUnavailable

    collection = _FakeChromaCollection()
    client = SimpleNamespace(get_or_create_collection=lambda name: collection)
    monkeypatch.setitem(sys.modules, "chromadb", SimpleNamespace(PersistentClient=lambda path: client))
    hosted["configure"](VECTOR_MODE="chroma")

    # Chroma keeps one unversioned collection, so it cannot keep this encoder's
    # vectors apart from an earlier one's: no dense reads or writes.
    store = _store()
    with pytest.raises(EmbeddingUnavailable, match="not chroma"):
        store.add(["new"], ["text"], [{"user_id": "owner"}])
    assert store.search("text", user_id="owner") == []
    assert store.missing_ids(["from-an-earlier-encoder"]) == ["from-an-earlier-encoder"]
    assert (store.embedding_status()["dense"], store.embedding_status()["reason"]) == (
        "unavailable",
        "unscoped_backend",
    )
    with pytest.raises(EmbeddingUnavailable):
        store.reset()
    assert hosted["calls"] == 0
    # Account and entry deletion still reach the text the collection holds.
    store.delete(["from-an-earlier-encoder"])
    assert collection.count() == 0


def test_an_unverified_local_encoder_writes_nothing_and_reports_everything_missing(hosted, tmp_path):
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams

    from thoughtpins.memory.embeddings import EmbeddingUnavailable
    from thoughtpins.memory.vector_values import _qdrant_point_id

    # A legacy collection from an earlier, unverified load of the same model.
    client = QdrantClient(path=str(tmp_path / "qdrant"))
    client.create_collection("journal_memories_384", vectors_config=VectorParams(size=384, distance=Distance.COSINE))
    client.upsert(
        "journal_memories_384",
        points=[PointStruct(id=_qdrant_point_id("legacy"), vector=[1.0] + [0.0] * 383, payload={"user_id": "owner"})],
    )
    client.close()
    hosted["configure"](EMBEDDING_PROVIDER="local", LOCAL_EMBEDDING_PATH=str(tmp_path / "absent"))
    store = _store()
    try:
        unit = [1.0] + [0.0] * 383
        with pytest.raises(EmbeddingUnavailable):
            store.add(["new"], ["text"], [{"user_id": "owner"}], vectors=[unit])
        with pytest.raises(EmbeddingUnavailable):
            store.add(["new"], ["text"], [{"user_id": "owner"}])
        assert store.count() == 1  # The legacy collection is left as it was.
        # Nothing is indexed under a verified identity, so the repair sweep sees all of it.
        assert store.missing_ids(["legacy", "new"]) == ["legacy", "new"]
        assert store.search("text", user_id="owner") == []
        assert store.embedding_status()["dense"] == "unavailable"
        # Deletion still reaches every generation: account erasure must not wait on the model.
        store.delete(["legacy"])
        assert store.count() == 0
    finally:
        store.close()


def test_a_reset_is_refused_while_the_local_encoder_is_unavailable(hosted, tmp_path):
    from thoughtpins.memory.embeddings import EmbeddingUnavailable

    store = _store()
    try:
        store.add(["memory"], ["Walked the harbour market"], [{"user_id": "owner"}])
        good = store._collection_name
    finally:
        store.close()

    hosted["configure"](EMBEDDING_PROVIDER="local", LOCAL_EMBEDDING_PATH=str(tmp_path / "absent"))
    store = _store()
    try:
        # A rebuild could index nothing, so clearing first would only destroy the good index.
        with pytest.raises(EmbeddingUnavailable):
            store.reset()
        backend = store._require_object_backend()
        assert backend.count(collection_name=good).count == 1
    finally:
        store.close()


def test_live_vector_health_reports_storage_and_the_encoder_separately(hosted, tmp_path):
    from thoughtpins import runtime_health
    from thoughtpins.memory import vector_store

    hosted["configure"](
        EMBEDDING_PROVIDER="local", LOCAL_EMBEDDING_PATH=str(tmp_path / "absent"), VECTOR_HEALTHCHECK_LIVE=True
    )
    vector_store.close_vector_store()
    try:
        health = runtime_health.vector_health()
    finally:
        vector_store.close_vector_store()
    assert health["status"] == "ok"
    assert (health["embedding"]["dense"], health["embedding"]["reason"]) == ("unavailable", "local_encoder_unavailable")


def test_a_legacy_resize_keeps_other_generations_and_a_reset_clears_them(hosted):
    from qdrant_client.models import Distance, VectorParams

    dedicated = _store()
    try:
        dedicated.add(["dedicated"], ["Walked the harbour market"], [{"user_id": "owner"}])
        sibling = dedicated._collection_name
        dedicated._require_object_backend().create_collection(
            "unrelated_collection", vectors_config=VectorParams(size=2, distance=Distance.COSINE)
        )
    finally:
        dedicated.close()

    hosted["configure"](EMBEDDING_PROVIDER="llm")
    legacy = _store()
    try:
        # Local development resizes the legacy index automatically for a new dimension.
        legacy.add(["legacy"], ["text"], [{"user_id": "owner"}], vectors=[[1.0, 0.0, 0.0, 0.0]])
        backend = legacy._require_object_backend()
        names = {collection.name for collection in backend.get_collections().collections}
        assert {sibling, "unrelated_collection", "journal_memories_4"} <= names
        assert backend.count(collection_name=sibling).count == 1

        legacy.reset()  # A deliberate reset clears every generation, and only this application's.
        backend = legacy._require_object_backend()  # Local Qdrant reopens its client on a reset.
        names = {collection.name for collection in backend.get_collections().collections}
        assert sibling not in names
        assert "unrelated_collection" in names
    finally:
        legacy.close()


def test_the_default_llm_provider_keeps_its_collection_name(monkeypatch):
    from thoughtpins.config import config
    from thoughtpins.memory.vector_store import VectorStore

    for target in (config, type(config)):
        monkeypatch.setattr(target, "EMBEDDING_PROVIDER", "llm")
    store = VectorStore()
    store._init_embedding_model()
    store._set_qdrant_collection_for_dimension()
    assert (store._encoder, store._collection_name) == (None, "journal_memories_256")
