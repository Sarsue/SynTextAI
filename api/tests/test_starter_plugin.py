"""The starter plug-in people copy (api/examples/starter) must always work.

Its own tests run here, and it is held to the same rule as every plug-in: the
toolbox and nothing else from Syntext. Its tool is put on the list only while
these tests run, because other tests check exactly which tools Syntext ships.
"""
import ast
import pathlib
import sys

import pytest

from api import addon
from api.addon import jobs, tools
from api.core.addons import read_label

EXAMPLES = pathlib.Path(__file__).resolve().parent.parent / "examples"
sys.path.insert(0, str(EXAMPLES))
import starter  # noqa: E402
from starter.tests.test_starter import *  # noqa: E402,F401,F403

KEY = "starter.mentions"
_tool = tools._tools.pop(KEY)


@pytest.fixture(autouse=True)
def on_the_list(monkeypatch):
    monkeypatch.setitem(tools._tools, KEY, _tool)


def test_it_has_a_good_label_and_imports_only_the_toolbox():
    assert read_label(str(EXAMPLES), "starter")["contract"] == addon.CONTRACT
    for node in ast.walk(ast.parse((EXAMPLES / "starter" / "__init__.py").read_text())):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("api"):
            assert node.module == "api" and [a.name for a in node.names] == ["addon"]
        if isinstance(node, ast.Import):
            assert not any(a.name.startswith("api") for a in node.names)


async def test_its_page_is_served_and_its_address_needs_sign_in():
    import httpx
    from fastapi import FastAPI

    from api.core.auth import get_store

    app = FastAPI()
    starter.register(app)
    app.dependency_overrides[get_store] = lambda: None
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for name in ("page.html", "page.js", "page.css"):
            assert (await client.get(f"/addons/starter/static/{name}")).status_code == 200
        refused = await client.get("/addons/starter/api/workspaces/1/mentions", params={"phrase": "x"})
        assert refused.status_code == 401
