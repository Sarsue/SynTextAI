"""Session tokens and the cookie that carries them.

A signed-in browser proves who it is with a session token: 256 bits of
randomness the server minted at login. The browser holds it in an httpOnly
cookie it cannot read from JavaScript, so a script-injection bug on the page
cannot steal it; the server stores only its SHA-256 hash, so a leaked database
cannot reconstruct it. This is the same shape as an API key and deliberately not
a password: there is no dictionary behind a random token, so a slow hash would
only add latency to every request for nothing.

This module makes and hashes the token and knows the cookie's rules. It does not
touch the database (that is AsyncAuthRepository) and does not decide access
(that is core/auth). Keeping those apart is what lets the cookie policy live in
one place.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Tuple

from fastapi import Response

from .urls import public_app_url

# The cookie name. Short and not advertising the framework. Changing it logs
# everyone out, which is harmless.
COOKIE_NAME = "sx_session"

# How long a session lasts without use. Refreshed on use (see the repository), so
# an active user is not logged out mid-week, while an abandoned session dies.
SESSION_TTL = timedelta(days=14)

_TOKEN_BYTES = 32  # 256 bits


def new_session_token() -> Tuple[str, str]:
    """A fresh (raw_token, token_hash). The raw token is handed to the browser
    once, here, and never stored; only the hash is kept."""
    raw = secrets.token_urlsafe(_TOKEN_BYTES)
    return raw, hash_token(raw)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def tokens_match(raw: str, stored_hash: str) -> bool:
    """Constant-time check of a presented token against a stored hash."""
    return hmac.compare_digest(hash_token(raw or ""), stored_hash or "")


def _cookie_secure() -> bool:
    """Whether to mark the cookie Secure (https only).

    On when the app is served over https, off for local http development, where
    a Secure cookie would simply never be sent and sign-in would appear to do
    nothing. Derived from APP_URL so there is one source of truth for "where this
    app lives" rather than a second flag to keep in step.
    """
    return public_app_url().lower().startswith("https://")


def set_session_cookie(response: Response, raw_token: str) -> None:
    """Attach the session cookie to a response.

    httpOnly so page scripts cannot read it, SameSite=Lax so another site cannot
    ride it on a cross-site POST while ordinary top-level navigation to the app
    still carries it, Secure in production, Path=/ so it reaches every route, and
    Max-Age matching the session's life so the browser forgets it on schedule.
    """
    response.set_cookie(
        key=COOKIE_NAME,
        value=raw_token,
        max_age=int(SESSION_TTL.total_seconds()),
        httponly=True,
        secure=_cookie_secure(),
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    """Remove the session cookie. Flags must match set_session_cookie or some
    browsers keep the old one."""
    response.delete_cookie(
        key=COOKIE_NAME,
        httponly=True,
        secure=_cookie_secure(),
        samesite="lax",
        path="/",
    )
