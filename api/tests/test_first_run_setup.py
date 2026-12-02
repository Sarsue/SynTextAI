"""First start and invite-only accounts.

A self-hosted install is one company. These pin the rules that make it so:

  - On first start, OWNER_EMAIL, OWNER_PASSWORD and COMPANY_NAME from .env
    become the owner account and the company, exactly once. There is no setup
    page and nothing for a stranger to race.
  - Missing or invalid values create nothing, so the install stays "not set up"
    and the sign-in page says what to add.
  - Before the owner exists, registration refuses: there is no company to join.
  - After that, nobody creates an account without an invite, and nobody who
    registers gets a company of their own.
"""
import uuid

import httpx
import pytest_asyncio
from sqlalchemy import update

from api.models.orm_models import InstanceSettings
from api.routes.auth import create_owner_from_env

GOOD_PASSWORD = "correct-horse-battery"


def _email() -> str:
    return f"setup-{uuid.uuid4().hex[:10]}@test.invalid"


@pytest_asyncio.fixture(loop_scope="session")
async def auth_client(store):
    from api.app import app
    from api.core.auth import get_store
    from api.core.rate_limit import limiter

    app.state.store = store
    app.dependency_overrides[get_store] = lambda: store
    was_enabled = limiter.enabled
    limiter.enabled = False
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
    app.dependency_overrides.clear()
    limiter.enabled = was_enabled


async def _set_install(store, completed, home):
    async with store.org_repo.get_async_session() as session:
        await session.execute(
            update(InstanceSettings)
            .where(InstanceSettings.id == 1)
            .values(setup_completed_at=completed, home_organization_id=home)
        )
        await session.commit()


@pytest_asyncio.fixture(loop_scope="session")
async def fresh_install(store):
    """Make the shared test database look like a brand-new install, then put it
    back exactly as it was, and remove whatever setup created."""
    await store.org_repo.get_instance_settings()  # make sure the row exists
    async with store.org_repo.get_async_session() as session:
        row = await session.get(InstanceSettings, 1)
        saved = (row.setup_completed_at, row.home_organization_id)
    await _set_install(store, None, None)
    created = []
    yield created
    await _set_install(store, *saved)
    for email in created:
        uid = await store.user_repo.get_user_id_from_email(email)
        if uid:
            for m in await store.org_repo.get_memberships(uid):
                if m["role"] == "owner":
                    await store.org_repo.delete_organization(m["organization_id"])
            await store.user_repo.delete_user_account(uid)


async def test_first_start_creates_the_owner_from_env_once(auth_client, store, fresh_install):
    assert (await auth_client.get("/api/v1/auth/registration")).json() == {"needs_setup": True}

    # Nobody can register into a company that does not exist yet.
    early = await auth_client.post(
        "/api/v1/auth/register", json={"email": _email(), "password": GOOD_PASSWORD}
    )
    assert early.status_code == 409, early.text

    owner = _email()
    fresh_install.append(owner)
    assert await create_owner_from_env(store, owner, GOOD_PASSWORD, "Acme Law") == "created"

    # They own the company, it is the install's home, and setup is done.
    uid = await store.user_repo.get_user_id_from_email(owner)
    memberships = await store.org_repo.get_memberships(uid)
    assert [(m["role"], m["name"]) for m in memberships] == [("owner", "Acme Law")]
    settings = await store.org_repo.get_instance_settings()
    assert settings["setup_complete"]
    assert settings["home_organization_id"] == memberships[0]["organization_id"]
    assert (await auth_client.get("/api/v1/auth/registration")).json() == {"needs_setup": False}

    # They sign in with exactly what was in .env, and are told to replace it.
    signed_in = await auth_client.post(
        "/api/v1/auth/login", json={"email": owner, "password": GOOD_PASSWORD}
    )
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["must_change_password"] is True
    assert (await auth_client.get("/api/v1/auth/me")).json()["must_change_password"] is True

    # The server itself refuses everything else until it is replaced, so the
    # starting password cannot read anything even by calling the API directly.
    refused = await auth_client.get("/api/v1/organizations")
    assert refused.status_code == 403, refused.text
    assert "choose your own password" in refused.json()["detail"].lower()

    # Choosing their own clears it, and the .env password stops working: from
    # here the password lives only in the database.
    chosen = "the-owners-own-password"
    changed = await auth_client.post(
        "/api/v1/auth/password/change",
        json={"current_password": GOOD_PASSWORD, "new_password": chosen},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["must_change_password"] is False
    assert (await auth_client.get("/api/v1/auth/me")).json()["must_change_password"] is False
    assert (await auth_client.get("/api/v1/organizations")).status_code == 200
    auth_client.cookies.clear()
    stale = await auth_client.post("/api/v1/auth/login", json={"email": owner, "password": GOOD_PASSWORD})
    assert stale.status_code == 401
    assert (
        await auth_client.post("/api/v1/auth/login", json={"email": owner, "password": chosen})
    ).status_code == 200

    # Every later start ignores .env, even with different values.
    other = _email()
    assert await create_owner_from_env(store, other, GOOD_PASSWORD, "Rival") == "already"
    assert await store.user_repo.get_user_id_from_email(other) is None


async def test_missing_or_invalid_env_creates_nothing(store, fresh_install):
    email = _email()
    assert await create_owner_from_env(store, "", "", "") == "missing"
    assert await create_owner_from_env(store, email, GOOD_PASSWORD, "   ") == "missing"
    assert await create_owner_from_env(store, "not-an-email", GOOD_PASSWORD, "Acme") == "invalid"
    assert await create_owner_from_env(store, email, "short", "Acme") == "invalid"
    assert await store.user_repo.get_user_id_from_email(email) is None
    assert (await store.org_repo.get_instance_settings())["setup_complete"] is False


async def test_an_address_nobody_invited_cannot_register(auth_client, store, invite):
    await invite(_email())  # makes sure the install is set up
    stranger = _email()
    r = await auth_client.post(
        "/api/v1/auth/register", json={"email": stranger, "password": GOOD_PASSWORD}
    )
    assert r.status_code == 403, r.text
    assert "no invitation" in r.json()["detail"].lower()
    # Refused before anything was made.
    assert await store.user_repo.get_user_id_from_email(stranger) is None


def test_only_me_and_change_password_skip_the_password_gate():
    """authenticate_user_pending_password_change lets a caller through while they
    still hold a starting password. Any route that used it by mistake would be
    readable with the password from .env, so it is pinned to the two routes
    that must work before the change."""
    import pathlib
    import re

    routes = pathlib.Path(__file__).resolve().parent.parent / "routes"
    users = []
    for path in routes.glob("*.py"):
        src = path.read_text()
        for m in re.finditer(r"async def (\w+)\((?:[^()]|\([^()]*\))*?Depends\(authenticate_user_pending_password_change\)", src, re.S):
            users.append((path.name, m.group(1)))
    assert sorted(users) == [("auth.py", "change_password"), ("auth.py", "me")]
