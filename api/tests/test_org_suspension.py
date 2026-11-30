"""The access switch, driven end to end against the real routes.

Two things are pinned here, because they are the whole point of the feature:

  - Suspending a customer's organization blocks everyone in it on their next
    request, and resuming it lets them straight back in, with the session never
    re-established. This is how the hosted service revokes a customer who stops
    paying without touching their data.
  - Invite-only registration (OPEN_REGISTRATION=false) refuses a stranger who
    has no invite, so nobody can sign themselves up for a paid instance, while an
    invited colleague still gets through (covered implicitly: the gate only
    fires when there is no pending invite).

Like test_auth_local, these do NOT stub authentication: the cookie flow is the
thing under test.
"""
import uuid

import httpx
import pytest
import pytest_asyncio

from api.core.sessions import COOKIE_NAME


@pytest_asyncio.fixture(loop_scope="session")
async def auth_client(store):
    """Real app, authentication NOT stubbed, rate limiter off for the walk."""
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
    return f"user-{uuid.uuid4().hex[:10]}@test.invalid"


GOOD_PASSWORD = "correct-horse-battery"


async def _owned_org_id(store, email: str) -> int:
    user_id = await store.user_repo.get_user_id_from_email(email)
    assert user_id, "expected the registered account to exist"
    for m in await store.org_repo.get_memberships(user_id):
        if m.get("role") == "owner":
            return m["organization_id"]
    raise AssertionError("expected the registrant to own an organization")


async def test_suspend_blocks_then_resume_restores(auth_client, store):
    email = _email()
    r = await auth_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": GOOD_PASSWORD, "company_name": "Acme"},
    )
    assert r.status_code == 201, r.text

    # Signed in and working off the cookie.
    assert (await auth_client.get("/api/v1/auth/me")).status_code == 200

    org_id = await _owned_org_id(store, email)

    # Suspend the tenant. The session is untouched; access is withheld.
    assert await store.org_repo.set_status(org_id, "suspended")
    blocked = await auth_client.get("/api/v1/auth/me")
    assert blocked.status_code == 403, blocked.text
    assert "paused" in blocked.json().get("detail", "").lower()

    # Resume. Same cookie, straight back in, nothing re-established.
    assert await store.org_repo.set_status(org_id, "active")
    assert (await auth_client.get("/api/v1/auth/me")).status_code == 200


async def test_suspended_is_403_not_401(auth_client, store):
    """A paused account is known-but-refused (403), distinct from signed-out
    (401), so the frontend can tell "paused" from "please sign in"."""
    email = _email()
    await auth_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": GOOD_PASSWORD, "company_name": "Acme"},
    )
    org_id = await _owned_org_id(store, email)
    await store.org_repo.set_status(org_id, "suspended")

    paused = await auth_client.get("/api/v1/auth/me")
    assert paused.status_code == 403

    # And a request with no cookie at all is still 401, not 403.
    from api.app import app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as fresh:
        signed_out = await fresh.get("/api/v1/auth/me")
    assert signed_out.status_code == 401


async def test_login_refuses_a_suspended_account_at_the_door(auth_client, store):
    """A correct password for a suspended account is refused with the paused
    message, not handed a session that then fails on every request."""
    email = _email()
    await auth_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": GOOD_PASSWORD, "company_name": "Acme"},
    )
    await auth_client.post("/api/v1/auth/logout")
    org_id = await _owned_org_id(store, email)
    await store.org_repo.set_status(org_id, "suspended")

    r = await auth_client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": GOOD_PASSWORD},
    )
    assert r.status_code == 403, r.text
    assert "paused" in r.json().get("detail", "").lower()


async def test_invite_only_blocks_a_stranger(auth_client, monkeypatch):
    """With OPEN_REGISTRATION=false, a brand-new address with no invite is
    refused before any account is made."""
    monkeypatch.setenv("OPEN_REGISTRATION", "false")
    r = await auth_client.post(
        "/api/v1/auth/register",
        json={"email": _email(), "password": GOOD_PASSWORD, "company_name": "Acme"},
    )
    assert r.status_code == 403, r.text
    assert "invitation" in r.json().get("detail", "").lower()


async def test_open_registration_is_the_default(auth_client, monkeypatch):
    """Unset (or anything but "false"), registration is open: the self-hosted
    posture, unchanged."""
    monkeypatch.delenv("OPEN_REGISTRATION", raising=False)
    r = await auth_client.post(
        "/api/v1/auth/register",
        json={"email": _email(), "password": GOOD_PASSWORD, "company_name": "Acme"},
    )
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_registration_status_reflects_the_env(auth_client, monkeypatch):
    """The public flag the homepage reads matches OPEN_REGISTRATION, so the
    sign-up button can hide itself on an invite-only instance."""
    monkeypatch.delenv("OPEN_REGISTRATION", raising=False)
    r = await auth_client.get("/api/v1/auth/registration")
    assert r.status_code == 200
    assert r.json()["open"] is True  # default is open: the self-hosted posture

    monkeypatch.setenv("OPEN_REGISTRATION", "false")
    r = await auth_client.get("/api/v1/auth/registration")
    assert r.status_code == 200
    assert r.json()["open"] is False
