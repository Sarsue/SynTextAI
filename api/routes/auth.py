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
import re
import secrets
from datetime import timedelta
from typing import Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..core.auth import (
    authenticate_user,
    authenticate_user_pending_password_change,
    get_store,
)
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


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _user_payload(user_id: int, email: str, name: str, must_change_password: bool = False) -> dict:
    # must_change_password tells the app to send this person to choose their own
    # password before anything else (the owner created from .env).
    return {
        "id": user_id,
        "email": email,
        "name": name,
        "must_change_password": bool(must_change_password),
    }


class RegisterBody(BaseModel):
    email: str
    password: str


class LoginBody(BaseModel):
    email: str
    password: str


class ResetRequestBody(BaseModel):
    email: str


class ChangePasswordBody(BaseModel):
    current_password: str
    new_password: str


class ResetBody(BaseModel):
    token: str
    password: str


@auth_router.get("/registration")
async def registration_status(store: RepositoryManager = Depends(get_store)):
    """Whether this install has been set up yet.

    Unauthenticated and tenant-free: the sign-in page reads it so a fresh install
    whose .env has no owner yet explains what to add, instead of showing a
    sign-in form nobody can use. can_email is for "Forgot password?", which says who
    to ask when this install sends no mail. Reveals nothing else.
    """
    settings = await store.org_repo.get_instance_settings()
    return {"needs_setup": not settings["setup_complete"], "can_email": email_service.can_send()}


def _validate_credentials(email: str, password: str) -> None:
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    rejection = password_rejection(password)
    if rejection:
        raise HTTPException(status_code=400, detail=rejection)


async def _create_account(store: RepositoryManager, email: str, password: str):
    """Make the user row and set its password. Returns (user_id, name)."""
    # Reached only by somebody holding an invite, so saying the email is taken
    # tells a stranger nothing.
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
    await store.auth_repo.set_password_hash(user_id, hash_password(password))
    return user_id, name


async def create_owner_from_env(store: RepositoryManager, email: str, password: str, company: str) -> str:
    """First start of a fresh install: create the company and its owner from .env.

    The person installing Syntext already edits .env, so OWNER_EMAIL,
    OWNER_PASSWORD and COMPANY_NAME go there too, and the first start turns them
    into the owner account and the company. There is no setup page and nothing
    for a stranger to race: the values are only readable on the server.

    OWNER_PASSWORD is only a starting password. It is hashed into the database
    like any other, and the account is flagged must_change_password, so the
    owner's first sign-in makes them choose their own before anything else.
    After the first start .env is never read again: passwords live in the
    database and change only in the app.

    Returns what happened, for the startup log: "already", "missing",
    "invalid", "created" or "failed". Never raises: a bad .env must not stop the
    app from starting; the sign-in page then says the install is not set up.
    """
    settings = await store.org_repo.get_instance_settings()
    if settings["setup_complete"]:
        return "already"
    email = _normalize_email(email)
    company = (company or "").strip()
    if not (email and password and company):
        return "missing"
    if not _EMAIL_RE.match(email) or password_rejection(password):
        logger.error(
            "Not set up: OWNER_EMAIL must be an email address and OWNER_PASSWORD at "
            "least 10 characters. %s",
            password_rejection(password) or "",
        )
        return "invalid"
    if await store.user_repo.get_user_id_from_email(email):
        logger.error("Not set up: an account for OWNER_EMAIL already exists in this database.")
        return "invalid"

    # Conditional claim, so several worker processes starting together create
    # the owner exactly once.
    if not await store.org_repo.claim_setup():
        return "already"
    try:
        name = email.split("@")[0] or email
        user_id = await store.user_repo.add_user(email, name)
        if not user_id:
            raise RuntimeError("could not create the owner account")
        await store.auth_repo.set_password_hash(user_id, hash_password(password))
        # A starting password from a file, not one the owner chose: their first
        # sign-in makes them replace it.
        await store.auth_repo.require_password_change(user_id)
        organization_id = await _start_organization(store, user_id, email, company)
        if not organization_id:
            raise RuntimeError("could not create the company")
        await store.org_repo.set_home_organization(organization_id)
    except Exception:
        logger.exception("Not set up: creating the owner from .env failed")
        await store.org_repo.release_setup()
        return "failed"
    logger.info("Set up %s with owner %s", company, email)
    return "created"


@auth_router.post("/register", status_code=status.HTTP_201_CREATED)
@limiter.limit(AUTH_RATE_LIMIT)
async def register(
    request: Request,
    body: RegisterBody,
    response: Response,
    store: RepositoryManager = Depends(get_store),
):
    """Create the account for somebody who was invited, and sign it in.

    A self-hosted install is one company and people join it by invitation only,
    so this never creates a company. It accepts the invites waiting for this
    address, which puts the person in with the role and access the inviter chose.
    An address nobody invited is refused before any account is made.
    """
    email = _normalize_email(body.email)
    _validate_credentials(email, body.password)

    settings = await store.org_repo.get_instance_settings()
    if not settings["setup_complete"]:
        raise HTTPException(
            status_code=409,
            detail="This install has not been set up yet. Open it to set it up.",
        )

    # Checked before whether the email is taken, and worded for both cases, so
    # this form cannot be used to learn who has an account: someone who already
    # signed up and a stranger nobody invited get the same answer.
    if not await store.workspace_repo.has_pending_invite(email):
        raise HTTPException(
            status_code=403,
            detail=(
                "No invitation is waiting for this email. If you already have an "
                "account, sign in. Otherwise, ask your administrator to invite you."
            ),
        )

    user_id, name = await _create_account(store, email, body.password)
    joined = await store.workspace_repo.accept_pending_invites_for_email(user_id, email)
    if joined:
        await _record_joins(store, joined, user_id, email)

    await _open_session(store, response, user_id)
    logger.info("Registered invited user %s", user_id)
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

    # The password was right, so telling this person they no longer have access
    # (they were removed in Team) leaks nothing to a stranger, who never gets here. Refusing at the
    # door is kinder than handing them a session that is then refused on every
    # request. Same check the per-request path makes.
    if not await store.auth_repo.belongs_to_a_company(account["id"]):
        raise HTTPException(
            status_code=403,
            detail="You do not have access to Syntext right now. Ask your administrator.",
        )

    await _open_session(store, response, account["id"])
    logger.info("Signed in user %s", account["id"])
    return _user_payload(
        account["id"], account["email"], account["username"], account["must_change_password"]
    )


@auth_router.get("/me")
async def me(user_data: Dict = Depends(authenticate_user_pending_password_change)):
    """The signed-in user, or 401. The frontend calls this on load to learn
    whether anyone is signed in; authenticate_user does the cookie work."""
    info = user_data["user_info"]
    return _user_payload(
        user_data["user_id"], info.get("email"), info.get("name"), info.get("must_change_password")
    )


@auth_router.post("/logout")
async def logout(request: Request, response: Response, store: RepositoryManager = Depends(get_store)):
    """End this session and clear the cookie. Safe to call when not signed in."""
    raw = request.cookies.get(sessions_mod.COOKIE_NAME)
    if raw:
        await store.auth_repo.revoke_session(sessions_mod.hash_token(raw))
    sessions_mod.clear_session_cookie(response)
    return {"ok": True}


@auth_router.post("/password/change")
@limiter.limit(AUTH_RATE_LIMIT)
async def change_password(
    request: Request,
    body: ChangePasswordBody,
    response: Response,
    user_data: Dict = Depends(authenticate_user_pending_password_change),
    store: RepositoryManager = Depends(get_store),
):
    """Change your own password, from the app. Needs the current one.

    This is the only way a password changes once set (besides a reset link by
    email): passwords live in the database, never in .env. It is also how the
    owner replaces the starting password from .env on their first sign-in.
    Every other session ends, and this browser gets a fresh one, so a stolen
    session dies with the old password.
    """
    user_id = user_data["user_id"]
    account = await store.auth_repo.get_auth_by_email(user_data["user_info"].get("email") or "")
    ok, _ = verify_password(body.current_password, account["password_hash"] if account else None)
    if not account or account["id"] != user_id or not ok:
        raise HTTPException(status_code=400, detail="Your current password is not right.")
    rejection = password_rejection(body.new_password)
    if rejection:
        raise HTTPException(status_code=400, detail=rejection)
    if body.new_password == body.current_password:
        raise HTTPException(status_code=400, detail="Choose a password different from your current one.")

    await store.auth_repo.set_chosen_password(user_id, hash_password(body.new_password))
    await store.auth_repo.revoke_all_sessions(user_id)
    await _open_session(store, response, user_id)
    logger.info("User %s changed their password", user_id)
    return _user_payload(user_id, account["email"], account["username"], False)


def _mail_reset(user_id: int, email: str, raw: str) -> None:
    try:
        email_service.send_password_reset(email, raw)
    except email_service.EmailNotConfigured:
        # Nothing to send with. An admin makes a link by hand (organizations.py).
        logger.info("Reset requested for %s but SMTP is not configured", user_id)
    except Exception:
        logger.exception("Failed to send reset email")


@auth_router.post("/password/reset-request")
@limiter.limit(AUTH_RATE_LIMIT)
async def reset_request(
    request: Request,
    body: ResetRequestBody,
    after: BackgroundTasks,
    store: RepositoryManager = Depends(get_store),
):
    """Start a password reset. Always answers the same way.

    Whether the email exists, and whether mail is even configured, the response
    is identical, so this cannot be used to discover who has an account. The mail
    goes after the answer: a mail server takes a second or more, and only a real
    account's request would have waited for it.
    """
    email = _normalize_email(body.email)
    user_id = await store.user_repo.get_user_id_from_email(email)
    if user_id:
        raw = secrets.token_urlsafe(32)
        await store.auth_repo.create_reset_token(
            user_id, sessions_mod.hash_token(raw), PASSWORD_RESET_TTL
        )
        after.add_task(_mail_reset, user_id, email, raw)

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

    await store.auth_repo.set_chosen_password(user_id, hash_password(body.password))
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
