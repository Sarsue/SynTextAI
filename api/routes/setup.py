"""First-run setup: the page a fresh install opens to.

Replaces OWNER_EMAIL, OWNER_PASSWORD and COMPANY_NAME in .env as the normal
way to start (those still work, and production uses them). The person who ran
the server gets a link with a setup code (start.sh prints it; so does the
app's log). The page creates the company and the owner, takes the model key,
and signs the owner in. Once setup is done every route here refuses.

The code is what stops a stranger who reaches a fresh server first from
claiming it: the previous design avoided a setup page for exactly that reason.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from ..core import install
from ..core.auth import get_store
from ..core.rate_limit import AUTH_RATE_LIMIT, limiter
from ..repositories.repository_manager import RepositoryManager
from ..services import llm_service
from .auth import _EMAIL_RE, _normalize_email, _open_session, _user_payload
from .users import _start_organization
from ..core.passwords import hash_password, password_rejection

logger = logging.getLogger(__name__)

setup_router = APIRouter(prefix="/api/v1/setup", tags=["setup"])

GONE = "This install is already set up. Sign in instead."
BAD_CODE = "This setup link is not valid. Use the link the start command printed."


class SetupBody(BaseModel):
    code: str
    company: str
    email: str
    password: str
    model_key: Optional[str] = None


def _key_needed() -> bool:
    return not os.getenv("MODEL_ACCESS_KEY") and not llm_service.MODEL_ACCESS_KEY


@setup_router.get("/status")
async def setup_status(code: Optional[str] = None, store: RepositoryManager = Depends(get_store)):
    """Whether setup is still open, whether this code opens it, and whether the
    page must ask for a model key. Says nothing else to a visitor."""
    config = await install.apply(store)
    open_ = bool(config.get("setup_code"))
    return {
        "needs_setup": open_,
        "code_ok": open_ and install.code_matches(config.get("setup_code"), code),
        "model_key_needed": _key_needed(),
        "provider": llm_service.INFERENCE_BASE_URL,
    }


async def _key_works(key: str) -> bool:
    """One small embedding with this key: the same call every upload makes."""
    url, headers, data = llm_service._embedding_request("Syntext setup check")
    headers = {**headers, "Authorization": f"Bearer {key}"}
    return bool(await llm_service._post_json(url, headers, data, attempts=1))


@setup_router.post("")
@limiter.limit(AUTH_RATE_LIMIT)
async def finish_setup(
    request: Request,
    body: SetupBody,
    response: Response,
    store: RepositoryManager = Depends(get_store),
):
    config = await install.apply(store)
    if not config.get("setup_code"):
        raise HTTPException(status_code=409, detail=GONE)
    if not install.code_matches(config["setup_code"], body.code):
        raise HTTPException(status_code=403, detail=BAD_CODE)

    company = (body.company or "").strip()
    email = _normalize_email(body.email)
    if not company:
        raise HTTPException(status_code=400, detail="Enter your company name.")
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    rejection = password_rejection(body.password)
    if rejection:
        raise HTTPException(status_code=400, detail=rejection)

    key = (body.model_key or "").strip()
    if _key_needed():
        if not key:
            raise HTTPException(status_code=400, detail="Paste your model API key.")
        if not await _key_works(key):
            raise HTTPException(
                status_code=400,
                detail="That key did not work with the model provider. Check it and try again.",
            )

    if not await store.org_repo.claim_setup():
        raise HTTPException(status_code=409, detail=GONE)
    try:
        if await store.user_repo.get_user_id_from_email(email):
            raise RuntimeError("an account with this email already exists")
        user_id = await store.user_repo.add_user(email, email.split("@")[0] or email)
        if not user_id:
            raise RuntimeError("could not create the owner account")
        # Chosen on this page, so no forced change at first sign-in.
        await store.auth_repo.set_password_hash(user_id, hash_password(body.password))
        organization_id = await _start_organization(store, user_id, email, company)
        if not organization_id:
            raise RuntimeError("could not create the company")
        await store.org_repo.set_home_organization(organization_id)
        if key and _key_needed():
            await store.org_repo.set_model_access_key(key)
            llm_service.use_model_access_key(key)
    except Exception:
        logger.exception("First-run setup failed")
        await store.org_repo.release_setup()
        raise HTTPException(status_code=500, detail="Setup did not finish. Try again.")

    await _open_session(store, response, user_id)
    logger.info("Set up %s from the setup page", company)
    return _user_payload(user_id, email, email.split("@")[0] or email, False)
