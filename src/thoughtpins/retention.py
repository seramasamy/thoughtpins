"""Periodic cleanup of operational rows that nothing else removes.

The worker's recovery tick runs this at most once an hour. Every step is
bounded per pass, so a backlog drains over several passes rather than in one
long transaction, and a failing step never stops the others.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import or_
from sqlalchemy.orm import Query, Session

from thoughtpins.db import AuthSession, IngestionJob, User
from thoughtpins.idempotency import purge_expired_records
from thoughtpins.magic_link import purge_expired_tokens
from thoughtpins.store import get_session, tenant_session
from thoughtpins.vault.transfers import cleanup_expired_vault_import_sessions

SWEEP_INTERVAL_SECONDS = 3_600
BATCH_LIMIT = 1_000
# A signed-out or lapsed session stays listed for a while, then goes.
ENDED_SESSION_DAYS = 30
# Long enough to look into a bad save; after that the entry is the record.
JOB_TEXT_DAYS = 7

_last_sweep_monotonic: float | None = None

TenantStep = Callable[[Session, str, int], int]


def sweep_retention_if_due() -> int:
    """Run the sweep when an interval has passed since the last one."""
    global _last_sweep_monotonic
    now = time.monotonic()
    if _last_sweep_monotonic is not None and now - _last_sweep_monotonic < SWEEP_INTERVAL_SECONDS:
        return 0
    _last_sweep_monotonic = now
    return sweep_retention()


def sweep_retention() -> int:
    """Remove or clear expired operational rows; returns how many were touched."""
    touched = 0
    steps: list[tuple[str, Callable[[], int]]] = [
        ("vault import sessions", cleanup_expired_vault_import_sessions),
        ("magic-link tokens", _purge_magic_link_tokens),
        ("auth sessions", _purge_ended_auth_sessions),
        ("idempotency records", lambda: _walk_tenants(_user_ids(deleted=False), purge_expired_records)),
        ("ingestion job text", lambda: _walk_tenants(_user_ids(deleted=False), _clear_settled_job_text)),
        ("deleted accounts' jobs", lambda: _walk_tenants(_user_ids(deleted=True), _delete_jobs)),
    ]
    for label, step in steps:
        try:
            touched += step()
        except Exception as exc:
            logger.warning("Retention sweep of {} failed ({})", label, type(exc).__name__)
    if touched:
        logger.info("Retention sweep removed or cleared {} row(s)", touched)
    return touched


def _purge_magic_link_tokens() -> int:
    session = get_session()
    try:
        return purge_expired_tokens(session)
    finally:
        session.close()


def _purge_ended_auth_sessions() -> int:
    # Sign-in rows are read before any tenant is known, so this table has no
    # row-level security and needs no tenant walk.
    cutoff = _utcnow() - timedelta(days=ENDED_SESSION_DAYS)
    session = get_session()
    try:
        ended = session.query(AuthSession.id).filter(
            or_(AuthSession.revoked_at_utc < cutoff, AuthSession.expires_at_utc < cutoff)
        )
        ids = _ids(ended, BATCH_LIMIT)
        if ids:
            session.query(AuthSession).filter(AuthSession.id.in_(ids)).delete(synchronize_session=False)
            session.commit()
        return len(ids)
    finally:
        session.close()


def _walk_tenants(user_ids: list[str], step: TenantStep) -> int:
    """Run a step per account, each in a session scoped to that account.

    A fresh tenant session per account, never a nested tenant context: on
    PostgreSQL the tenant is applied when a transaction begins.
    """
    done = 0
    for user_id in user_ids:
        if done >= BATCH_LIMIT:
            break
        with tenant_session(user_id) as session:
            done += step(session, user_id, BATCH_LIMIT - done)
            session.commit()
    return done


def _clear_settled_job_text(session: Session, user_id: str, limit: int) -> int:
    # Once a job has saved its entry, the entry holds the words, and nothing
    # reads the job's copy again: a completed job is never claimed, relayed or
    # retried, and duplicates are matched by key, not text. A job that
    # completed without an entry keeps its text, which is then the only copy.
    settled = session.query(IngestionJob.id).filter(
        IngestionJob.user_id == user_id,
        IngestionJob.status == "completed",
        IngestionJob.entry_id.isnot(None),
        IngestionJob.finished_at_utc < _utcnow() - timedelta(days=JOB_TEXT_DAYS),
        IngestionJob.raw_text != "",
    )
    ids = _ids(settled, limit)
    if ids:
        session.query(IngestionJob).filter(IngestionJob.id.in_(ids)).update(
            {IngestionJob.raw_text: ""}, synchronize_session=False
        )
    return len(ids)


def _delete_jobs(session: Session, user_id: str, limit: int) -> int:
    # Account deletion removes every job. This catches rows a writer added
    # afterwards (job writers did not always take the account lock), which
    # would otherwise keep their journal text indefinitely.
    ids = _ids(session.query(IngestionJob.id).filter(IngestionJob.user_id == user_id), limit)
    if ids:
        session.query(IngestionJob).filter(IngestionJob.id.in_(ids)).delete(synchronize_session=False)
    return len(ids)


def _user_ids(*, deleted: bool) -> list[str]:
    session = get_session()
    try:
        marker = User.deleted_at_utc.isnot(None) if deleted else User.deleted_at_utc.is_(None)
        return [str(row[0]) for row in session.query(User.id).filter(marker).order_by(User.id).all()]
    finally:
        session.close()


def _ids(query: Query, limit: int) -> list[str]:
    return [str(row[0]) for row in query.limit(max(1, limit)).all()]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)
