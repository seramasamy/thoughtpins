from __future__ import annotations

import hashlib

import pytest
from cryptography.fernet import Fernet


def test_shared_chunks_are_encrypted_scoped_and_removed_on_cancel(isolated_db, monkeypatch):
    from thoughtpins.config import config
    from thoughtpins.db import VaultImportChunk
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user
    from thoughtpins.vault.transfer_storage import read_range
    from thoughtpins.vault.transfers import (
        append_vault_import_chunk,
        cancel_vault_import_session,
        create_vault_import_session,
    )

    monkeypatch.setattr(config, "DATA_ENCRYPTION_KEY", Fernet.generate_key().decode())
    content = b"fictional private vault bytes"
    with get_session() as session:
        owner = get_or_create_default_user(session=session).id
        transfer = create_vault_import_session(
            session,
            user_id=owner,
            filename="fixture.zip",
            expected_bytes=len(content),
            archive_sha256=None,
            mode="auto",
            conflict_policy="skip",
        )
        append_vault_import_chunk(
            session,
            user_id=owner,
            transfer_id=transfer.id,
            offset=0,
            content=content,
            chunk_sha256=hashlib.sha256(content).hexdigest(),
        )
        row = session.query(VaultImportChunk).one()
        assert content not in row.payload
        assert read_range(session, user_id=owner, transfer_id=transfer.id, offset=0, size=len(content)) == content
        with pytest.raises(RuntimeError, match="unavailable"):
            read_range(session, user_id="another-user", transfer_id=transfer.id, offset=0, size=len(content))
        cancel_vault_import_session(session, user_id=owner, transfer_id=transfer.id)
        assert session.query(VaultImportChunk).count() == 0


def test_invalid_final_digest_rolls_back_only_the_unaccepted_chunk(isolated_db):
    from thoughtpins.store import get_session
    from thoughtpins.users import get_or_create_default_user
    from thoughtpins.vault.transfer_storage import read_range
    from thoughtpins.vault.transfers import append_vault_import_chunk, create_vault_import_session

    with get_session() as session:
        owner = get_or_create_default_user(session=session).id
        transfer = create_vault_import_session(
            session,
            user_id=owner,
            filename="fixture.zip",
            expected_bytes=2,
            archive_sha256=hashlib.sha256(b"ab").hexdigest(),
            mode="auto",
            conflict_policy="skip",
        )
        transfer_id = transfer.id
        append_vault_import_chunk(
            session,
            user_id=owner,
            transfer_id=transfer_id,
            offset=0,
            content=b"a",
            chunk_sha256=hashlib.sha256(b"a").hexdigest(),
        )
        with pytest.raises(ValueError, match="Completed vault archive"):
            append_vault_import_chunk(
                session,
                user_id=owner,
                transfer_id=transfer_id,
                offset=1,
                content=b"x",
                chunk_sha256=hashlib.sha256(b"x").hexdigest(),
            )
        session.rollback()
        assert read_range(session, user_id=owner, transfer_id=transfer_id, offset=0, size=1) == b"a"
        completed = append_vault_import_chunk(
            session,
            user_id=owner,
            transfer_id=transfer_id,
            offset=1,
            content=b"b",
            chunk_sha256=hashlib.sha256(b"b").hexdigest(),
        )
        assert completed.status == "upload_ready"


def _staged_upload(session, owner: str, content: bytes = b"fictional vault bytes"):
    from thoughtpins.vault.transfers import append_vault_import_chunk, create_vault_import_session

    transfer = create_vault_import_session(
        session,
        user_id=owner,
        filename="fixture.zip",
        expected_bytes=len(content),
        archive_sha256=None,
        mode="auto",
        conflict_policy="skip",
    )
    return append_vault_import_chunk(
        session,
        user_id=owner,
        transfer_id=transfer.id,
        offset=0,
        content=content,
        chunk_sha256=hashlib.sha256(content).hexdigest(),
    )


def _owner(session) -> str:
    from thoughtpins.users import get_or_create_default_user

    return get_or_create_default_user(session=session).id


def test_an_account_can_have_only_one_vault_import_being_processed(isolated_db):
    from fastapi.testclient import TestClient

    from thoughtpins.api import app
    from thoughtpins.db import VaultImportSession
    from thoughtpins.store import get_session

    client = TestClient(app)
    body = {"filename": "vault.zip", "expected_bytes": 1024, "mode": "auto"}
    first = client.post("/v1/import/obsidian/uploads", json=body)
    with get_session() as session:
        session.get(VaultImportSession, first.json()["id"]).status = "running"
        session.commit()
    second = client.post("/v1/import/obsidian/uploads", json=body)

    assert first.status_code == 201, first.text
    assert second.status_code == 409, second.text


def test_a_new_upload_replaces_an_idle_one_whose_id_the_browser_lost(isolated_db):
    """The web app knows its import only by an id in browser storage, which a reload can lose."""
    from fastapi.testclient import TestClient

    from thoughtpins.api import app
    from thoughtpins.store import get_session
    from thoughtpins.vault import transfer_storage, transfers

    with get_session() as session:
        owner = _owner(session)
        lost = _staged_upload(session, owner).id
    client = TestClient(app)

    replacement = client.post("/v1/import/obsidian/uploads", json={"filename": "vault.zip", "expected_bytes": 1024})

    assert replacement.status_code == 201, replacement.text
    with get_session() as session:
        replaced = transfers.get_vault_import_session(session, user_id=owner, transfer_id=lost)
        assert replaced is not None and replaced.status == "canceled"
        assert not transfer_storage.has_chunks(session, user_id=owner, transfer_id=lost)


def test_staged_chunks_an_account_holds_are_capped(isolated_db, monkeypatch):
    from thoughtpins.store import get_session
    from thoughtpins.vault import transfers

    with get_session() as session:
        owner = _owner(session)
        earlier = _staged_upload(session, owner, b"x" * 600)
        earlier.status = "failed"
        session.commit()
        monkeypatch.setattr(transfers, "MAX_STAGED_BYTES", 1_000, raising=False)
        with pytest.raises(transfers.VaultTransferStateError, match="still being cleared"):
            _staged_upload(session, owner, b"y" * 500)


def test_a_failed_import_removes_its_staged_chunks(isolated_db, monkeypatch):
    from thoughtpins.store import get_session
    from thoughtpins.vault import transfer_storage, transfers

    def broken_import(*args, **kwargs):
        raise RuntimeError("fixture import failure")

    monkeypatch.setattr(transfers, "enqueue_vault_import_session", lambda transfer_id, user_id=None: None)
    monkeypatch.setattr(transfers, "import_obsidian_vault", broken_import)
    with get_session() as session:
        owner = _owner(session)
        transfer = _staged_upload(session, owner)
        transfers.queue_vault_import_operation(session, user_id=owner, transfer_id=transfer.id, operation="preview")
        transfer_id = transfer.id

    transfers.run_vault_import_session(transfer_id, owner)

    with get_session() as session:
        failed = transfers.get_vault_import_session(session, user_id=owner, transfer_id=transfer_id)
        assert failed is not None and failed.status == "failed"
        assert not transfer_storage.has_chunks(session, user_id=owner, transfer_id=transfer_id)
        # People see that it failed, not the exception's own text.
        assert failed.error == "Vault import failed (RuntimeError)."


def _stale_running_import(session, owner: str, *, started_minutes_ago: int):
    from datetime import datetime, timedelta, timezone

    transfer = _staged_upload(session, owner)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    transfer.status = "running"
    transfer.operation = "preview"
    transfer.verified_sha256 = hashlib.sha256(b"fictional vault bytes").hexdigest()
    transfer.started_at_utc = now - timedelta(minutes=started_minutes_ago)
    transfer.updated_at_utc = now - timedelta(minutes=16)
    session.commit()
    return transfer.id


def test_an_import_that_keeps_dying_is_failed_instead_of_requeued_forever(isolated_db, monkeypatch):
    from thoughtpins.store import get_session
    from thoughtpins.vault import transfer_storage, transfers

    queued: list[str] = []
    monkeypatch.setattr(
        transfers, "enqueue_vault_import_session", lambda transfer_id, user_id=None: queued.append(transfer_id)
    )
    with get_session() as session:
        owner = _owner(session)
        transfer_id = _stale_running_import(session, owner, started_minutes_ago=3 * 60)

    assert transfers.recover_vault_import_sessions(stale_after_seconds=900) == 0

    assert queued == []
    with get_session() as session:
        failed = transfers.get_vault_import_session(session, user_id=owner, transfer_id=transfer_id)
        assert failed is not None and failed.status == "failed"
        assert not transfer_storage.has_chunks(session, user_id=owner, transfer_id=transfer_id)


def test_a_recently_started_stale_import_is_retried_and_keeps_its_first_start_time(isolated_db, monkeypatch):
    from thoughtpins.store import get_session
    from thoughtpins.vault import transfers

    queued: list[str] = []
    monkeypatch.setattr(
        transfers, "enqueue_vault_import_session", lambda transfer_id, user_id=None: queued.append(transfer_id)
    )
    with get_session() as session:
        owner = _owner(session)
        transfer_id = _stale_running_import(session, owner, started_minutes_ago=20)
        stale = transfers.get_vault_import_session(session, user_id=owner, transfer_id=transfer_id)
        assert stale is not None
        first_start = stale.started_at_utc

    assert transfers.recover_vault_import_sessions(stale_after_seconds=900) == 1
    assert queued == [transfer_id]
    transfers.run_vault_import_session(transfer_id, owner)

    with get_session() as session:
        retried = transfers.get_vault_import_session(session, user_id=owner, transfer_id=transfer_id)
        assert retried is not None and retried.started_at_utc == first_start


def test_expired_sessions_are_swept_with_their_chunks(isolated_db):
    """The sweep itself; scheduling it belongs to the worker."""
    from datetime import datetime, timedelta, timezone

    from thoughtpins.db import User
    from thoughtpins.store import get_session
    from thoughtpins.vault import transfer_storage, transfers

    with get_session() as session:
        owner = _owner(session)
        lapsed = _staged_upload(session, owner)
        lapsed.expires_at_utc = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        session.commit()
        lapsed_id = lapsed.id
        # Another account's upload: a new upload replaces its own account's idle one.
        other = User(display_name="Another account")
        session.add(other)
        session.commit()
        other_id = other.id
        current_id = _staged_upload(session, other_id, b"a newer upload").id

    assert transfers.cleanup_expired_vault_import_sessions() == 1

    with get_session() as session:
        swept = transfers.get_vault_import_session(session, user_id=owner, transfer_id=lapsed_id)
        assert swept is not None and swept.status == "expired"
        assert not transfer_storage.has_chunks(session, user_id=owner, transfer_id=lapsed_id)
        assert transfer_storage.has_chunks(session, user_id=other_id, transfer_id=current_id)
