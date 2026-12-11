"""Celery worker entry point for asynchronous ingestion."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from thoughtpins.build_info import source_revision
from thoughtpins.config import config
from thoughtpins.jobs import (
    WORKER_HEARTBEAT_KEY,
    WORKER_REVISION_KEY,
    recover_pending_jobs,
    run_ingestion_job,
)
from thoughtpins.logging_config import setup_logging
from thoughtpins.memory.entry_vectors import index_entry_vectors, repair_entry_vectors
from thoughtpins.retention import sweep_retention_if_due
from thoughtpins.vault.transfers import recover_vault_import_sessions, run_vault_import_session

_recovery_lock = threading.Lock()
_last_recovery_monotonic = 0.0
_vector_repair_lock = threading.Lock()
_last_vector_repair_monotonic: float | None = None
_last_full_vector_repair_monotonic: float | None = None
# A daily pass over every memory catches an embedding outage longer than the lookback.
_FULL_VECTOR_REPAIR_SECONDS = 86_400


def _utc_timestamp() -> str:
    return str(datetime.now(timezone.utc).timestamp())


def _redis_client():
    if not config.REDIS_URL:
        return None
    from redis import Redis

    return Redis.from_url(config.REDIS_URL, socket_connect_timeout=2, socket_timeout=2, decode_responses=True)


def record_worker_heartbeat() -> None:
    client = _redis_client()
    if not client:
        return
    ttl = config.WORKER_HEARTBEAT_TTL_SECONDS
    # set(ex=) rather than setex: redis-py 8 deprecates setex and printed a
    # warning at every worker start; a later release removing it would stop
    # the heartbeat and fail /ready.
    client.set(WORKER_HEARTBEAT_KEY, _utc_timestamp(), ex=ttl)
    # Same lifetime as the heartbeat, so a stopped worker's revision expires
    # with it instead of vouching for a process that is gone.
    client.set(WORKER_REVISION_KEY, source_revision() or "unknown", ex=ttl)


def _recover_queue(label: str, recover: Callable[[], int]) -> int:
    try:
        return recover()
    except Exception:
        logger.exception("Worker {} recovery failed", label)
        return 0


def recover_jobs_if_due(*, force: bool = False) -> int:
    """Run the durable-job relay without blocking overlapping heartbeats."""
    global _last_recovery_monotonic

    now = time.monotonic()
    interval = max(10, config.WORKER_RECOVERY_INTERVAL_SECONDS)
    if not force and now - _last_recovery_monotonic < interval:
        return 0
    if not _recovery_lock.acquire(blocking=False):
        return 0
    try:
        now = time.monotonic()
        if not force and now - _last_recovery_monotonic < interval:
            return 0
        _last_recovery_monotonic = now
        recovered = _recover_queue("ingestion-job", recover_pending_jobs)
        vault_recovered = _recover_queue("vault-import", recover_vault_import_sessions)
        # Hourly, under the same lock; not counted as recovered work.
        _recover_queue("retention", sweep_retention_if_due)
        if recovered or vault_recovered:
            logger.info(
                "Worker relay dispatched {} ingestion job(s) and {} vault import(s)",
                recovered,
                vault_recovered,
            )
        return recovered + vault_recovered
    except Exception:
        logger.exception("Worker durable-job recovery failed")
        return 0
    finally:
        _recovery_lock.release()


def dispatch_vector_repair_if_due(*, full: bool = False) -> bool:
    """Queue the vector repair sweep: every live memory when *full* or once a day,
    else recent ones.

    It runs as its own task, not here, because the heartbeat must not wait on
    an embedding provider.
    """
    global _last_vector_repair_monotonic, _last_full_vector_repair_monotonic

    interval = config.VECTOR_REPAIR_INTERVAL_SECONDS
    if interval <= 0 or not config.VECTOR_INDEX_ON_INGEST:
        return False
    with _vector_repair_lock:
        now = time.monotonic()
        last, last_full = _last_vector_repair_monotonic, _last_full_vector_repair_monotonic
        if not full and last is not None and now - last < interval:
            return False
        # Celery's first heartbeat can beat worker_ready, and each would queue a
        # full pass; one per interval is enough.
        if full and last_full is not None and now - last_full < interval:
            return False
        full = full or last_full is None or now - last_full >= _FULL_VECTOR_REPAIR_SECONDS
        _last_vector_repair_monotonic = now
        if full:
            _last_full_vector_repair_monotonic = now
    lookback_hours = None if full else config.VECTOR_REPAIR_LOOKBACK_HOURS
    try:
        celery_app.send_task("thoughtpins.repair_entry_vectors", args=[lookback_hours], queue=config.CELERY_QUEUE_NAME)
    except Exception as exc:
        logger.warning("Vector repair was not queued ({})", type(exc).__name__)
        # Nothing was queued, so nothing ran: undo this attempt's bookkeeping,
        # or a refused full pass counts as done and the next one is a day away.
        # The next heartbeat retries, so the retry rate is the heartbeat's.
        with _vector_repair_lock:
            if _last_vector_repair_monotonic == now:
                _last_vector_repair_monotonic = last
            if full and _last_full_vector_repair_monotonic == now:
                _last_full_vector_repair_monotonic = last_full
        return False
    return True


def _build_celery_app():
    try:
        from celery import Celery
    except ImportError as exc:
        raise RuntimeError("Celery is not installed. Install thoughtpins[workers].") from exc

    broker = config.CELERY_BROKER_URL or config.REDIS_URL
    backend = config.CELERY_RESULT_BACKEND or config.REDIS_URL
    if not broker:
        raise RuntimeError("CELERY_BROKER_URL or REDIS_URL must be set for Celery workers.")

    app = Celery("thoughtpins", broker=broker, backend=backend)
    app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        task_default_queue=config.CELERY_QUEUE_NAME,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        broker_connection_retry_on_startup=True,
        task_time_limit=900,
        task_soft_time_limit=840,
        # setup_logging routes the root logger through Loguru and its redaction;
        # Celery would otherwise replace those handlers at worker start.
        worker_hijack_root_logger=False,
    )
    return app


celery_app = _build_celery_app()


def _on_worker_ready(sender=None, **kwargs) -> None:
    del sender, kwargs
    record_worker_heartbeat()
    recover_jobs_if_due(force=True)
    dispatch_vector_repair_if_due(full=True)
    logger.info(
        "Celery worker ready on queue {} at revision {}", config.CELERY_QUEUE_NAME, source_revision() or "unknown"
    )


def _on_worker_heartbeat(sender=None, **kwargs) -> None:
    del sender, kwargs
    record_worker_heartbeat()
    recover_jobs_if_due()
    dispatch_vector_repair_if_due()


def _on_worker_shutdown(sender=None, **kwargs) -> None:
    del sender, kwargs
    logger.info("Celery worker shutting down")


def _register_worker_signals() -> None:
    try:
        from celery.signals import heartbeat_sent, worker_ready, worker_shutdown
    except Exception as e:
        logger.warning("Celery signal registration skipped: {}", e)
        return

    worker_ready.connect(_on_worker_ready, weak=False)
    heartbeat_sent.connect(_on_worker_heartbeat, weak=False)
    worker_shutdown.connect(_on_worker_shutdown, weak=False)


_register_worker_signals()


@celery_app.task(name="thoughtpins.ingest_job", bind=True, max_retries=0)
def ingest_job_task(self, job_id: str, user_id: str | None = None) -> dict[str, Any]:
    record_worker_heartbeat()
    logger.info("Celery ingestion job started: {}", job_id)
    run_ingestion_job(job_id, tenant_user_id=user_id)
    record_worker_heartbeat()
    return {"job_id": job_id, "status": "submitted"}


def enqueue_celery_job(job_id: str, user_id: str | None = None) -> None:
    celery_app.send_task("thoughtpins.ingest_job", args=[job_id, user_id], queue=config.CELERY_QUEUE_NAME)


@celery_app.task(name="thoughtpins.index_entry_vectors", bind=True, max_retries=0)
def index_entry_vectors_task(self, entry_id: str, user_id: str) -> dict[str, Any]:
    del self
    return {"entry_id": entry_id, "indexed": index_entry_vectors(entry_id, user_id)}


def enqueue_entry_vector_index(entry_id: str, user_id: str) -> None:
    celery_app.send_task("thoughtpins.index_entry_vectors", args=[entry_id, user_id], queue=config.CELERY_QUEUE_NAME)


@celery_app.task(name="thoughtpins.repair_entry_vectors", bind=True, max_retries=0)
def repair_entry_vectors_task(self, lookback_hours: int | None = None) -> dict[str, Any]:
    del self
    return asdict(repair_entry_vectors(lookback_hours=lookback_hours))


@celery_app.task(
    name="thoughtpins.vault_import",
    bind=True,
    max_retries=0,
    soft_time_limit=3_500,
    time_limit=3_600,
)
def vault_import_task(self, transfer_id: str, user_id: str | None = None) -> dict[str, Any]:
    del self
    record_worker_heartbeat()
    logger.info("Celery vault import started: {}", transfer_id)
    run_vault_import_session(transfer_id, tenant_user_id=user_id)
    record_worker_heartbeat()
    return {"transfer_id": transfer_id, "status": "submitted"}


def enqueue_celery_vault_import(transfer_id: str, user_id: str | None = None) -> None:
    celery_app.send_task("thoughtpins.vault_import", args=[transfer_id, user_id], queue=config.CELERY_QUEUE_NAME)


def main(argv: list[str] | None = None) -> None:
    """Run a production Celery worker with the repository's configured queue."""
    # The worker never called this, so it never initialised Sentry -- the one
    # process whose failures nobody sees was the one not reporting them. It also
    # applies the payload-logger clamp, which matters more here than in the API:
    # extraction and ingestion are where journal text meets the provider SDK.
    setup_logging()
    try:
        record_worker_heartbeat()
    except Exception as exc:
        # Celery keeps retrying the broker while it starts and records the
        # heartbeat once ready. Exiting here would spend Railway's ten restarts
        # while Redis is still coming back, and leave the worker down for good.
        logger.warning("Worker heartbeat not recorded at start ({}); continuing", type(exc).__name__)
    worker_args = argv or [
        "worker",
        "--loglevel",
        config.LOG_LEVEL.upper(),
        "--concurrency",
        str(max(1, config.CELERY_WORKER_CONCURRENCY)),
        "--queues",
        config.CELERY_QUEUE_NAME,
    ]
    logger.info("Starting Celery worker with args: {}", " ".join(worker_args))
    celery_app.worker_main(worker_args)


if __name__ == "__main__":
    main()
