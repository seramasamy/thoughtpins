"""Whoever proves an email address owns the account registered with it.

Registration accepts an address and a password without proving the inbox, and
production does not send verification mail. A stranger could register
someone's address first; when the owner later arrived through Google or an
emailed link, they landed in that account while the stranger's password still
worked. The first proof of the inbox now removes a password nobody proved and
ends every session.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

ADDRESS = "owner@example.com"
SQUATTER_PASSPHRASE = "squatter chose this password"


@pytest.fixture
def magic_links(monkeypatch):
    from thoughtpins import magic_link
    from thoughtpins.config import config

    for name, value in (
        ("MAGIC_LINK_ENABLED", True),
        ("MAGIC_LINK_ALLOW_REGISTRATION", True),
        ("SYSTEM_LOCKED", False),
        ("EMAIL_PROVIDER", "none"),
    ):
        monkeypatch.setattr(config, name, value)
    issued: list = []
    original = magic_link.issue_magic_link

    def capture(session, email, **kwargs):
        pair = original(session, email, **kwargs)
        issued.append(pair)
        return pair

    monkeypatch.setattr(magic_link, "issue_magic_link", capture)
    monkeypatch.setattr("thoughtpins.api_routes.auth.issue_magic_link", capture)
    return issued


def _squatter_signs_up(client: TestClient) -> str:
    assert client.post("/v1/auth/register", json={"email": ADDRESS, "password": SQUATTER_PASSPHRASE}).status_code == 200
    login = client.post("/v1/auth/login", json={"identifier": ADDRESS, "password": SQUATTER_PASSPHRASE})
    assert login.status_code == 200
    return login.json()["access_token"]


def _google_identity(monkeypatch, *, email: str, verified: bool = True) -> None:
    from thoughtpins.oauth import OAuthIdentity

    monkeypatch.setattr(
        "thoughtpins.api.verify_oauth_id_token",
        lambda provider, token: OAuthIdentity(
            provider="google", subject="google-owner", email=email, email_verified=verified, audience="google-client"
        ),
    )


def _me(client: TestClient, token: str) -> int:
    return client.get("/v1/me", headers={"Authorization": f"Bearer {token}"}).status_code


def test_an_emailed_link_takes_the_account_back_from_a_squatter(isolated_db, magic_links) -> None:
    from thoughtpins.api import app

    client = TestClient(app)
    squatter_token = _squatter_signs_up(client)

    client.post("/v1/auth/magic-link/request", json={"email": ADDRESS})
    owner = client.post("/v1/auth/magic-link/consume", json={"token": magic_links[-1][0]})

    assert owner.status_code == 200
    assert owner.json()["password_removed"] is True
    assert _me(client, owner.json()["access_token"]) == 200
    assert _me(client, squatter_token) == 401
    assert (
        client.post("/v1/auth/login", json={"identifier": ADDRESS, "password": SQUATTER_PASSPHRASE}).status_code == 401
    )


def test_a_google_sign_in_takes_the_account_back_from_a_squatter(isolated_db, monkeypatch) -> None:
    from thoughtpins.api import app

    client = TestClient(app)
    squatter_token = _squatter_signs_up(client)
    _google_identity(monkeypatch, email=ADDRESS)

    owner = client.post("/v1/auth/oauth", json={"provider": "google", "id_token": "a-google-signed-identity-token"})

    assert owner.status_code == 200, owner.text
    assert owner.json()["password_removed"] is True
    assert _me(client, owner.json()["access_token"]) == 200
    assert _me(client, squatter_token) == 401
    assert (
        client.post("/v1/auth/login", json={"identifier": ADDRESS, "password": SQUATTER_PASSPHRASE}).status_code == 401
    )


def test_a_password_set_after_the_address_was_proven_is_kept(isolated_db, monkeypatch) -> None:
    from thoughtpins.api import app
    from thoughtpins.email_verification import mark_email_verified
    from thoughtpins.store import get_session
    from thoughtpins.users import get_user_by_email

    client = TestClient(app)
    _squatter_signs_up(client)
    with get_session() as session:
        # As if the owner had already proven the inbox and then chosen this password.
        user = get_user_by_email(ADDRESS, session=session)
        assert user is not None
        mark_email_verified(user)
        session.commit()
    _google_identity(monkeypatch, email=ADDRESS)

    proven = client.post("/v1/auth/oauth", json={"provider": "google", "id_token": "a-google-signed-identity-token"})
    assert proven.status_code == 200
    assert proven.json()["password_removed"] is False
    assert (
        client.post("/v1/auth/login", json={"identifier": ADDRESS, "password": SQUATTER_PASSPHRASE}).status_code == 200
    )


def test_a_provider_that_does_not_vouch_for_the_address_changes_nothing(isolated_db, monkeypatch) -> None:
    from thoughtpins.api import app

    client = TestClient(app)
    _squatter_signs_up(client)
    _google_identity(monkeypatch, email=ADDRESS, verified=False)

    client.post("/v1/auth/oauth", json={"provider": "google", "id_token": "an-unverified-google-identity-token"})

    assert (
        client.post("/v1/auth/login", json={"identifier": ADDRESS, "password": SQUATTER_PASSPHRASE}).status_code == 200
    )
