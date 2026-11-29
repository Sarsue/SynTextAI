"""Automated hosted onboarding, with only the Stripe boundary mocked.

Stripe itself is replaced (no network, no keys), but everything on our side runs
for real against the test database: provisioning creates the account and org,
the webhook flips the access switch, and the set-password token works through the
existing reset route. So these tests cover the logic that actually matters and
leave only Stripe's own correctness to Stripe.

Billing is off unless configured, so each test that needs it monkeypatches
billing.enabled to True and replaces the three Stripe-touching functions.
"""
import uuid

import httpx
import pytest
import pytest_asyncio

from api.core import billing


@pytest_asyncio.fixture(loop_scope="session")
async def client(store):
    from api.app import app
    from api.core.auth import get_store
    from api.core.rate_limit import limiter

    app.state.store = store
    app.dependency_overrides[get_store] = lambda: store
    was_enabled = limiter.enabled
    limiter.enabled = False

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http

    app.dependency_overrides.clear()
    limiter.enabled = was_enabled


def _email() -> str:
    return f"buyer-{uuid.uuid4().hex[:10]}@test.invalid"


def _turn_billing_on(monkeypatch):
    monkeypatch.setattr(billing, "enabled", lambda: True)


def _paid_session(email: str, customer: str, subscription: str) -> dict:
    return {
        "payment_status": "paid",
        "customer_details": {"email": email},
        "customer": customer,
        "subscription": subscription,
    }


async def test_config_reports_whether_billing_is_on(client, monkeypatch):
    # Force both states rather than trusting the ambient env, which may carry a
    # STRIPE_SECRET on a dev box.
    monkeypatch.setattr(billing, "enabled", lambda: False)
    off = await client.get("/api/v1/billing/config")
    assert off.status_code == 200 and off.json()["enabled"] is False

    _turn_billing_on(monkeypatch)
    on = await client.get("/api/v1/billing/config")
    assert on.status_code == 200 and on.json()["enabled"] is True


async def test_routes_are_404_when_billing_is_off(client, monkeypatch):
    monkeypatch.setattr(billing, "enabled", lambda: False)
    assert (await client.post("/api/v1/billing/checkout", json={})).status_code == 404
    assert (await client.get("/api/v1/billing/provision?session_id=x")).status_code == 404
    assert (await client.post("/api/v1/billing/webhook", content=b"{}")).status_code == 404


async def test_checkout_returns_the_stripe_url(client, monkeypatch):
    _turn_billing_on(monkeypatch)
    monkeypatch.setattr(billing, "create_checkout_session", lambda customer_email=None: "https://stripe.test/c/123")
    r = await client.post("/api/v1/billing/checkout", json={})
    assert r.status_code == 200
    assert r.json()["url"] == "https://stripe.test/c/123"


async def test_provision_creates_an_active_account_and_a_working_token(client, store, monkeypatch):
    email = _email()
    _turn_billing_on(monkeypatch)
    monkeypatch.setattr(
        billing, "retrieve_checkout_session",
        lambda sid: _paid_session(email, "cus_1", "sub_1"),
    )

    r = await client.get("/api/v1/billing/provision?session_id=cs_test")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["email"] == email
    token = body["set_password_token"]
    assert token

    # The account and org exist, are active, and carry the Stripe linkage.
    user_id = await store.user_repo.get_user_id_from_email(email)
    assert user_id
    org_id = await store.org_repo.get_org_id_by_stripe_customer("cus_1")
    assert org_id

    # The token actually sets a password through the existing reset route, and
    # the new account can then sign in.
    setpw = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": token, "password": "a-good-long-password"},
    )
    assert setpw.status_code == 200, setpw.text
    signin = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "a-good-long-password"},
    )
    assert signin.status_code == 200, signin.text


async def test_provision_is_idempotent(client, store, monkeypatch):
    email = _email()
    _turn_billing_on(monkeypatch)
    monkeypatch.setattr(
        billing, "retrieve_checkout_session",
        lambda sid: _paid_session(email, "cus_idem", "sub_idem"),
    )
    r1 = await client.get("/api/v1/billing/provision?session_id=a")
    r2 = await client.get("/api/v1/billing/provision?session_id=a")
    assert r1.status_code == 200 and r2.status_code == 200
    # One account, one org, no duplicates.
    user_id = await store.user_repo.get_user_id_from_email(email)
    owned = [m for m in await store.org_repo.get_memberships(user_id) if m["role"] == "owner"]
    assert len(owned) == 1


async def test_unpaid_checkout_is_refused(client, monkeypatch):
    _turn_billing_on(monkeypatch)
    monkeypatch.setattr(
        billing, "retrieve_checkout_session",
        lambda sid: {"payment_status": "unpaid", "customer_details": {"email": _email()}},
    )
    r = await client.get("/api/v1/billing/provision?session_id=cs_unpaid")
    assert r.status_code == 402


async def _provision(client, store, monkeypatch, email, customer):
    _turn_billing_on(monkeypatch)
    monkeypatch.setattr(
        billing, "retrieve_checkout_session",
        lambda sid: _paid_session(email, customer, "sub_x"),
    )
    r = await client.get("/api/v1/billing/provision?session_id=s")
    assert r.status_code == 200
    return await store.org_repo.get_org_id_by_stripe_customer(customer)


async def test_webhook_suspends_on_subscription_deleted(client, store, monkeypatch):
    email = _email()
    org_id = await _provision(client, store, monkeypatch, email, "cus_del")

    event = {"type": "customer.subscription.deleted", "data": {"object": {"customer": "cus_del"}}}
    monkeypatch.setattr(billing, "verify_webhook", lambda payload, sig: event)
    r = await client.post("/api/v1/billing/webhook", content=b"{}", headers={"Stripe-Signature": "t"})
    assert r.status_code == 200

    rows = {o["organization_id"]: o for o in await store.org_repo.list_organizations()}
    assert rows[org_id]["status"] == "suspended"


async def test_webhook_resumes_on_subscription_active(client, store, monkeypatch):
    email = _email()
    org_id = await _provision(client, store, monkeypatch, email, "cus_res")
    await store.org_repo.set_status(org_id, "suspended")

    event = {
        "type": "customer.subscription.updated",
        "data": {"object": {"customer": "cus_res", "status": "active"}},
    }
    monkeypatch.setattr(billing, "verify_webhook", lambda payload, sig: event)
    r = await client.post("/api/v1/billing/webhook", content=b"{}", headers={"Stripe-Signature": "t"})
    assert r.status_code == 200

    rows = {o["organization_id"]: o for o in await store.org_repo.list_organizations()}
    assert rows[org_id]["status"] == "active"


async def test_webhook_rejects_a_bad_signature(client, monkeypatch):
    _turn_billing_on(monkeypatch)
    monkeypatch.setattr(billing, "verify_webhook", lambda payload, sig: None)
    r = await client.post("/api/v1/billing/webhook", content=b"{}", headers={"Stripe-Signature": "bad"})
    assert r.status_code == 400
