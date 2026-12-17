"""A watched folder (api/watch.py): what one check adds, replaces, removes and refuses."""
import os
import time

import pytest

from api import addon, watch

pytestmark = pytest.mark.asyncio(loop_scope="session")
OLD = time.time() - 3600


def _write(root, path, body=b"# Notes\n\nThe deadline is 3 March.", when=OLD):
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(body)
    os.utime(full, (when, when))


async def _documents(store, workspace_id):
    listed = await store.file_repo.get_files_for_workspace(workspace_id) if hasattr(
        store.file_repo, "get_files_for_workspace") else None
    if listed is None:
        from sqlalchemy import text
        async with store.file_repo.get_async_session() as session:
            rows = (await session.execute(text(
                "SELECT id, file_name FROM files WHERE workspace_id = :w ORDER BY id"), {"w": workspace_id})).all()
        return {name: fid for fid, name in rows}
    return {f["file_name"]: f["id"] for f in listed}


@pytest.fixture
async def watched(store, tenant, tmp_path):
    ws = await tenant.workspace("Shared drive")
    await watch.choose(store, ws, tenant.owner)
    # Its own folder: the test's storage keeps documents under tmp_path too.
    root = tmp_path / "drive"
    root.mkdir()
    yield ws, str(root)
    await watch.choose(store, None, tenant.owner)


async def test_new_files_are_added_and_the_rest_are_left(store, watched):
    ws, root = watched
    _write(root, "Contracts/terms.md")
    _write(root, "Old/terms.md")                       # same name in another folder
    _write(root, "notes.txt", when=time.time())        # still saving
    _write(root, ".hidden.md")
    _write(root, "~$terms.docx")
    _write(root, "photo.heic")
    _write(root, "empty.md", body=b"")

    report = await watch.check(store, root)

    assert report["files"] == 4 and report["added"] == 2 and report["waiting"] == 1
    assert set(await _documents(store, ws)) == {"terms.md", "Old - terms.md"}
    assert {s["name"]: s["why"] for s in report["skipped"]} == {"empty.md": "It is empty."}
    # Nothing new: nothing happens.
    again = await watch.check(store, root)
    assert again["added"] == again["updated"] == again["removed"] == 0


async def test_a_changed_file_replaces_its_document_once_the_new_one_is_read(store, watched):
    ws, root = watched
    _write(root, "policy.md")
    await watch.check(store, root)
    first = (await _documents(store, ws))["policy.md"]

    _write(root, "policy.md", body=b"# Policy\n\nThe deadline is now 9 March.", when=OLD + 60)
    report = await watch.check(store, root)
    assert report["updated"] == 1
    both = await store.file_repo.get_file_by_id(first)
    assert both, "the old version keeps answering while the new one is read"

    kept = (await watch._get(store, watch.FILES))["files"]["policy.md"]
    await store.file_repo.update_file_status(kept["id"], "processed")
    await watch.check(store, root)
    assert await store.file_repo.get_file_by_id(first) is None
    assert (await _documents(store, ws)) == {"policy.md": kept["id"]}


async def test_a_new_version_that_cannot_be_read_leaves_the_old_one(store, watched):
    ws, root = watched
    _write(root, "policy.md")
    await watch.check(store, root)
    first = (await _documents(store, ws))["policy.md"]
    _write(root, "policy.md", body=b"broken", when=OLD + 60)
    await watch.check(store, root)
    new = (await watch._get(store, watch.FILES))["files"]["policy.md"]["id"]
    await store.file_repo.update_file_status(new, "failed")

    report = await watch.check(store, root)

    assert (await _documents(store, ws)) == {"policy.md": first}
    assert report["skipped"][0]["why"] == "The new version could not be read; the old one stays."
    # And it is not tried again until the file changes.
    assert (await watch.check(store, root))["updated"] == 0


async def test_a_removed_file_is_removed_but_never_a_vanished_folder(store, watched):
    ws, root = watched
    for n in range(5):
        _write(root, f"note{n}.md")
    await watch.check(store, root)

    os.remove(os.path.join(root, "note0.md"))
    assert (await watch.check(store, root))["removed"] == 1
    assert "note0.md" not in await _documents(store, ws)

    for n in range(1, 4):                              # 3 of 4 at once
        os.remove(os.path.join(root, f"note{n}.md"))
    report = await watch.check(store, root)
    assert report["removed"] == 0 and report["warning"].startswith("Many files disappeared")

    os.remove(os.path.join(root, "note4.md"))          # now empty
    report = await watch.check(store, root)
    assert report["removed"] == 0 and report["warning"].startswith("The folder is empty or missing")
    assert len(await _documents(store, ws)) == 4


async def test_a_document_deleted_in_syntext_stays_deleted(store, watched):
    ws, root = watched
    _write(root, "draft.md")
    await watch.check(store, root)
    await watch._delete(store, (await _documents(store, ws))["draft.md"])
    assert (await watch.check(store, root))["added"] == 0
    assert await _documents(store, ws) == {}


async def test_it_stops_when_the_person_who_chose_may_no_longer_add(store, tenant, tmp_path):
    ws = await tenant.workspace("Shared drive")
    staff = await tenant.member("reader", scope="workspace", workspaces=[ws])
    await watch.choose(store, ws, staff)
    try:
        _write(str(tmp_path / "drive"), "terms.md")
        report = await watch.check(store, str(tmp_path / "drive"))
        assert report["added"] == 0 and "can no longer add documents" in report["warning"]
    finally:
        await watch.choose(store, None, tenant.owner)


async def test_only_an_owner_or_admin_chooses_the_workspace(store, tenant, client, monkeypatch):
    ws = await tenant.workspace("Shared drive")
    other = await tenant.member("staff")

    async def admin(self):
        return self.user_id == tenant.owner
    monkeypatch.setattr(addon.Context, "is_install_admin", admin)
    try:
        assert (await client.as_(other).put("/api/v1/watch", json={"workspace_id": ws})).status_code == 403
        r = await client.as_(tenant.owner).put("/api/v1/watch", json={"workspace_id": ws})
        assert r.status_code == 200 and r.json()["workspace_id"] == ws
        assert (await client.as_(tenant.owner).get("/api/v1/watch")).json()["workspace_id"] == ws
        assert (await client.as_(tenant.owner).put("/api/v1/watch", json={"workspace_id": None})).status_code == 200
        assert await watch.config(store) is None
    finally:
        await watch.choose(store, None, tenant.owner)
