"""Operational rows that nothing else removed are swept on the worker's tick.

Expired idempotency records (each holding a stored response), ended sign-in
sessions, sign-in tokens and abandoned vault uploads used to stay forever, and
a finished job kept a plaintext copy of its entry. Each step is checked to
remove what has lapsed and to keep what is still live.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

import pytest


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _user(email: str) -> str:
    from thoughtpins.users import register_user

    return register_user(email=email).id


def test_expired_idempotency_records_are_deleted_and_live_ones_kept(isolated_db):
    from thoughtpins.db import ApiIdempotencyRecord
    from thoughtpins.retention import sweep_retention
    from thoughtpins.store import get_session

    user_id = _user("idempotency@example.com")
    with get_session() as session:
        for key, hours in (("expired-key-01", -1), ("live-key-0001", 1)):
            session.add(
                ApiIdempotencyRecord(
                    user_id=user_id,
                    scope="POST /v1/chat",
                    idempotency_key=key,
                    request_hash="0" * 64,
                    status="completed",
                    expires_at_utc=_utcnow() + timedelta(hours=hours),
                )
            )
        session.commit()

    sweep_retention()

    with get_session() as session:
        assert [row.idempotency_key for row in session.query(ApiIdempotencyRecord)] == ["live-key-0001"]


def test_sessions_ended_more_than_a_month_ago_are_deleted(isolated_db):
    from thoughtpins.db import AuthSession
    from thoughtpins.retention import sweep_retention
    from thoughtpins.store import get_session

    user_id = _user("sessions-sweep@example.com")
    now = _utcnow()
    sessions = {
        "revoked-long-ago": (now - timedelta(days=31), now + timedelta(days=5)),
        "expired-long-ago": (None, now - timedelta(days=31)),
        "revoked-yesterday": (now - timedelta(days=1), now + timedelta(days=5)),
        "active": (None, now + timedelta(days=5)),
    }
    with get_session() as session:
        for label, (revoked_at, expires_at) in sessions.items():
            session.add(
                AuthSession(
                    user_id=user_id,
                    refresh_token_hash=label,
                    revoked_at_utc=revoked_at,
                    expires_at_utc=expires_at,
                )
            )
        session.commit()

    sweep_retention()

    with get_session() as session:
        kept = sorted(row.refresh_token_hash for row in session.query(AuthSession))
    assert kept == ["active", "revoked-yesterday"]


def test_long_expired_sign_in_tokens_are_deleted(isolated_db):
    from thoughtpins.db import MagicLinkToken
    from thoughtpins.retention import sweep_retention
    from thoughtpins.store import get_session

    with get_session() as session:
        for label, expires_at in (("old", _utcnow() - timedelta(days=8)), ("fresh", _utcnow() + timedelta(minutes=10))):
            session.add(MagicLinkToken(email=f"{label}@example.com", token_hash=label, expires_at_utc=expires_at))
        session.commit()

    sweep_retention()

    with get_session() as session:
        assert [row.token_hash for row in session.query(MagicLinkToken)] == ["fresh"]


def test_an_abandoned_vault_upload_is_expired_and_its_chunks_removed(isolated_db):
    from thoughtpins.db import VaultImportChunk, VaultImportSession
    from thoughtpins.retention import sweep_retention
    from thoughtpins.store import get_session
    from thoughtpins.vault.transfers import append_vault_import_chunk, create_vault_import_session

    user_id = _user("vault-sweep@example.com")
    chunk = b"PK" + b"\0" * 62
    with get_session() as session:
        transfer = create_vault_import_session(
            session,
            user_id=user_id,
            filename="vault.zip",
            expected_bytes=len(chunk) * 2,
            archive_sha256=None,
            mode="auto",
            conflict_policy="skip",
        )
        append_vault_import_chunk(
            session,
            user_id=user_id,
            transfer_id=transfer.id,
            offset=0,
            content=chunk,
            chunk_sha256=hashlib.sha256(chunk).hexdigest(),
        )
        transfer.expires_at_utc = _utcnow() - timedelta(minutes=1)
        session.commit()
        transfer_id = transfer.id

    sweep_retention()

    with get_session() as session:
        assert session.get(VaultImportSession, transfer_id).status == "expired"
        assert session.query(VaultImportChunk).filter(VaultImportChunk.transfer_id == transfer_id).count() == 0


def test_a_settled_job_drops_its_copy_of_the_text_and_other_jobs_keep_theirs(isolated_db):
    from thoughtpins.db import IngestionJob, RawEntry
    from thoughtpins.retention import sweep_retention
    from thoughtpins.store import get_session

    user_id = _user("job-text@example.com")
    long_ago, recently = _utcnow() - timedelta(days=8), _utcnow() - timedelta(days=1)
    with get_session() as session:
        entry = RawEntry(user_id=user_id, raw_text="Saved.", content_hash="h", processed_status="completed")
        session.add(entry)
        session.flush()
        jobs = {
            "settled": ("completed", entry.id, long_ago),
            "settled-recently": ("completed", entry.id, recently),
            # The only copy of a note that was never stored.
            "completed-without-entry": ("completed", None, long_ago),
            "dead-letter": ("dead_letter", entry.id, long_ago),
        }
        for label, (status, entry_id, finished_at) in jobs.items():
            session.add(
                IngestionJob(
                    user_id=user_id,
                    raw_text=label,
                    status=status,
                    entry_id=entry_id,
                    finished_at_utc=finished_at,
                )
            )
        session.commit()

    sweep_retention()

    with get_session() as session:
        texts = sorted(row.raw_text for row in session.query(IngestionJob))
    assert texts == ["", "completed-without-entry", "dead-letter", "settled-recently"]


def test_jobs_left_on_a_deleted_account_are_deleted(isolated_db):
    from thoughtpins.data_lifecycle import delete_user_data
    from thoughtpins.db import IngestionJob
    from thoughtpins.retention import sweep_retention
    from thoughtpins.store import get_session

    deleted_id = _user("deleted-sweep@example.com")
    active_id = _user("active-sweep@example.com")
    with get_session() as session:
        delete_user_data(session, deleted_id)
        session.commit()
        # A writer that raced the deletion, from before job writers took the lock.
        session.add(IngestionJob(user_id=deleted_id, raw_text="Journal text after deletion.", status="pending"))
        session.add(IngestionJob(user_id=active_id, raw_text="Still queued.", status="pending"))
        session.commit()

    sweep_retention()

    with get_session() as session:
        assert [row.user_id for row in session.query(IngestionJob)] == [active_id]


def test_the_worker_tick_runs_the_sweep_at_most_once_an_hour(monkeypatch):
    pytest.importorskip("celery")
    from thoughtpins.config import config

    monkeypatch.setattr(config, "CELERY_BROKER_URL", "memory://")
    monkeypatch.setattr(config, "CELERY_RESULT_BACKEND", "cache+memory://")
    monkeypatch.setattr(config, "REDIS_URL", "")
    import thoughtpins.retention as retention
    import thoughtpins.worker as worker

    clock = [1_000.0]
    sweeps: list[float] = []
    monkeypatch.setattr(worker.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(worker, "recover_pending_jobs", lambda: 0)
    monkeypatch.setattr(worker, "recover_vault_import_sessions", lambda: 0)
    monkeypatch.setattr(retention, "_last_sweep_monotonic", None)
    monkeypatch.setattr("thoughtpins.worker._last_recovery_monotonic", 0.0)

    def sweep() -> int:
        sweeps.append(clock[0])
        return 0

    monkeypatch.setattr(retention, "sweep_retention", sweep)

    worker.recover_jobs_if_due(force=True)
    clock[0] += 60
    worker.recover_jobs_if_due(force=True)
    clock[0] += retention.SWEEP_INTERVAL_SECONDS
    worker.recover_jobs_if_due(force=True)

    assert sweeps == [1_000.0, 1_000.0 + 60 + retention.SWEEP_INTERVAL_SECONDS]
