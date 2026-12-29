"""Local sign-in, driven end to end against the real routes.

Unlike the rest of the suite, these tests do NOT stub authentication: the whole
point is the cookie flow, so they hit /api/v1/auth/* with a real cookie jar and
let the session cookie do its job. The two things that matter most for safety
are pinned here: a failed login looks the same whoever you are (no way to learn
which emails exist), and a session actually ends on logout.
"""
import re
import uuid

import httpx
import pytest
import pytest_asyncio

from api.core.sessions import COOKIE_NAME


@pytest_asyncio.fixture(loop_scope="session")
async def auth_client(store):
    """A client against the real app with authentication NOT stubbed.

    Only get_store is overridden, so authenticate_user runs for real and the
    session cookie is what gets you in. httpx keeps a cookie jar, so a cookie set
    by /register or /login rides along on the next request exactly as a browser's
    would.
    """
    from api.app import app
    from api.core.auth import get_store
    from api.core.rate_limit import limiter

    app.state.store = store
    app.dependency_overrides[get_store] = lambda: store
    was_enabled = limiter.enabled
    limiter.enabled = False  # a test walks register/login several times.

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http

    app.dependency_overrides.clear()
    limiter.enabled = was_enabled


def _email() -> str:
    return f"user-{uuid.uuid4().hex[:10]}@test.invalid"


GOOD_PASSWORD = "correct-horse-battery"  # comfortably over the length floor


async def test_register_creates_an_account_and_a_session_in_the_inviting_company(
    auth_client, store, invite
):
    email = _email()
    org_id = await invite(email)
    r = await auth_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": GOOD_PASSWORD},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["email"] == email

    # The session cookie is set, and it is httpOnly.
    set_cookie = r.headers.get("set-cookie", "")
    assert COOKIE_NAME in set_cookie
    assert "httponly" in set_cookie.lower()

    # Signed in: /me works off the cookie the client now holds.
    me = await auth_client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == email

    # They joined the company that invited them, and got no company of their
    # own: a self-hosted install is one company.
    uid = await store.user_repo.get_user_id_from_email(email)
    memberships = await store.org_repo.get_memberships(uid)
    assert [m["organization_id"] for m in memberships] == [org_id]
    assert not any(m["role"] == "owner" for m in memberships)


async def test_a_duplicate_registration_is_refused(auth_client, invite):
    email = _email()
    await invite(email)
    first = await auth_client.post(
        "/api/v1/auth/register", json={"email": email, "password": GOOD_PASSWORD}
    )
    assert first.status_code == 201
    again = await auth_client.post(
        "/api/v1/auth/register", json={"email": email, "password": GOOD_PASSWORD}
    )
    # The invite was used up, so the second attempt is refused the same way a
    # stranger is: the form does not reveal that the account exists.
    assert again.status_code == 403
    assert "sign in" in again.json()["detail"].lower()


async def test_registration_validates_email_and_password(auth_client):
    bad_email = await auth_client.post(
        "/api/v1/auth/register", json={"email": "not-an-email", "password": GOOD_PASSWORD}
    )
    assert bad_email.status_code == 400

    weak = await auth_client.post(
        "/api/v1/auth/register", json={"email": _email(), "password": "short"}
    )
    assert weak.status_code == 400


async def test_login_then_logout(auth_client, invite):
    email = _email()
    await invite(email)
    await auth_client.post(
        "/api/v1/auth/register", json={"email": email, "password": GOOD_PASSWORD}
    )
    # Drop the registration cookie so we exercise login from scratch.
    auth_client.cookies.clear()

    good = await auth_client.post(
        "/api/v1/auth/login", json={"email": email, "password": GOOD_PASSWORD}
    )
    assert good.status_code == 200
    assert (await auth_client.get("/api/v1/auth/me")).status_code == 200

    out = await auth_client.post("/api/v1/auth/logout")
    assert out.status_code == 200
    # The session is really gone, not just the cookie forgotten client-side.
    assert (await auth_client.get("/api/v1/auth/me")).status_code == 401


async def test_wrong_password_and_unknown_email_are_indistinguishable(auth_client, invite):
    email = _email()
    await invite(email)
    await auth_client.post(
        "/api/v1/auth/register", json={"email": email, "password": GOOD_PASSWORD}
    )
    auth_client.cookies.clear()

    wrong = await auth_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "wrong-" + GOOD_PASSWORD}
    )
    unknown = await auth_client.post(
        "/api/v1/auth/login", json={"email": _email(), "password": GOOD_PASSWORD}
    )
    assert wrong.status_code == 401
    assert unknown.status_code == 401
    # Same status AND same message: neither reveals whether the account exists.
    assert wrong.json()["detail"] == unknown.json()["detail"]


async def test_me_without_a_session_is_401(auth_client):
    assert (await auth_client.get("/api/v1/auth/me")).status_code == 401


async def test_reset_request_answers_the_same_for_known_and_unknown(auth_client, invite):
    email = _email()
    await invite(email)
    await auth_client.post(
        "/api/v1/auth/register", json={"email": email, "password": GOOD_PASSWORD}
    )
    known = await auth_client.post(
        "/api/v1/auth/password/reset-request", json={"email": email}
    )
    unknown = await auth_client.post(
        "/api/v1/auth/password/reset-request", json={"email": _email()}
    )
    assert known.status_code == 200 and unknown.status_code == 200
    assert known.json() == unknown.json()


async def test_a_forgotten_password_is_mailed_a_link_that_works(auth_client, invite, monkeypatch):
    from api.services import email_service

    sent = []
    monkeypatch.setattr(email_service, "_send", lambda to, subject, html, text: sent.append((to, text)))
    monkeypatch.setenv("SMTP_HOST", "mail.test")
    monkeypatch.setenv("SMTP_FROM", "syntext@mail.test")
    assert (await auth_client.get("/api/v1/auth/registration")).json()["can_email"] is True
    email = _email()
    await invite(email)
    await auth_client.post("/api/v1/auth/register", json={"email": email, "password": GOOD_PASSWORD})
    for asked in (email, _email()):
        assert (await auth_client.post("/api/v1/auth/password/reset-request", json={"email": asked})).status_code == 200
    assert [to for to, _ in sent] == [email]            # nobody else is written to
    token = re.search(r"/#/reset-password/([\w-]+)", sent[0][1])[1]
    assert (await auth_client.post("/api/v1/auth/password/reset", json={"token": token, "password": "another good one 7"})).status_code == 200
    assert (await auth_client.post("/api/v1/auth/login", json={"email": email, "password": GOOD_PASSWORD})).status_code == 401
    assert (await auth_client.post("/api/v1/auth/login", json={"email": email, "password": "another good one 7"})).status_code == 200


async def test_an_install_without_email_says_so(auth_client, monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    assert (await auth_client.get("/api/v1/auth/registration")).json()["can_email"] is False


async def test_a_valid_reset_sets_a_new_password_and_ends_every_session(auth_client, store, invite):
    from datetime import timedelta
    from api.core.sessions import hash_token

    email = _email()
    await invite(email)
    reg = await auth_client.post(
        "/api/v1/auth/register", json={"email": email, "password": GOOD_PASSWORD}
    )
    assert reg.status_code == 201
    uid = await store.user_repo.get_user_id_from_email(email)

    # Mint a reset token directly (the raw token otherwise lives only in the
    # email), then spend it through the real endpoint.
    raw = "reset-" + uuid.uuid4().hex
    await store.auth_repo.create_reset_token(uid, hash_token(raw), timedelta(hours=1))

    new_password = "a-brand-new-long-password"
    done = await auth_client.post(
        "/api/v1/auth/password/reset", json={"token": raw, "password": new_password}
    )
    assert done.status_code == 200

    # The old session was revoked by the reset: the cookie still held no longer works.
    assert (await auth_client.get("/api/v1/auth/me")).status_code == 401

    # The token is single-use.
    reused = await auth_client.post(
        "/api/v1/auth/password/reset", json={"token": raw, "password": new_password}
    )
    assert reused.status_code == 400

    # The new password works; the old one does not.
    auth_client.cookies.clear()
    assert (
        await auth_client.post(
            "/api/v1/auth/login", json={"email": email, "password": new_password}
        )
    ).status_code == 200
    auth_client.cookies.clear()
    assert (
        await auth_client.post(
            "/api/v1/auth/login", json={"email": email, "password": GOOD_PASSWORD}
        )
    ).status_code == 401


async def test_someone_removed_in_team_loses_access_at_once(auth_client, store, invite, tenant):
    """Removing a person in Team is how a self-hosted owner takes access away.
    Their browser still holds a session, so the very next request must refuse
    it (403, distinct from 401 signed-out), and a correct password must not
    let them back in."""
    email = _email()
    org_id = await invite(email)
    r = await auth_client.post(
        "/api/v1/auth/register", json={"email": email, "password": GOOD_PASSWORD}
    )
    assert r.status_code == 201, r.text
    assert (await auth_client.get("/api/v1/auth/me")).status_code == 200

    uid = await store.user_repo.get_user_id_from_email(email)
    assert await store.org_repo.remove_member(
        org_id, uid, actor_user_id=tenant.owner, subject_email=email
    )

    blocked = await auth_client.get("/api/v1/auth/me")
    assert blocked.status_code == 403, blocked.text
    assert "do not have access" in blocked.json()["detail"].lower()

    auth_client.cookies.clear()
    again = await auth_client.post(
        "/api/v1/auth/login", json={"email": email, "password": GOOD_PASSWORD}
    )
    assert again.status_code == 403, again.text


async def test_changing_your_password_in_the_app(auth_client, store, invite):
    email = _email()
    await invite(email)
    r = await auth_client.post(
        "/api/v1/auth/register", json={"email": email, "password": GOOD_PASSWORD}
    )
    assert r.status_code == 201
    # An invited person chose their own password, so nothing is forced.
    assert r.json()["must_change_password"] is False

    async def change(current, new):
        return await auth_client.post(
            "/api/v1/auth/password/change",
            json={"current_password": current, "new_password": new},
        )

    assert (await change("wrong-" + GOOD_PASSWORD, "another-long-password")).status_code == 400
    assert (await change(GOOD_PASSWORD, "short")).status_code == 400
    assert (await change(GOOD_PASSWORD, GOOD_PASSWORD)).status_code == 400

    new_password = "another-long-password"
    done = await change(GOOD_PASSWORD, new_password)
    assert done.status_code == 200, done.text
    # This browser stays signed in with its fresh session.
    assert (await auth_client.get("/api/v1/auth/me")).status_code == 200

    auth_client.cookies.clear()
    assert (
        await auth_client.post("/api/v1/auth/login", json={"email": email, "password": GOOD_PASSWORD})
    ).status_code == 401
    assert (
        await auth_client.post("/api/v1/auth/login", json={"email": email, "password": new_password})
    ).status_code == 200


async def test_changing_a_password_needs_a_session(auth_client):
    r = await auth_client.post(
        "/api/v1/auth/password/change",
        json={"current_password": GOOD_PASSWORD, "new_password": "another-long-password"},
    )
    assert r.status_code == 401
