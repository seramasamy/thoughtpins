"""Lifecycle helpers for Qdrant's embedded (local file) storage."""

from __future__ import annotations

from loguru import logger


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
