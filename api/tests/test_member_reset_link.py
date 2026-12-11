"""An administrator hands a member a password reset link (organizations.py)."""
import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _url(org, uid):
    return f"/api/v1/organizations/{org}/members/{uid}/reset-link"


async def test_the_owner_gets_a_one_day_link_for_staff(store, tenant, client):
    staff = await tenant.member("staff")
    res = await client.as_(tenant.owner).post(_url(tenant.org, staff))
    assert res.status_code == 200, res.text
    body = res.json()
    assert "/#/reset-password/" in body["url"]
    assert body["expires_in_hours"] == 24
    # The link is the real thing: a reset token for that person, spent once.
    from api.core.sessions import hash_token
    raw = body["url"].rsplit("/", 1)[1]
    assert await store.auth_repo.consume_reset_token(hash_token(raw)) == staff
    assert await store.auth_repo.consume_reset_token(hash_token(raw)) is None

async def test_nobody_can_reset_the_owner_or_themselves(store, tenant, client):
    admin = await tenant.member("admin")
    await store.org_repo.set_member_role(tenant.org, admin, "admin")
    assert (await client.as_(admin).post(_url(tenant.org, tenant.owner))).status_code == 403
    assert (await client.as_(tenant.owner).post(_url(tenant.org, tenant.owner))).status_code == 400


async def test_an_admin_cannot_reset_another_admin(store, tenant, client):
    a1 = await tenant.member("admin1")
    a2 = await tenant.member("admin2")
    for a in (a1, a2):
        await store.org_repo.set_member_role(tenant.org, a, "admin")
    assert (await client.as_(a1).post(_url(tenant.org, a2))).status_code == 403
    staff = await tenant.member("staff")
    assert (await client.as_(a1).post(_url(tenant.org, staff))).status_code == 200


async def test_staff_cannot_issue_links(store, tenant, client):
    s1 = await tenant.member("s1")
    s2 = await tenant.member("s2")
    assert (await client.as_(s1).post(_url(tenant.org, s2))).status_code == 403


async def test_a_stranger_is_not_found(store, tenant, client):
    outsider = await tenant.new_user("outsider")
    assert (await client.as_(tenant.owner).post(_url(tenant.org, outsider))).status_code == 404
