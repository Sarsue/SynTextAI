"""Staff see the company's documents the same way the owner and admins do.

Prompted 2026-12-11: a staff member's screen showed no files where the owner's
showed two. These pin what each role gets back from the file list.
"""
import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.mark.parametrize("role", ["staff", "admin"])
async def test_every_role_lists_the_workspace_files(store, tenant, client, role):
    ws = await tenant.workspace("Lectures")
    await store.file_repo.add_file(tenant.owner, "lecture.m4a", "x", 10, workspace_id=ws)
    person = await tenant.member(role, scope="organization")
    if role == "admin":
        await store.org_repo.set_member_role(tenant.org, person, "admin")

    one = await client.as_(person).get(f"/api/v1/files?workspace_id={ws}")
    every = await client.as_(person).get(f"/api/v1/files?organization_id={tenant.org}")
    owner = await client.as_(tenant.owner).get(f"/api/v1/files?workspace_id={ws}")
    assert [f["file_name"] for f in one.json()["items"]] == ["lecture.m4a"]
    assert [f["file_name"] for f in every.json()["items"]] == ["lecture.m4a"]
    assert one.json()["total"] == owner.json()["total"] == 1
