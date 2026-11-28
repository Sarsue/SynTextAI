"""Hashing and checking account passwords.

A password is short and chosen by a human, so it is guessable, and the only
defense once a database leaks is that each guess is expensive to try. That is
the whole reason this is not the SHA-256 used for API keys and sessions, which
are long random strings with no dictionary behind them.

The expensive, constant-time part is argon2id, done by the argon2-cffi library.
Rolling that by hand is exactly the mistake this file exists to avoid: the
library salts every hash, picks safe parameters, compares in constant time, and
tells us when a stored hash was made with weaker parameters than today's so we
can quietly upgrade it on the next correct login.

Nothing here reads or writes the database or decides anything about access. It
turns a password into a hash and checks a password against one, and nothing else.
"""
from __future__ import annotations

import logging
from typing import Optional, Tuple

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError

logger = logging.getLogger(__name__)

# Library defaults are the current argon2id recommendation. Kept explicit and in
# one place so a future raise of the cost is a one-line change here, and every
# existing hash upgrades itself on the owner's next login via needs_rehash.
_hasher = PasswordHasher()

# A floor, not a policy. Long matters far more than complex, so the only rule is
# length; everything else (common-password lists, breach checks) is a later
# addition that belongs here, not scattered across the routes.
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 1024  # argon2 is not meant to hash megabytes; refuse abuse.


def password_rejection(password: str) -> Optional[str]:
    """Why this password is unacceptable, or None if it is fine.

    Returned as a message rather than raised so a route can answer the form
    cleanly. This is the server-side check; the frontend's matching check is a
    convenience, not the guard.
    """
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if len(password) > MAX_PASSWORD_LENGTH:
        return "Password is too long."
    return None


def hash_password(password: str) -> str:
    """The argon2id hash to store. Salted internally, so two equal passwords
    produce different hashes."""
    return _hasher.hash(password)


def verify_password(password: str, stored_hash: Optional[str]) -> Tuple[bool, Optional[str]]:
    """Check a password against a stored hash.

    Returns (ok, new_hash). new_hash is set only when the password was correct
    AND the stored hash was made with weaker parameters than today's, so the
    caller can write the upgraded hash back. ok is False for a missing hash (an
    account with no password), which is what makes a passwordless row refuse
    sign-in rather than accept anything.

    The library compares in constant time; a missing hash still returns False
    without a fast path that would leak, because the account-not-found and
    wrong-password routes already answer identically above this.
    """
    if not stored_hash:
        return False, None
    try:
        _hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False, None
    new_hash = None
    try:
        if _hasher.check_needs_rehash(stored_hash):
            new_hash = _hasher.hash(password)
    except Exception:
        # Re-hash is an optimisation; never fail a correct login over it.
        new_hash = None
    return True, new_hash
