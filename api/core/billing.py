"""Stripe, wrapped thin, for the hosted service's automated onboarding.

This is the ONLY place the app talks to Stripe, and it does nothing unless
STRIPE_SECRET is set. A self-hosted install never sets it, so billing is simply
off: the routes in routes/billing.py return 404 and nothing here runs. No card
data ever touches the app; the customer enters it on Stripe's own Checkout page.

What stays here is deliberately mechanical: configure the client, open a Checkout
session, verify a webhook signature, and read fields off Stripe objects safely.
The decisions about accounts and access live in routes/billing.py, pointed at the
organization access switch, not at a billing model. The heavy old billing tables
(subscriptions, card_details, per-seat plans) are gone and are not coming back.
"""
import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)


def enabled() -> bool:
    """Whether billing is configured. False on every self-hosted install."""
    return bool(_secret())


def _secret() -> str:
    return (os.getenv("STRIPE_SECRET") or "").strip()


def _webhook_secret() -> str:
    # STRIPE_ENDPOINT_SECRET is the name the old billing code used; accepted as a
    # fallback so an existing deployment's webhook secret keeps working.
    return (
        os.getenv("STRIPE_WEBHOOK_SECRET")
        or os.getenv("STRIPE_ENDPOINT_SECRET")
        or ""
    ).strip()


def _price_id() -> str:
    # One hosted price now. STRIPE_PRICE_ID_STARTER is the old per-plan name,
    # accepted as a fallback so an existing Stripe price can be reused as-is.
    return (
        os.getenv("STRIPE_PRICE_ID")
        or os.getenv("STRIPE_PRICE_ID_STARTER")
        or ""
    ).strip()


def _app_url() -> str:
    return (os.getenv("APP_URL") or "http://localhost:3000").rstrip("/")


def _client():
    """The configured stripe module, or None when billing is off.

    Imported lazily so the package is only needed where billing is actually
    used; a self-hosted install that never sets STRIPE_SECRET need not even have
    it installed.
    """
    if not enabled():
        return None
    import stripe  # local import: see docstring

    stripe.api_key = _secret()
    return stripe


def read(obj: Any, key: str, default: Any = None) -> Any:
    """Read a field off a Stripe object or a plain dict.

    Stripe's objects are not plain dicts and ``.get`` on them has bitten this
    codebase before (every subscription webhook 500'd and Stripe retried
    forever). Subscript access with a fallback works on both shapes.
    """
    try:
        return obj[key]
    except (KeyError, TypeError, AttributeError):
        return default


def create_checkout_session(customer_email: Optional[str] = None) -> Optional[str]:
    """Open a Stripe Checkout session for the one subscription price and return
    its URL, or None if billing is off or misconfigured.

    Subscription mode, so Stripe sets up the recurring charge and sends the
    lifecycle webhooks we act on. Stripe creates and owns the customer and
    collects the card on its own page. The success URL carries the session id so
    the welcome page can finish provisioning without waiting on the webhook.
    """
    stripe = _client()
    if stripe is None:
        return None
    price = _price_id()
    if not price:
        logger.error("STRIPE_PRICE_ID is not set; cannot open a checkout session")
        return None
    app_url = _app_url()
    try:
        session = stripe.checkout.Session.create(
            mode="subscription",
            line_items=[{"price": price, "quantity": 1}],
            customer_email=customer_email or None,
            success_url=f"{app_url}/activate?session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{app_url}/?checkout=cancelled",
            allow_promotion_codes=True,
        )
        return read(session, "url")
    except Exception:
        logger.exception("Failed to create a Stripe checkout session")
        return None


def retrieve_checkout_session(session_id: str) -> Optional[Any]:
    """Fetch a completed Checkout session, expanded enough to read the customer
    email and the subscription id, or None."""
    stripe = _client()
    if stripe is None or not session_id:
        return None
    try:
        return stripe.checkout.Session.retrieve(
            session_id, expand=["customer", "subscription"]
        )
    except Exception:
        logger.exception("Failed to retrieve checkout session %s", session_id)
        return None


def verify_webhook(payload: bytes, signature: str) -> Optional[Any]:
    """Verify a webhook's signature and return the event, or None if it does not
    verify. The secret is the endpoint's signing secret, not the API key."""
    stripe = _client()
    if stripe is None:
        return None
    secret = _webhook_secret()
    if not secret:
        logger.error("STRIPE_WEBHOOK_SECRET is not set; refusing unverifiable webhook")
        return None
    try:
        return stripe.Webhook.construct_event(payload, signature, secret)
    except Exception:
        # Bad signature or payload. The caller answers 400; it never provisions
        # or mutates access on an event it could not verify.
        logger.warning("Stripe webhook failed signature verification")
        return None


def customer_email_of(session_obj: Any) -> Optional[str]:
    """The buyer's email from a Checkout session, however Stripe placed it."""
    details = read(session_obj, "customer_details") or {}
    return (
        read(details, "email")
        or read(session_obj, "customer_email")
        or None
    )


# Subscription statuses Stripe reports that mean "this customer may use the
# product". Everything else (past_due, unpaid, canceled, incomplete_expired,
# paused) means withhold access. Kept as data so the rule is read in one place.
ACTIVE_SUBSCRIPTION_STATUSES = frozenset({"active", "trialing"})
