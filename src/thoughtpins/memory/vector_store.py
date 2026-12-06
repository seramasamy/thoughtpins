"""VectorStore -- semantic search over embeddings using Qdrant local or FAISS fallback."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from loguru import logger

from thoughtpins.config import config
from thoughtpins.memory.embeddings import DedicatedEncoder, EmbeddingUnavailable, validate_vectors
from thoughtpins.memory.qdrant_schema import ensure_remote_tenant_index
from thoughtpins.memory.vector_values import (
    _cosine_sim,
    _looks_like_dimension_error,
    _qdrant_collection_name,
    _qdrant_point_id,
    _qdrant_schema_problem,
    _qdrant_vector_size,
    _vector_dimension,
)

_INDEX_MISMATCH = "Vectors do not match this encoder's dimension; nothing was written"
_UNSCOPED_BACKEND = "Dedicated encoders need qdrant_local, qdrant_remote, faiss or memory, not chroma"


class VectorStore:
    """Abstract vector storage with pluggable backends."""

    def __init__(self):
        self._backend = None
        self._embedding_model = None
        self._collection_base_name = "journal_memories"
        self._collection_name = self._collection_base_name
        self._dimension = 384  # default for all-MiniLM-L6-v2
        self._qdrant_path: Path | None = None
        # Set for EMBEDDING_PROVIDER=openai or local: a verified encoder whose
        # identity names the collection and whose index is never resized in place.
        self._encoder: DedicatedEncoder | None = None
        self._semantic_identity = ""
        self._unscoped_backend = False

    def initialize(self) -> None:
        mode = config.VECTOR_MODE
        self._init_embedding_model()

        if mode == "qdrant_local":
            self._init_qdrant(remote=False)
        elif mode == "qdrant_remote":
            self._init_qdrant(remote=True)
        elif mode == "faiss":
            self._init_faiss()
        elif mode == "chroma":
            self._init_chroma()
        elif mode == "memory":
            self._init_memory()
        else:
            raise ValueError(f"Unsupported vector mode: {mode}")
        if self._encoder is not None and hasattr(self, "_collection"):
            # Chroma keeps one unversioned collection, so it cannot tell this
            # encoder's vectors from a previous one's. Deletion keeps working.
            self._unscoped_backend = True
            logger.warning("{}; dense indexing and search are off", _UNSCOPED_BACKEND)

    def _init_embedding_model(self):
        provider = getattr(config, "EMBEDDING_PROVIDER", "llm")

        if provider == "llm":
            # Some OpenAI-compatible chat deployments do not expose embeddings; the
            # local fallback in the LLM client is 256-dimensional and is the safe
            # default until the first real vector confirms otherwise.
            self._embedding_model = "llm_api"
            self._dimension = 256
            logger.info("Using configured LLM embeddings (fallback-capable, dim={})", self._dimension)
            return

        if provider in {"openai", "local"}:
            # No fallback to another model: an unavailable local encoder leaves
            # search lexical and indexing to the repair sweep.
            self._encoder = DedicatedEncoder(_embed_openai)
            self._embedding_model = self._encoder
            self._dimension = self._encoder.dimension
            if self._encoder.identity != "unavailable":
                self._semantic_identity = self._encoder.identity
            logger.info(
                "Using dedicated {} embeddings (dim={}, status={})", provider, self._dimension, self._encoder.reason
            )
            return

        # Fallback: configured OpenAI-compatible LLM embedding API
        self._embedding_model = "llm_api"
        self._dimension = 256
        logger.info("Using configured LLM embeddings (fallback, dim={})", self._dimension)

    def _init_qdrant(self, *, remote: bool) -> None:
        try:
            from qdrant_client import QdrantClient

            self._set_qdrant_collection_for_dimension()
            if remote:
                if not config.QDRANT_URL:
                    raise RuntimeError("QDRANT_URL is required for qdrant_remote")
                self._backend = QdrantClient(
                    url=config.QDRANT_URL,
                    api_key=config.QDRANT_API_KEY or None,
                    timeout=config.QDRANT_TIMEOUT_SECONDS,
                )
            else:
                _prepare_qdrant_sqlite_thread_setting()
                qdrant_path = config.qdrant_path()
                self._qdrant_path = qdrant_path
                qdrant_path.mkdir(parents=True, exist_ok=True)
                self._backend = QdrantClient(path=str(qdrant_path))

            try:
                info = self._backend.get_collection(self._collection_name)
            except Exception:
                try:
                    self._create_qdrant_collection()
                    info = None
                except Exception:
                    # API and worker can both create it on a first boot: validate the winner's.
                    info = self._backend.get_collection(self._collection_name)
            if info is not None:
                problem = _qdrant_schema_problem(info, self._dimension) if self._encoder is not None else None
                if problem:
                    raise self._incompatible_collection(problem)
                existing_size = _qdrant_vector_size(info)
                if existing_size and existing_size != self._dimension:
                    if config.is_production():
                        raise RuntimeError(
                            "Qdrant collection dimension does not match the configured embedding dimension; run a controlled reindex"
                        )
                    logger.warning(
                        "Qdrant collection '{}' has vector dim {}, expected {}; recreating derived index",
                        self._collection_name,
                        existing_size,
                        self._dimension,
                    )
                    self._recreate_qdrant_collection()
                else:
                    logger.debug("Qdrant collection '{}' already exists", self._collection_name)
            ensure_remote_tenant_index(self._backend, self._collection_name, remote=remote)
            logger.info(
                "Qdrant {} vector store ready (collection '{}')", "remote" if remote else "local", self._collection_name
            )
        except EmbeddingUnavailable:
            raise
        except ImportError as exc:
            if remote or config.is_production():
                raise RuntimeError("qdrant-client is required for the configured vector backend") from exc
            logger.warning("qdrant-client not installed, falling back to FAISS")
            self._init_faiss()
        except Exception as e:
            if remote or config.is_production():
                raise RuntimeError("Configured Qdrant backend could not be initialized") from e
            logger.error("Qdrant init failed: {}. Falling back to FAISS.", e)
            self._init_faiss()

    def _incompatible_collection(self, problem: str) -> EmbeddingUnavailable:
        return EmbeddingUnavailable(
            f"Qdrant collection '{self._collection_name}' is incompatible with this encoder ({problem}); "
            "delete it and restart, and the repair sweep refills it"
        )

    def _create_qdrant_collection(self) -> None:
        from qdrant_client.models import Distance, VectorParams

        backend = self._require_object_backend()
        backend.create_collection(
            collection_name=self._collection_name,
            vectors_config=VectorParams(size=self._dimension, distance=Distance.COSINE),
        )
        ensure_remote_tenant_index(backend, self._collection_name, remote=self._qdrant_path is None)
        logger.info("Created Qdrant collection '{}'", self._collection_name)

    def _recreate_qdrant_collection(self, *, every_generation: bool = False) -> None:
        """Recreate the active collection; only a deliberate reset clears every generation.

        An automatic recreation (a legacy dimension change) leaves other
        identities' collections alone: rollback and deletion rely on them.
        """
        self._set_qdrant_collection_for_dimension()
        self._reset_qdrant_client()
        backend = self._require_object_backend()
        names = self._qdrant_collection_names() if every_generation else [self._collection_name]
        for collection_name in names:
            backend.delete_collection(collection_name=collection_name)
        self._create_qdrant_collection()
        self._reset_qdrant_client()

    def _qdrant_collection_names(self) -> list[str]:
        """Return every derived collection owned by this application."""
        backend = self._require_object_backend()
        list_collections = getattr(backend, "get_collections", None)
        if list_collections is None:
            return [self._collection_name]
        response = list_collections()
        collections = getattr(response, "collections", response)
        names = {
            str(getattr(collection, "name", collection))
            for collection in (collections or [])
            if str(getattr(collection, "name", collection)).startswith(f"{self._collection_base_name}_")
        }
        names.add(self._collection_name)
        return sorted(names)

    def _set_qdrant_collection_for_dimension(self) -> None:
        self._collection_name = _qdrant_collection_name(
            self._collection_base_name, self._dimension, self._semantic_identity
        )

    def _reset_qdrant_client(self) -> None:
        if self._qdrant_path is None:
            return
        _close_qdrant_backend(self._backend)
        from qdrant_client import QdrantClient

        _prepare_qdrant_sqlite_thread_setting()
        self._backend = QdrantClient(path=str(self._qdrant_path))

    def _init_faiss(self):
        try:
            import faiss

            self._faiss_index = faiss.IndexFlatIP(self._dimension)
            self._faiss_ids: list[str] = []
            self._faiss_texts: list[str] = []
            self._faiss_vectors: list[list[float]] = []
            self._faiss_metadata: list[dict[str, Any]] = []
            self._backend = "faiss"
            logger.info("FAISS vector store ready (dim={})", self._dimension)
        except ImportError:
            logger.warning("faiss not installed, using in-memory fallback")
            self._init_memory()

    def _init_chroma(self):
        try:
            import chromadb

            self._backend = chromadb.PersistentClient(path=str(config.resolve_path("./data/chroma")))
            self._collection = self._backend.get_or_create_collection(
                name=self._collection_name,
            )
            logger.info("Chroma vector store ready")
        except ImportError:
            logger.warning("chromadb not installed, falling back to FAISS")
            self._init_faiss()

    def _init_memory(self):
        self._inmemory_vectors: list[tuple[list[float], str, str, dict[str, Any]]] = []
        self._backend = "memory"

    def _embed(self, texts: list[str]) -> list[list[float]]:
        """A provider failure raises. Substituting zero vectors would store memories
        as if indexed, so they are never retried, and turn a search into arbitrary hits."""
        if self._encoder is not None:
            return self._encoder.encode(texts)

        if self._embedding_model is None:
            return [[0.0] * self._dimension for _ in texts]

        if self._embedding_model == "llm_api":
            # Use the configured OpenAI-compatible API for embeddings.
            from thoughtpins.llm.client import get_embeddings

            return get_embeddings(texts)

        raise EmbeddingUnavailable("No embedding model is configured")

    def _dense_refusal(self) -> str:
        """Why dense indexing and search are off for this store, or "" if they are not.

        A dedicated encoder that failed verification has no identity to index
        under; Chroma cannot keep one identity's vectors apart from another's.
        """
        if self._encoder is None:
            return ""
        if not self._semantic_identity:
            return "Local encoder unavailable; nothing is indexed until it is restored"
        return _UNSCOPED_BACKEND if self._unscoped_backend else ""

    def embedding_status(self) -> dict[str, Any] | None:
        """The dedicated encoder's capability record; None for the legacy llm provider."""
        if self._encoder is None:
            return None
        status = self._encoder.status()
        if self._unscoped_backend:
            status.update(dense="unavailable", reason="unscoped_backend", actual_dimension=None)
        return status

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed texts for storage. A provider failure raises."""
        return self._embed(texts)

    def add(
        self,
        ids: list[str],
        texts: list[str],
        metadata: list[dict] | None = None,
        *,
        vectors: list[list[float]] | None = None,
    ) -> None:
        if not texts:
            return
        if len(ids) != len(texts):
            raise ValueError("ids and texts must have the same length")
        if metadata is not None and len(metadata) != len(ids):
            raise ValueError("metadata and ids must have the same length")
        if refusal := self._dense_refusal():
            # Not even precomputed vectors: nothing could vouch for their encoder.
            raise EmbeddingUnavailable(refusal)
        # A provider failure raises and writes nothing, so the repair sweep
        # still sees these ids as missing and retries them.
        vectors = self.embed_documents(texts) if vectors is None else vectors
        if len(vectors) != len(ids):
            raise ValueError("vectors and ids must have the same length")
        self._sync_dimension_from_vectors(vectors)
        if self._encoder is not None:
            # Precomputed vectors are held to the encoder's contract too.
            vectors = validate_vectors(vectors, len(ids), self._dimension)
        metadatas = [dict(item) for item in (metadata or [{}] * len(ids))]

        if hasattr(self, "_faiss_index"):
            import numpy as np

            arr = np.array(vectors, dtype=np.float32)
            self._faiss_index.add(arr)
            self._faiss_ids.extend(ids)
            self._faiss_texts.extend(texts)
            self._faiss_vectors.extend(vectors)
            self._faiss_metadata.extend(metadatas)
        elif isinstance(self._backend, str) and self._backend == "memory":
            for vec, tid, txt, meta in zip(vectors, ids, texts, metadatas, strict=True):
                self._inmemory_vectors.append((vec, tid, txt, meta))
        elif hasattr(self, "_collection"):
            self._collection.add(
                ids=ids,
                embeddings=vectors,
                documents=texts,
                metadatas=metadatas,
            )
        else:
            # Qdrant
            from qdrant_client.models import PointStruct

            backend = self._require_object_backend()
            points = [
                PointStruct(
                    id=_qdrant_point_id(tid),
                    vector=vec,
                    payload={**meta, "external_id": tid, "text": txt},
                )
                for tid, vec, txt, meta in zip(ids, vectors, texts, metadatas, strict=True)
            ]
            try:
                backend.upsert(collection_name=self._collection_name, points=points)
            except Exception as exc:
                if not _looks_like_dimension_error(exc):
                    raise
                if self._encoder is not None:
                    raise self._incompatible_collection("upsert rejected the vectors") from None
                actual_dim = _vector_dimension(vectors)
                if actual_dim:
                    self._dimension = actual_dim
                logger.warning(
                    "Qdrant upsert saw vector dimension drift; recreating '{}' at dim {} and retrying",
                    self._collection_name,
                    self._dimension,
                )
                self._recreate_qdrant_collection()
                self._require_object_backend().upsert(collection_name=self._collection_name, points=points)

    def search(self, query: str, limit: int = 10, *, user_id: str | None = None) -> list[dict]:
        """Search the derived index, optionally enforcing its tenant boundary.

        SQL remains the source of truth, but filtering at the vector layer keeps
        another tenant's text out of candidate generation and avoids noisy
        cross-tenant nearest neighbours.
        """
        if not query or self._dense_refusal():
            return []
        try:
            query_vec = self._embed([query])[0]
        except Exception as e:
            logger.warning("Query embedding failed ({}), skipping vector search", type(e).__name__)
            return []
        self._sync_dimension_from_vectors([query_vec])

        if hasattr(self, "_faiss_index"):
            import numpy as np

            arr = np.array([query_vec], dtype=np.float32)
            candidate_count = len(self._faiss_ids) if user_id else min(limit, len(self._faiss_ids))
            if candidate_count == 0:
                return []
            scores, indices = self._faiss_index.search(arr, candidate_count)
            results = []
            for score, idx in zip(scores[0], indices[0], strict=True):
                if idx >= 0 and idx < len(self._faiss_ids):
                    if user_id and self._faiss_metadata[idx].get("user_id") != user_id:
                        continue
                    results.append(
                        {
                            "id": self._faiss_ids[idx],
                            "text": self._faiss_texts[idx],
                            "score": float(score),
                        }
                    )
                    if len(results) >= limit:
                        break
            return results
        elif isinstance(self._backend, str) and self._backend == "memory":
            # Simple cosine similarity
            results = []
            for vec, tid, txt, meta in self._inmemory_vectors:
                if user_id and meta.get("user_id") != user_id:
                    continue
                sim = _cosine_sim(query_vec, vec)
                results.append({"id": tid, "text": txt, "score": sim})
            results.sort(key=lambda x: x["score"], reverse=True)
            return results[:limit]
        elif hasattr(self, "_collection"):
            query_options: dict[str, Any] = {"query_embeddings": [query_vec], "n_results": limit}
            if user_id:
                query_options["where"] = {"user_id": user_id}
            chroma_results = self._collection.query(**query_options)
            return [
                {"id": rid, "text": rdoc, "score": 1.0 - (dist if dist else 0)}
                for rid, rdoc, dist in zip(
                    chroma_results["ids"][0],
                    chroma_results["documents"][0]
                    if chroma_results.get("documents")
                    else [""] * len(chroma_results["ids"][0]),
                    chroma_results.get("distances", [[0]] * len(chroma_results["ids"][0]))[0],
                    strict=True,
                )
            ]
        else:
            # Qdrant
            backend = self._require_object_backend()
            query_filter = None
            if user_id:
                from qdrant_client.models import FieldCondition, Filter, MatchValue

                query_filter = Filter(must=[FieldCondition(key="user_id", match=MatchValue(value=user_id))])
            if hasattr(backend, "search"):
                results = backend.search(
                    collection_name=self._collection_name,
                    query_vector=query_vec,
                    limit=limit,
                    query_filter=query_filter,
                )
            else:
                response = backend.query_points(
                    collection_name=self._collection_name,
                    query=query_vec,
                    limit=limit,
                    with_payload=True,
                    query_filter=query_filter,
                )
                results = getattr(response, "points", response)
            return [
                {
                    "id": (r.payload or {}).get("external_id") or str(r.id),
                    "text": (r.payload or {}).get("text", ""),
                    "score": float(r.score),
                }
                for r in results
            ]

    def delete(self, ids: list[str]) -> None:
        if not ids:
            return
        deleted = set(ids)
        if hasattr(self, "_faiss_index"):
            retained = [
                (tid, text, vector, metadata)
                for tid, text, vector, metadata in zip(
                    self._faiss_ids,
                    self._faiss_texts,
                    self._faiss_vectors,
                    self._faiss_metadata,
                    strict=True,
                )
                if tid not in deleted
            ]
            self._faiss_index.reset()
            self._faiss_ids = [item[0] for item in retained]
            self._faiss_texts = [item[1] for item in retained]
            self._faiss_vectors = [item[2] for item in retained]
            self._faiss_metadata = [item[3] for item in retained]
            if self._faiss_vectors:
                import numpy as np

                self._faiss_index.add(np.array(self._faiss_vectors, dtype=np.float32))
        elif isinstance(self._backend, str) and self._backend == "memory":
            self._inmemory_vectors = [item for item in self._inmemory_vectors if item[1] not in deleted]
        elif hasattr(self, "_collection"):
            self._collection.delete(ids=ids)
        elif self._backend is not None and not isinstance(self._backend, str):
            from qdrant_client.models import PointIdsList

            point_ids = PointIdsList(points=[_qdrant_point_id(pid) for pid in ids])
            for collection_name in self._qdrant_collection_names():
                self._backend.delete(
                    collection_name=collection_name,
                    points_selector=point_ids,
                )

    def missing_ids(self, ids: list[str]) -> list[str]:
        """Return the ids that have no vector in the active index, in input order."""
        if not ids:
            return []
        if self._dense_refusal():
            return list(ids)
        if hasattr(self, "_faiss_index"):
            present = set(self._faiss_ids)
        elif isinstance(self._backend, str) and self._backend == "memory":
            present = {item[1] for item in self._inmemory_vectors}
        elif hasattr(self, "_collection"):
            present = set(self._collection.get(ids=ids, include=[])["ids"])
        else:
            by_point = {_qdrant_point_id(tid): tid for tid in ids}
            records = self._require_object_backend().retrieve(
                collection_name=self._collection_name, ids=list(by_point), with_payload=False, with_vectors=False
            )
            present = {by_point[str(record.id)] for record in records if str(record.id) in by_point}
        return [tid for tid in ids if tid not in present]

    def reset(self) -> None:
        """Clear the derived vector index for the active backend."""
        if refusal := self._dense_refusal():
            # A rebuild could not index anything, so clearing would only destroy.
            raise EmbeddingUnavailable(refusal)
        if hasattr(self, "_faiss_index"):
            self._init_faiss()
        elif isinstance(self._backend, str) and self._backend == "memory":
            self._inmemory_vectors.clear()
        elif hasattr(self, "_collection"):
            backend = self._require_object_backend()
            try:
                backend.delete_collection(name=self._collection_name)
            except Exception:
                logger.debug("Chroma collection delete skipped during reset", exc_info=True)
            self._collection = backend.get_or_create_collection(name=self._collection_name)
        elif self._backend is not None:
            self._recreate_qdrant_collection(every_generation=True)

    def count(self) -> int:
        if hasattr(self, "_faiss_index"):
            return self._faiss_index.ntotal
        elif isinstance(self._backend, str) and self._backend == "memory":
            return len(self._inmemory_vectors)
        elif hasattr(self, "_collection"):
            return self._collection.count()
        elif self._backend is not None:
            info = self._backend.get_collection(self._collection_name)
            return info.points_count
        return 0

    def close(self) -> None:
        backend = self._backend
        if backend is not None and not isinstance(backend, str):
            if self._is_qdrant_backend():
                _close_qdrant_backend(backend)
            elif hasattr(backend, "close"):
                try:
                    backend.close()
                except Exception:
                    logger.debug("Vector backend close failed", exc_info=True)
        self._backend = None

    def _sync_dimension_from_vectors(self, vectors: list[list[float]]) -> None:
        actual_dim = _vector_dimension(vectors)
        if not actual_dim or actual_dim == self._dimension:
            return

        if self._encoder is not None:
            raise EmbeddingUnavailable(_INDEX_MISMATCH)
        previous_dim = self._dimension
        if config.is_production():
            raise RuntimeError(
                f"Embedding dimension changed from {previous_dim} to {actual_dim}; run a controlled vector reindex"
            )
        self._dimension = actual_dim
        logger.warning(
            "Embedding dimension changed from {} to {}; resetting derived vector index",
            previous_dim,
            actual_dim,
        )
        if self._is_qdrant_backend():
            self._recreate_qdrant_collection()
        elif hasattr(self, "_faiss_index"):
            self._init_faiss()

    def _is_qdrant_backend(self) -> bool:
        return (
            self._backend is not None
            and not isinstance(self._backend, str)
            and not hasattr(self, "_collection")
            and not hasattr(self, "_faiss_index")
        )

    def _require_object_backend(self) -> Any:
        backend = self._backend
        if backend is None or isinstance(backend, str):
            raise RuntimeError("Vector backend is not initialized")
        return backend


def _prepare_qdrant_sqlite_thread_setting() -> None:
    """Avoid qdrant-client's local sqlite probe leaving an unclosed temp connection."""
    try:
        from qdrant_client.local.persistence import CollectionPersistence
    except Exception:
        return
    if CollectionPersistence.CHECK_SAME_THREAD is not None:
        return

    import sqlite3

    tmp_conn = sqlite3.connect(":memory:")
    try:
        threadsafe = tmp_conn.execute(
            "select * from pragma_compile_options where compile_options like 'THREADSAFE=%'"
        ).fetchone()[0]
    finally:
        tmp_conn.close()
    CollectionPersistence.CHECK_SAME_THREAD = threadsafe != "THREADSAFE=1"


def _close_qdrant_backend(backend: object | None) -> None:
    """Close Qdrant local storage and drop sqlite-backed collection references."""
    if backend is None or isinstance(backend, str):
        return
    try:
        if hasattr(backend, "close"):
            backend.close()
        local_client = getattr(backend, "_client", None)
        collections = getattr(local_client, "collections", None)
        if isinstance(collections, dict):
            collections.clear()
    except Exception:
        logger.debug("Qdrant backend close failed", exc_info=True)


def _openai_model_supports_dimensions(model: str) -> bool:
    return model.startswith("text-embedding-3")


def _embed_openai(texts: list[str]) -> list[list[float]]:
    from openai import OpenAI

    from thoughtpins.tenancy import get_current_tenant_id
    from thoughtpins.usage import ensure_budget_available, record_llm_usage

    if not getattr(config, "OPENAI_API_KEY", ""):
        raise RuntimeError("OPENAI_API_KEY is required for EMBEDDING_PROVIDER=openai")

    # This is a separate billed path from the LLM client's embed(); it must be
    # metered here or hosted-embedding spend goes untracked entirely.
    tenant_id = get_current_tenant_id()
    ensure_budget_available(tenant_id)

    client = OpenAI(
        api_key=config.OPENAI_API_KEY,
        base_url=config.OPENAI_BASE_URL,
        timeout=max(5, config.LLM_TIMEOUT_SECONDS),
        max_retries=max(0, config.LLM_MAX_RETRIES),
    )
    kwargs: dict[str, object] = {
        "model": config.OPENAI_EMBEDDING_MODEL,
        "input": texts,
    }
    dimensions = getattr(config, "OPENAI_EMBEDDING_DIMENSIONS", 1536)
    if dimensions > 0 and _openai_model_supports_dimensions(config.OPENAI_EMBEDDING_MODEL):
        kwargs["dimensions"] = dimensions
    response = client.embeddings.create(**kwargs)
    usage = getattr(response, "usage", None)
    if usage is not None:
        record_llm_usage(
            user_id=tenant_id,
            provider="openai",
            model=getattr(response, "model", "") or config.OPENAI_EMBEDDING_MODEL,
            operation="embedding",
            prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
        )
    return [list(item.embedding) for item in response.data]


# Singleton
import threading

_vector_store: Optional[VectorStore] = None
_vs_lock = threading.Lock()


def get_vector_store() -> VectorStore:
    global _vector_store
    if _vector_store is None:
        with _vs_lock:
            if _vector_store is None:
                candidate = VectorStore()
                try:
                    candidate.initialize()
                except Exception:
                    # A local Qdrant client holds its storage lock until closed.
                    candidate.close()
                    raise
                _vector_store = candidate
    return _vector_store


def close_vector_store() -> None:
    global _vector_store
    if _vector_store is not None:
        _vector_store.close()
        _vector_store = None
