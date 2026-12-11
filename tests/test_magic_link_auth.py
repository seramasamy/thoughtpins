from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def magic_link_enabled(monkeypatch):
    from thoughtpins.config import config

    monkeypatch.setattr(config, "MAGIC_LINK_ENABLED", True)
    monkeypatch.setattr(config, "MAGIC_LINK_ALLOW_REGISTRATION", True)
    monkeypatch.setattr(config, "SYSTEM_LOCKED", False)
    monkeypatch.setattr(config, "EMAIL_PROVIDER", "none")
    return config


def _capture_tokens(monkeypatch) -> list:
    """Capture (token, code) pairs as issued; delivery is off, so no inbox."""
    from thoughtpins import magic_link

    issued: list = []
    original = magic_link.issue_magic_link

    def spy(session, email, **kwargs):
        pair = original(session, email, **kwargs)
        issued.append(pair)
        return pair

    monkeypatch.setattr(magic_link, "issue_magic_link", spy)
    monkeypatch.setattr("thoughtpins.api_routes.auth.issue_magic_link", spy)
    return issued


def test_disabled_by_default(isolated_db):
    from thoughtpins.api import app

    client = TestClient(app)
    assert client.post("/v1/auth/magic-link/request", json={"email": "a@example.com"}).status_code == 404


def test_request_and_consume_creates_account_and_signs_in(isolated_db, magic_link_enabled, monkeypatch):
    from thoughtpins.api import app

    issued = _capture_tokens(monkeypatch)
    client = TestClient(app)

    assert client.post("/v1/auth/magic-link/request", json={"email": "New@Example.com "}).status_code == 200
    assert len(issued) == 1

    consumed = client.post("/v1/auth/magic-link/consume", json={"token": issued[0][0]})
    assert consumed.status_code == 200, consumed.text
    access_token = consumed.json()["access_token"]

    me = client.get("/v1/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "new@example.com"


def test_token_is_single_use(isolated_db, magic_link_enabled, monkeypatch):
    from thoughtpins.api import app

    issued = _capture_tokens(monkeypatch)
    client = TestClient(app)
    client.post("/v1/auth/magic-link/request", json={"email": "once@example.com"})

    assert client.post("/v1/auth/magic-link/consume", json={"token": issued[0][0]}).status_code == 200
    replay = client.post("/v1/auth/magic-link/consume", json={"token": issued[0][0]})
    assert replay.status_code == 400


def test_expired_token_is_rejected(isolated_db, magic_link_enabled, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from thoughtpins.api import app
    from thoughtpins.db import MagicLinkToken
    from thoughtpins.store import get_session

    issued = _capture_tokens(monkeypatch)
    client = TestClient(app)
    client.post("/v1/auth/magic-link/request", json={"email": "stale@example.com"})

    session = get_session()
    try:
        record = session.query(MagicLinkToken).filter(MagicLinkToken.email == "stale@example.com").first()
        record.expires_at_utc = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        session.commit()
    finally:
        session.close()

    assert client.post("/v1/auth/magic-link/consume", json={"token": issued[0][0]}).status_code == 400


def test_forged_token_is_rejected(isolated_db, magic_link_enabled):
    from thoughtpins.api import app

    client = TestClient(app)
    assert client.post("/v1/auth/magic-link/consume", json={"token": "tpm_not_a_real_token_value"}).status_code == 400
    assert client.post("/v1/auth/magic-link/consume", json={"token": "wrong_prefix_aaaaaaaaaaaaaaa"}).status_code == 400


def test_send_rate_limit_is_per_email(isolated_db, magic_link_enabled, monkeypatch):
    """Requesting repeatedly must not keep mailing the address."""
    from thoughtpins.api import app
    from thoughtpins.config import config

    monkeypatch.setattr(config, "MAGIC_LINK_REQUESTS_PER_HOUR", 2)
    issued = _capture_tokens(monkeypatch)
    client = TestClient(app)

    for _ in range(5):
        response = client.post("/v1/auth/magic-link/request", json={"email": "flood@example.com"})
        # Always 200 so the endpoint never reveals whether a limit was hit.
        assert response.status_code == 200

    assert len(issued) == 2


def test_response_does_not_reveal_whether_account_exists(isolated_db, magic_link_enabled, monkeypatch):
    from thoughtpins.api import app

    _capture_tokens(monkeypatch)
    client = TestClient(app)
    client.post("/v1/auth/register", json={"email": "known@example.com", "password": "correct horse battery"})

    known = client.post("/v1/auth/magic-link/request", json={"email": "known@example.com"})
    unknown = client.post("/v1/auth/magic-link/request", json={"email": "unknown@example.com"})

    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()


def test_delivery_failure_is_not_visible_in_response(isolated_db, magic_link_enabled, monkeypatch):
    """A provider that rejects some recipients must not become an oracle."""
    from thoughtpins.api import app
    from thoughtpins.email_delivery import EmailDeliveryError

    def always_fail(**kwargs):
        raise EmailDeliveryError("provider rejected recipient")

    monkeypatch.setattr("thoughtpins.magic_link.send_email", always_fail)
    client = TestClient(app)

    failed = client.post("/v1/auth/magic-link/request", json={"email": "rejected@example.com"})
    assert failed.status_code == 200
    assert failed.json() == {"status": "sent"}


def test_existing_password_account_can_sign_in_by_link(isolated_db, magic_link_enabled, monkeypatch):
    """The recovery path for a forgotten password."""
    from thoughtpins.api import app

    issued = _capture_tokens(monkeypatch)
    client = TestClient(app)
    client.post("/v1/auth/register", json={"email": "forgot@example.com", "password": "correct horse battery"})

    client.post("/v1/auth/magic-link/request", json={"email": "forgot@example.com"})
    consumed = client.post("/v1/auth/magic-link/consume", json={"token": issued[-1][0]})

    assert consumed.status_code == 200
    me = client.get("/v1/me", headers={"Authorization": f"Bearer {consumed.json()['access_token']}"})
    assert me.json()["email"] == "forgot@example.com"


def test_registration_blocked_when_system_locked(isolated_db, magic_link_enabled, monkeypatch):
    from thoughtpins.api import app
    from thoughtpins.config import config

    issued = _capture_tokens(monkeypatch)
    client = TestClient(app)
    client.post("/v1/auth/magic-link/request", json={"email": "locked@example.com"})
    assert len(issued) == 1

    monkeypatch.setattr(config, "SYSTEM_LOCKED", True)
    assert client.post("/v1/auth/magic-link/consume", json={"token": issued[0][0]}).status_code == 403


def test_code_signs_in_and_is_single_use(isolated_db, magic_link_enabled, monkeypatch):
    """The same request must work via code as well as via link."""
    from thoughtpins.api import app

    issued = _capture_tokens(monkeypatch)
    client = TestClient(app)
    client.post("/v1/auth/magic-link/request", json={"email": "coder@example.com"})
    _, code = issued[0]
    assert len(code) == 6 and code.isdigit()

    consumed = client.post("/v1/auth/magic-code/consume", json={"email": "coder@example.com", "code": code})
    assert consumed.status_code == 200, consumed.text
    me = client.get("/v1/me", headers={"Authorization": f"Bearer {consumed.json()['access_token']}"})
    assert me.json()["email"] == "coder@example.com"

    replay = client.post("/v1/auth/magic-code/consume", json={"email": "coder@example.com", "code": code})
    assert replay.status_code == 400


def test_code_accepts_spaced_input(isolated_db, magic_link_enabled, monkeypatch):
    """People paste codes with spaces or dashes."""
    from thoughtpins.api import app

    issued = _capture_tokens(monkeypatch)
    client = TestClient(app)
    client.post("/v1/auth/magic-link/request", json={"email": "spaced@example.com"})
    _, code = issued[0]

    spaced = f"{code[:3]} {code[3:]}"
    assert (
        client.post("/v1/auth/magic-code/consume", json={"email": "spaced@example.com", "code": spaced}).status_code
        == 200
    )


def test_code_brute_force_is_capped(isolated_db, magic_link_enabled, monkeypatch):
    """A 6-digit secret must not be guessable by repeated tries."""
    from thoughtpins.api import app

    issued = _capture_tokens(monkeypatch)
    client = TestClient(app)
    client.post("/v1/auth/magic-link/request", json={"email": "brute@example.com"})
    _, code = issued[0]
    wrong = "000000" if code != "000000" else "111111"

    for _ in range(5):
        assert (
            client.post("/v1/auth/magic-code/consume", json={"email": "brute@example.com", "code": wrong}).status_code
            == 400
        )

    # The correct code must now be refused too: the attempt budget burned it.
    assert (
        client.post("/v1/auth/magic-code/consume", json={"email": "brute@example.com", "code": code}).status_code == 400
    )


def test_code_is_scoped_to_its_own_address(isolated_db, magic_link_enabled, monkeypatch):
    from thoughtpins.api import app

    issued = _capture_tokens(monkeypatch)
    client = TestClient(app)
    client.post("/v1/auth/magic-link/request", json={"email": "owner@example.com"})
    client.post("/v1/auth/magic-link/request", json={"email": "other@example.com"})
    _, owner_code = issued[0]

    stolen = client.post("/v1/auth/magic-code/consume", json={"email": "other@example.com", "code": owner_code})
    assert stolen.status_code == 400


def test_email_contains_both_link_and_code(isolated_db, magic_link_enabled, monkeypatch):
    from thoughtpins import magic_link
    from thoughtpins.store import get_session

    sent: dict = {}

    def capture(**kwargs):
        sent.update(kwargs)

    monkeypatch.setattr(magic_link, "send_email", capture)
    session = get_session()
    try:
        token, code = magic_link.issue_magic_link(session, "both@example.com")
    finally:
        session.close()

    for body in (sent["html"], sent["text"]):
        assert token in body
        assert code in body


def test_production_rejects_logging_provider(monkeypatch):
    """A 'none' provider in production would log links instead of sending."""
    # validate_startup is a classmethod reading class attributes, so these must
    # be patched on Config itself rather than on the config instance.
    from thoughtpins.config import Config, config

    monkeypatch.setattr(Config, "ENVIRONMENT", "production")
    monkeypatch.setattr(Config, "MAGIC_LINK_ENABLED", True)
    monkeypatch.setattr(Config, "EMAIL_PROVIDER", "none")

    problems = config.validate_startup()
    assert any("EMAIL_PROVIDER must deliver real mail" in p for p in problems)


def test_production_requires_short_link_lifetime(monkeypatch):
    from thoughtpins.config import Config, config

    monkeypatch.setattr(Config, "ENVIRONMENT", "production")
    monkeypatch.setattr(Config, "MAGIC_LINK_ENABLED", True)
    monkeypatch.setattr(Config, "EMAIL_PROVIDER", "resend")
    monkeypatch.setattr(Config, "EMAIL_FROM_ADDRESS", "noreply@example.com")
    monkeypatch.setattr(Config, "MAGIC_LINK_TTL_MINUTES", 1440)

    problems = config.validate_startup()
    assert any("MAGIC_LINK_TTL_MINUTES must be 60 or less" in p for p in problems)


def _race_after_lookup(monkeypatch, parties: int = 2):
    """Hold each request just after it has read the token, until all have.

    That is the interleaving parallel requests can produce: every one of them
    has seen the same attempt count, or the same unused token, before any of
    them writes.
    """
    import threading

    from thoughtpins import magic_link

    barrier = threading.Barrier(parties)
    held = threading.local()
    real_utcnow = magic_link._utcnow

    def utcnow():
        if not getattr(held, "done", False):
            held.done = True
            try:
                barrier.wait(timeout=2)
            except threading.BrokenBarrierError:
                pass
        return real_utcnow()

    monkeypatch.setattr(magic_link, "_utcnow", utcnow)


def _run_in_parallel(*calls):
    from concurrent.futures import ThreadPoolExecutor

    def attempt(call):
        try:
            return call()
        except Exception as exc:
            return exc

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return [future.result(timeout=10) for future in [pool.submit(attempt, call) for call in calls]]


def test_parallel_guesses_cannot_get_past_the_last_code_attempt(isolated_db, magic_link_enabled, monkeypatch):
    from thoughtpins import magic_link
    from thoughtpins.db import MagicLinkToken
    from thoughtpins.store import get_session

    with get_session() as session:
        _, code = magic_link.issue_magic_link(session, "race@example.com")
        record = session.query(MagicLinkToken).filter(MagicLinkToken.email == "race@example.com").one()
        record.code_attempts = magic_link.MAX_CODE_ATTEMPTS - 1
        session.commit()
    wrong = "000000" if code != "000000" else "111111"
    checked: list[str] = []
    real_compare = magic_link.secrets.compare_digest

    def compare(a, b):
        checked.append("guess")
        return real_compare(a, b)

    monkeypatch.setattr(magic_link.secrets, "compare_digest", compare)
    _race_after_lookup(monkeypatch)

    def guess():
        with get_session() as session:
            return magic_link.consume_magic_code(session, "race@example.com", wrong)

    results = _run_in_parallel(guess, guess)

    assert all(isinstance(result, magic_link.MagicLinkInvalid) for result in results)
    assert len(checked) == 1, "one attempt was left, so only one guess may be checked"


def test_a_sign_in_link_used_twice_at_once_signs_in_only_once(isolated_db, magic_link_enabled, monkeypatch):
    from thoughtpins import magic_link
    from thoughtpins.store import get_session

    with get_session() as session:
        token, _ = magic_link.issue_magic_link(session, "twice@example.com")
    _race_after_lookup(monkeypatch)

    def consume():
        with get_session() as session:
            return magic_link.consume_magic_link(session, token)

    results = _run_in_parallel(consume, consume)

    assert results.count("twice@example.com") == 1
    assert sum(isinstance(result, magic_link.MagicLinkInvalid) for result in results) == 1
