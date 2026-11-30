"""Local sign-in: register, login, logout, who-am-I, and password reset.

This is the whole of how a person gets into the app now that Firebase is gone.
The rules that matter for safety live here and are worth stating plainly:

  - A password is checked with argon2 (core/passwords); it is never stored or
    logged in the clear.
  - A signed-in browser carries an httpOnly session cookie (core/sessions); the
    token behind it is random and stored only as a hash.
  - Login answers every failure the same way, and a reset request answers the
    same way whether or not the address exists, so neither can be used to learn
    which emails are registered. Registration is the one place that says "this
    email is taken", because a person has to know their sign-up did not take.
  - Everything is rate limited, because the thing an attacker does here is
    guess.

Account creation reuses the existing organization/workspace/invite flow in
routes/users.py, so a locally-registered account is indistinguishable from the
Firebase-era ones everywhere downstream.
"""
import logging
import os
import re
import secrets
from datetime import timedelta
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..core.auth import authenticate_user, get_store
from ..core.passwords import hash_password, verify_password, password_rejection
from ..core import sessions as sessions_mod
from ..core.rate_limit import limiter, AUTH_RATE_LIMIT
from ..repositories.repository_manager import RepositoryManager
from ..services import email_service
from .users import _start_organization, _record_joins

logger = logging.getLogger(__name__)

auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

PASSWORD_RESET_TTL = timedelta(hours=1)

# Good enough to reject an obviously-not-an-address input before any work. Real
# validity is whether mail to it is deliverable, which no regex can decide, so
# this stays deliberately loose rather than rejecting valid odd addresses.
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# A throwaway argon2 hash to verify against when no account exists, so a login
# for an unknown email takes about as long as one for a real account and does
# not become a timing oracle for which emails are registered.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def _open_registration() -> bool:
    """Whether anyone may create an account, or only invited people.

    On ("true", the default) is the self-hosted posture: a fresh install lets
    the first person sign up and own it, exactly as before. Off is the hosted
    service: an account exists only once an operator creates it or invites the
    address, so strangers cannot sign themselves up for something they have not
    arranged to pay for. Read per request so flipping the env var needs no
    redeploy of code, only a restart.
    """
    return (os.getenv("OPEN_REGISTRATION", "true").strip().lower() != "false")


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _user_payload(user_id: int, email: str, name: str) -> dict:
    return {"id": user_id, "email": email, "name": name}


class RegisterBody(BaseModel):
    email: str
    password: str
    company_name: Optional[str] = None


class LoginBody(BaseModel):
    email: str
    password: str


class ResetRequestBody(BaseModel):
    email: str


class ResetBody(BaseModel):
    token: str
    password: str


@auth_router.get("/registration")
async def registration_status():
    """Whether this instance lets anyone sign up, or only invited people.

    Unauthenticated and tenant-free: the public pages read this one boolean to
    decide whether to show a sign-up button, so a visitor to an invite-only
    instance is never handed a form that will only refuse them. It reveals
    nothing but the posture the operator already chose with OPEN_REGISTRATION.
    """
    return {"open": _open_registration()}


@auth_router.post("/register", status_code=status.HTTP_201_CREATED)
@limiter.limit(AUTH_RATE_LIMIT)
async def register(
    request: Request,
    body: RegisterBody,
    response: Response,
    store: RepositoryManager = Depends(get_store),
):
    """Create an account, start its organization, and sign it in."""
    email = _normalize_email(body.email)
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    rejection = password_rejection(body.password)
    if rejection:
        raise HTTPException(status_code=400, detail=rejection)

    # Invite-only mode (the hosted service): a stranger with no pending invite is
    # refused before any account or organization is made. An invited colleague
    # still gets through, because the invite is their arrangement to be here.
    # Self-hosted installs leave OPEN_REGISTRATION on and never reach this.
    if not _open_registration() and not await store.workspace_repo.has_pending_invite(email):
        raise HTTPException(
            status_code=403,
            detail="Registration is by invitation only. Contact your administrator.",
        )

    # Registration is the one endpoint that reveals an email is taken, because a
    # person must know their sign-up did not create an account. Login and reset
    # below never reveal it.
    if await store.user_repo.get_user_id_from_email(email):
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists. Sign in instead.",
        )

    name = email.split("@")[0] or email
    user_id = await store.user_repo.add_user(email, name)
    if not user_id:
        # add_user is idempotent under a race; a falsy result after the check
        # above means a genuine failure.
        raise HTTPException(status_code=500, detail="Could not create the account.")

    await store.auth_repo.set_password_hash(user_id, hash_password(body.password))

    # Same as the old signup: accept any invite waiting for this address, and
    # start the organization this person owns.
    joined = await store.workspace_repo.accept_pending_invites_for_email(user_id, email)
    if joined:
        await _record_joins(store, joined, user_id, email)
    await _start_organization(store, user_id, email, body.company_name)

    await _open_session(store, response, user_id)
    logger.info("Registered and signed in user %s", user_id)
    return _user_payload(user_id, email, name)


@auth_router.post("/login")
@limiter.limit(AUTH_RATE_LIMIT)
async def login(
    request: Request,
    body: LoginBody,
    response: Response,
    store: RepositoryManager = Depends(get_store),
):
    """Verify a password and start a session."""
    email = _normalize_email(body.email)
    account = await store.auth_repo.get_auth_by_email(email)

    # One answer for every failure: unknown email, wrong password, and an
    # account with no password set all land here identically. The dummy verify
    # on the unknown-email path keeps the timing from telling them apart.
    stored = account["password_hash"] if account else _DUMMY_HASH
    ok, new_hash = verify_password(body.password, stored)
    if not account or not ok:
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")

    if new_hash:
        await store.auth_repo.set_password_hash(account["id"], new_hash)

    # The password was right, so telling this person their account is paused
    # leaks nothing to a stranger (a stranger never gets here). Refusing at the
    # door is kinder than handing them a session that is then refused on every
    # request. Same check the per-request path makes.
    if not await store.auth_repo.has_active_organization(account["id"]):
        raise HTTPException(
            status_code=403,
            detail="This account is paused. Contact support to restore access.",
        )

    await _open_session(store, response, account["id"])
    logger.info("Signed in user %s", account["id"])
    return _user_payload(account["id"], account["email"], account["username"])


@auth_router.get("/me")
async def me(user_data: Dict = Depends(authenticate_user)):
    """The signed-in user, or 401. The frontend calls this on load to learn
    whether anyone is signed in; authenticate_user does the cookie work."""
    info = user_data["user_info"]
    return _user_payload(user_data["user_id"], info.get("email"), info.get("name"))


@auth_router.post("/logout")
async def logout(request: Request, response: Response, store: RepositoryManager = Depends(get_store)):
    """End this session and clear the cookie. Safe to call when not signed in."""
    raw = request.cookies.get(sessions_mod.COOKIE_NAME)
    if raw:
        await store.auth_repo.revoke_session(sessions_mod.hash_token(raw))
    sessions_mod.clear_session_cookie(response)
    return {"ok": True}


@auth_router.post("/password/reset-request")
@limiter.limit(AUTH_RATE_LIMIT)
async def reset_request(
    request: Request,
    body: ResetRequestBody,
    store: RepositoryManager = Depends(get_store),
):
    """Start a password reset. Always answers the same way.

    Whether the email exists, and whether mail is even configured, the response
    is identical, so this cannot be used to discover who has an account.
    """
    email = _normalize_email(body.email)
    user_id = await store.user_repo.get_user_id_from_email(email)
    if user_id:
        raw = secrets.token_urlsafe(32)
        await store.auth_repo.create_reset_token(
            user_id, sessions_mod.hash_token(raw), PASSWORD_RESET_TTL
        )
        try:
            email_service.send_password_reset(email, raw)
        except email_service.EmailNotConfigured:
            # No mail server: nothing to send, and the response must not reveal
            # that. An operator without SMTP resets a password out of band.
            logger.info("Reset requested for %s but SMTP is not configured", user_id)
        except Exception:
            logger.exception("Failed to send reset email")

    return {
        "message": "If an account exists for that email, a reset link has been sent."
    }


@auth_router.post("/password/reset")
@limiter.limit(AUTH_RATE_LIMIT)
async def reset(request: Request, body: ResetBody, store: RepositoryManager = Depends(get_store)):
    """Set a new password with a one-time token, and end every existing session."""
    rejection = password_rejection(body.password)
    if rejection:
        raise HTTPException(status_code=400, detail=rejection)

    user_id = await store.auth_repo.consume_reset_token(
        sessions_mod.hash_token(body.token)
    )
    if not user_id:
        raise HTTPException(
            status_code=400, detail="This reset link is invalid or has expired."
        )

    await store.auth_repo.set_password_hash(user_id, hash_password(body.password))
    # A reset is also the fix for a stolen session: drop every one, so a thief is
    # logged out the moment the real owner resets.
    await store.auth_repo.revoke_all_sessions(user_id)
    logger.info("Password reset for user %s; all sessions revoked", user_id)
    return {"message": "Your password has been reset. Sign in with your new password."}


async def _open_session(store: RepositoryManager, response: Response, user_id: int) -> None:
    """Mint a session, store its hash, and set the cookie."""
    raw, token_hash = sessions_mod.new_session_token()
    await store.auth_repo.create_session(user_id, token_hash, sessions_mod.SESSION_TTL)
    sessions_mod.set_session_cookie(response, raw)
