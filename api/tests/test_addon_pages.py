"""An add-on's own pages, shown inside the app (api/addon/pages.py).

Who sees a page, and the one change to the rule that Syntext is never framed:
a declared page's file, by Syntext itself, and nothing else.
"""
import httpx
import pytest
from fastapi import FastAPI, HTTPException

import api.app as main
from api import addon
from api.addon import pages
from api.routes import addon_tools

pytestmark = pytest.mark.asyncio(loop_scope="session")

NAME = "pagetest"


def _ctx(store, user_id, kind="desktop"):
    return addon.Context(user_id=user_id, language=None, device=addon.Device(kind=kind), store=store)


@pytest.fixture
def declared(tmp_path, monkeypatch):
    monkeypatch.setattr(pages, "_pages", {})
    (tmp_path / "read.html").write_text("<p>read</p>")
    (tmp_path / "edit.html").write_text("<p>edit</p>")
    (tmp_path / "other.html").write_text("<p>not declared</p>")
    addon.page(NAME, "read", title="Read", file="read.html", translations={"fr": {"title": "Lire"}})
    addon.page(NAME, "edit", title="Edit", file="edit.html", needs="upload", devices=("desktop",))
    return tmp_path


async def test_people_see_the_pages_they_may_open_on_their_device(store, tenant, declared):
    ws = await tenant.workspace("Pages")
    other = await tenant.workspace("Elsewhere")
    staff = await tenant.member("reader", workspaces=[ws])
    stranger = await tenant.member("stranger", workspaces=[other])

    assert await pages.available(_ctx(store, tenant.owner), ws) == []      # nothing serves them yet
    addon.static(FastAPI(), NAME, str(declared))

    async def names(user, kind="desktop"):
        return [p["name"] for p in await pages.available(_ctx(store, user, kind), ws)]
    assert await names(tenant.owner) == ["edit", "read"]
    assert await names(tenant.owner, "phone") == ["read"]
    assert await names(staff) == ["read"]
    with pytest.raises(HTTPException):
        await names(stranger)

    listed = await addon_tools.list_tools(ws, _ctx(store, staff))
    assert listed["pages"] == [{"addon": NAME, "name": "read", "title": "Read",
                                "url": f"/addons/{NAME}/static/read.html", "translations": {"fr": {"title": "Lire"}}, "group": "create"}]
    with pytest.raises(HTTPException):
        await addon_tools.list_documents(ws, 10, _ctx(store, stranger))


async def test_only_a_declared_page_may_be_framed_and_only_by_syntext(declared):
    addon.static(FastAPI(), NAME, str(declared))
    page = f"/addons/{NAME}/static/read.html"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
        assert (await client.get(page)).headers["X-Frame-Options"] == "SAMEORIGIN"
        for path in ("/", "/health", "/docs/en", "/api/v1/auth/me", page + "/", page + "x",
                     f"/addons/{NAME}/static/other.html", f"/addons/{NAME}/static/../static/other.html"):
            assert (await client.get(path)).headers["X-Frame-Options"] == "DENY", path


async def test_a_wrong_page_is_refused_when_the_addon_loads(declared):
    for wrong in ({"file": "../secrets.html"}, {"file": "/etc/x.html"}, {"file": "page.js"}, {"title": ""},
                  {"devices": ("watch",)}):
        with pytest.raises(ValueError):
            addon.page(NAME, "wrong", **{"title": "Wrong", "file": "read.html", **wrong})
    with pytest.raises(ValueError):                 # one name, one thing in the list
        addon.tool(NAME, "read", title="Read")
    addon.page(NAME, "gone", title="Gone", file="gone.html")
    with pytest.raises(ValueError, match="no file gone.html"):
        addon.static(FastAPI(), NAME, str(declared))
    assert f"{NAME}.gone" in pages.report_unserved()
