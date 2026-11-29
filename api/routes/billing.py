"""Automated onboarding for the hosted service: Stripe pays, the app provisions.

The whole flow, and nothing more:

  POST /api/v1/billing/checkout   Open a Stripe Checkout session, return its URL.
                                  The visitor pays on Stripe's own page.
  GET  /api/v1/billing/provision  The welcome page calls this with the Checkout
                                  session id after payment. It creates the
                                  account (idempotently) and hands back a
                                  one-time token to set a password.
  POST /api/v1/billing/webhook    Stripe's lifecycle events. checkout.completed
                                  provisions as a backup; a subscription going
                                  unpaid or cancelled SUSPENDS the org; coming
                                  back to active RESUMES it.

Every route 404s when billing is off (STRIPE_SECRET unset), so a self-hosted
install exposes none of this. Provisioning points at the organization access
switch (status active/suspended); there is no billing model, no plans, no seats.

These routes are intentionally unauthenticated: a buyer has no account yet, and
Stripe is not a logged-in user. Each one establishes its own trust instead:
checkout creates nothing, provision verifies the session with Stripe and only
mints a password-set token, and the webhook verifies Stripe's signature.
"""
import logging
import secrets
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..core import billing
from ..core import sessions as sessions_mod
from ..core.auth import get_store
from ..core.rate_limit import limiter, AUTH_RATE_LIMIT
from ..repositories.repository_manager import RepositoryManager
from .users import _start_organization

logger = logging.getLogger(__name__)

billing_router = APIRouter(prefix="/api/v1/billing", tags=["billing"])

# A set-password token lives an hour, like a password reset. It is the one thing
# standing between a completed payment and a usable account, so it is short.
SET_PASSWORD_TTL = timedelta(hours=1)


def _require_billing() -> None:
    """Billing off is Not Found, not Forbidden: on a self-hosted install these
    routes do not conceptually exist."""
    if not billing.enabled():
        raise HTTPException(status_code=404, detail="Not found")


@billing_router.get("/config")
async def billing_config():
    """Whether this deployment sells hosted subscriptions. The homepage reads it
    to decide whether to show a Subscribe button (hosted) or the self-host story.
    Public and tenant-free: it reveals only that a Subscribe button exists."""
    return {"enabled": billing.enabled()}


class CheckoutBody(BaseModel):
    email: Optional[str] = None


@billing_router.post("/checkout")
@limiter.limit(AUTH_RATE_LIMIT)
async def start_checkout(request: Request, body: CheckoutBody):
    """Open a Checkout session and return its URL for the browser to go to."""
    _require_billing()
    url = billing.create_checkout_session(customer_email=(body.email or "").strip() or None)
    if not url:
        raise HTTPException(status_code=502, detail="Could not start checkout. Try again.")
    return {"url": url}


async def _provision(
    store: RepositoryManager,
    email: str,
    customer_id: Optional[str],
    subscription_id: Optional[str],
) -> Optional[int]:
    """Create (or return) the owner account and its organization for a paying
    customer, record the Stripe linkage, and make sure it is active.

    Idempotent, because both the welcome page and the webhook call it and Stripe
    retries webhooks: a second call finds the account and org and just refreshes
    the Stripe ids. Returns the user id, or None on failure.
    """
    email = (email or "").strip().lower()
    if not email:
        return None
    user_id = await store.user_repo.get_user_id_from_email(email)
    if not user_id:
        name = email.split("@")[0] or email
        user_id = await store.user_repo.add_user(email, name)
        if not user_id:
            logger.error("Provision could not create an account for %s", email)
            return None
    # Company name is derived from the email here; Checkout does not collect one,
    # and the owner can rename the organization in settings.
    org_id = await _start_organization(store, user_id, email, None)
    if org_id:
        await store.org_repo.set_stripe_ids(org_id, customer_id, subscription_id)
        # A just-paid customer is active. Also covers the case where a prior
        # cancelled org is resubscribing.
        await store.org_repo.set_status(org_id, "active")
    return user_id


@billing_router.get("/provision")
@limiter.limit(AUTH_RATE_LIMIT)
async def provision_from_checkout(
    request: Request,
    session_id: str,
    store: RepositoryManager = Depends(get_store),
):
    """Finish onboarding from the welcome page after a successful checkout.

    The session id comes from Stripe's own success redirect. We verify it with
    Stripe and only proceed if it is paid, so this cannot be driven by a guessed
    id. On success it returns the buyer's email and a one-time token the welcome
    page uses to set the first password (via the existing /auth/password/reset).
    """
    _require_billing()
    session = billing.retrieve_checkout_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Unknown checkout session.")
    if billing.read(session, "payment_status") != "paid":
        raise HTTPException(status_code=402, detail="This checkout is not paid.")

    email = billing.customer_email_of(session)
    if not email:
        raise HTTPException(status_code=422, detail="Checkout had no email.")

    customer_id = billing.read(session, "customer")
    if not isinstance(customer_id, str):
        customer_id = billing.read(customer_id, "id")
    subscription_id = billing.read(session, "subscription")
    if not isinstance(subscription_id, str):
        subscription_id = billing.read(subscription_id, "id")

    user_id = await _provision(store, email, customer_id, subscription_id)
    if not user_id:
        raise HTTPException(status_code=500, detail="Could not set up the account.")

    # A one-time token so the buyer sets their own password. Reuses the password
    # reset machinery: the welcome page posts it to /auth/password/reset.
    raw = secrets.token_urlsafe(32)
    await store.auth_repo.create_reset_token(
        user_id, sessions_mod.hash_token(raw), SET_PASSWORD_TTL
    )
    return {"email": email, "set_password_token": raw}


@billing_router.post("/webhook")
async def webhook(request: Request, store: RepositoryManager = Depends(get_store)):
    """Stripe's lifecycle events. Verified by signature; never 500 on a handled
    event, so Stripe does not retry-storm.

    Access follows the subscription's own status, which Stripe treats as
    authoritative: active or trialing means resume, anything else means suspend.
    """
    _require_billing()
    payload = await request.body()
    signature = request.headers.get("Stripe-Signature", "")
    event = billing.verify_webhook(payload, signature)
    if event is None:
        raise HTTPException(status_code=400, detail="Invalid signature")

    event_type = billing.read(event, "type")
    data_object = billing.read(billing.read(event, "data") or {}, "object") or {}

    try:
        if event_type == "checkout.session.completed":
            email = billing.customer_email_of(data_object)
            customer_id = billing.read(data_object, "customer")
            subscription_id = billing.read(data_object, "subscription")
            if email:
                await _provision(store, email, customer_id, subscription_id)

        elif event_type in ("customer.subscription.updated", "customer.subscription.deleted"):
            customer_id = billing.read(data_object, "customer")
            org_id = await store.org_repo.get_org_id_by_stripe_customer(customer_id)
            if org_id is None:
                logger.info("No org for stripe customer %s; ignoring", customer_id)
                return {"status": "ignored"}
            if event_type == "customer.subscription.deleted":
                active = False
            else:
                active = billing.read(data_object, "status") in billing.ACTIVE_SUBSCRIPTION_STATUSES
            await store.org_repo.set_status(org_id, "active" if active else "suspended")

        else:
            logger.info("Ignoring unhandled Stripe event: %s", event_type)
            return {"status": "ignored"}
    except Exception:
        # A handled event we failed to apply: log it and still 200, because a
        # non-2xx makes Stripe retry the whole event. The next lifecycle event,
        # or a manual admin.py run, reconciles.
        logger.exception("Failed to apply Stripe event %s", event_type)

    return {"status": "ok"}
