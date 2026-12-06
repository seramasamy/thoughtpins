"""Backend-independent vector identity, shape and similarity primitives."""

from __future__ import annotations

import uuid
from typing import Any

_QDRANT_ID_NAMESPACE = uuid.UUID("8dd1dce0-1de2-4bd0-9f70-8f21a2bdf8e2")


def _cosine_sim(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(x * x for x in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _qdrant_point_id(external_id: str) -> str:
    """Map app-level memory IDs to stable Qdrant-compatible UUID point IDs."""
    return str(uuid.uuid5(_QDRANT_ID_NAMESPACE, external_id))


def _qdrant_collection_name(base_name: str, dimension: int, identity: str = "") -> str:
    """One collection per dimension and, for a dedicated encoder, per embedding identity.

    Vectors from different encoders are not comparable even at equal dimension,
    so a changed identity names a new, empty collection that the repair sweep
    fills, instead of serving old vectors against new queries.
    """
    name = f"{base_name}_{dimension}"
    return f"{name}_{identity[:16]}" if identity else name


def _qdrant_vector_size(collection_info: Any) -> int | None:
    try:
        vectors = collection_info.config.params.vectors
    except AttributeError:
        return None
    if isinstance(vectors, dict):
        first = next(iter(vectors.values()), None)
        return getattr(first, "size", None)
    return getattr(vectors, "size", None)


def _qdrant_schema_problem(collection_info: Any, dimension: int) -> str | None:
    """Why a collection cannot hold a dedicated encoder's vectors, or None if it can.

    It needs one unnamed dense vector of exactly this dimension under cosine
    distance. A named vector rejects the unnamed upserts, and another metric
    returns distances where search reads larger scores as closer.
    """
    try:
        vectors = collection_info.config.params.vectors
    except AttributeError:
        return "unreadable vector schema"
    if vectors is None or isinstance(vectors, dict):
        return "named or missing vector"
    if getattr(vectors, "size", None) != dimension:
        return "dimension"
    distance = getattr(vectors, "distance", None)
    if getattr(distance, "value", distance) != "Cosine":
        return "distance"
    return None


def _vector_dimension(vectors: list[list[float]]) -> int | None:
    if not vectors or not vectors[0]:
        return None
    return len(vectors[0])


def _looks_like_dimension_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(fragment in message for fragment in ("dimension", "broadcast", "shape"))
