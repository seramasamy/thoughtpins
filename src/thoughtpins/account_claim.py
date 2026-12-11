"""Give an account to whoever proves its email address.

Registration takes an email address and a password without proving the inbox
(the hosted service does not send verification mail), so anyone could register
someone else's address first. The first time the address's owner proves the
inbox, through a Google account that vouches for it or an emailed link or code,
a password that came from that unproven registration is removed and every
existing session ends. Only the proven owner keeps access, and they can set a
new password from Sign-in methods with an emailed code.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from thoughtpins.db import AuthSession, User


def email_is_proven(user: User) -> bool:
    """Whether control of this account's email address has ever been shown."""
    verification = (user.preferences_json or {}).get("email_verification") or {}
    return bool(verification.get("verified"))


def release_unproven_password(session: Session, user: User) -> bool:
    """Drop a password nobody proved the inbox for. Call before recording the proof.

    Returns True when a password was removed. Every session ends with it, so a
    stranger who registered the address first is signed out everywhere.
    """
    if email_is_proven(user) or not user.password_hash:
        return False
    user.password_hash = None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for auth_session in session.query(AuthSession).filter(
        AuthSession.user_id == user.id, AuthSession.revoked_at_utc.is_(None)
    ):
        auth_session.revoked_at_utc = now
    return True
