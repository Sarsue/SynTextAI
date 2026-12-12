"""The add-on toolbox (api/addon): an add-on can do a whole job with it, and it
never lets an add-on see what its person cannot.

Driven through a small app holding only the sample add-on in
addon_fixtures/toolbox_demo, with sign-in stubbed to whoever the test says.
"""
import ast
import importlib
import json
import pathlib
import sys

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from starlette.requests import Request

from api import addon
from api.addon import context as addon_context
from api.core.auth import authenticate_user, get_store
from api.core.addons import read_label

FIXTURES = pathlib.Path(__file__).parent / "addon_fixtures"


def _load_demo():
    if str(FIXTURES) not in sys.path:
        sys.path.insert(0, str(FIXTURES))
    return importlib.import_module("toolbox_demo")


# --- The contract itself -----------------------------------------------------

def test_the_sample_addon_imports_nothing_from_syntext_but_the_toolbox():
    allowed = {"api.addon"}
    offenders = []
    for path in (FIXTURES / "toolbox_demo").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                names = [f"{base}.{a.name}" if base == "api" else base for a in node.names]
            else:
                continue
            for name in names:
                if (name == "api" or name.startswith("api.")) and name not in allowed:
                    offenders.append(f"{path.name}: {name}")
    assert not offenders, offenders


def test_the_sample_addon_has_a_good_label():
    assert read_label(str(FIXTURES), "toolbox_demo")["contract"] == addon.CONTRACT


def test_addon_tables_must_carry_the_addon_prefix():
    from sqlalchemy import Column, Integer, MetaData, Table
    good, bad = MetaData(), MetaData()
    Table("addon_hello_notes", good, Column("id", Integer, primary_key=True))
    Table("users_copy", bad, Column("id", Integer, primary_key=True))
    app = FastAPI()
    addon.database.create_tables(app, "hello", good)
    with pytest.raises(ValueError, match="must start with addon_hello_"):
        addon.database.create_tables(app, "hello", bad)


def test_addon_names_are_checked():
    with pytest.raises(ValueError):
        addon.router("Bad Name")
    assert addon.router("expense_presort").prefix == "/addons/expense_presort/api"


# --- Device ------------------------------------------------------------------

def _request(headers):
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw})


def test_device_comes_from_the_app_and_falls_back_to_the_browser():
    read = addon_context.read_device
    assert read(_request({"X-Syntext-Device": "kind=phone; installed=1; width=390"})) == \
        addon.Device(kind="phone", installed=True, width=390)
    assert read(_request({"X-Syntext-Device": "kind=desktop; installed=0; width=1440"})).kind == "desktop"
    iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148"
    ipad = "Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X)"
    mac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) Safari/605.1.15"
    assert read(_request({"User-Agent": iphone})).kind == "phone"
    assert read(_request({"User-Agent": ipad})).kind == "tablet"
    assert read(_request({"User-Agent": mac})).kind == "desktop"
    assert read(_request({})).kind == "unknown"
    # Nonsense never raises and never reads as a phone.
    junk = read(_request({"X-Syntext-Device": "kind=toaster; installed=yes; width=-5", "User-Agent": mac}))
    assert junk == addon.Device(kind="desktop", installed=False, width=None)


# --- Driving the toolbox -----------------------------------------------------

@pytest_asyncio.fixture(loop_scope="session")
async def demo(store, tenant):
    demo = _load_demo()
    app = FastAPI()
    demo.register(app)
    current = {"user_id": tenant.owner}

    async def _as_current_user():
        return {"user_id": current["user_id"], "user_info": {}}

    app.dependency_overrides[authenticate_user] = _as_current_user
    app.dependency_overrides[get_store] = lambda: store
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        class Demo:
            def as_(self, user_id):
                current["user_id"] = user_id
                return http
        yield Demo()


async def _document(store, owner, workspace_id, name, pages, flags=None):
    file_id = await store.file_repo.add_file(user_id=owner, file_name=name, file_url="", workspace_id=workspace_id)
    async with store.file_repo.get_async_session() as session:
        async with session.begin():
            for number, content in pages:
                await session.execute(
                    text("INSERT INTO segments (file_id, page_number, content, meta_data) "
                         "VALUES (:f, :p, :c, CAST(:m AS JSON))"),
                    {"f": file_id, "p": number, "c": content,
                     "m": json.dumps(flags(number) if flags else {})})
    return file_id


def _ctx(store, user_id):
    return addon.Context(user_id=user_id, language=None, device=addon.Device(), store=store)


@pytest.mark.asyncio(loop_scope="session")
async def test_an_addon_does_a_whole_job_with_the_toolbox(store, tenant, demo, monkeypatch):
    ws = await tenant.workspace("Toolbox")
    file_id = await _document(store, tenant.owner, ws, "manual.pdf",
                              [(1, "Turn the valve left."), (2, "Then wait ten minutes.")])
    asked = []

    async def fake_chat(prompt, max_tokens=800, **kwargs):
        asked.append(prompt)
        return "Turn the valve left, then wait."

    from api.services import llm_service
    monkeypatch.setattr(llm_service, "gradient_chat", fake_chat)

    res = await demo.as_(tenant.owner).post(
        f"/addons/toolbox_demo/api/workspaces/{ws}/files/{file_id}/summary",
        headers={"X-Syntext-Device": "kind=phone; installed=1; width=390"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["device"] == "phone"
    assert "Summarise in 40 words" in asked[0] and "Then wait ten minutes." in asked[0]

    async with store.file_repo.get_async_session() as session:
        row = (await session.execute(
            text("SELECT workspace_id, title, prompt, content, created_by FROM generated_documents WHERE id = :i"),
            {"i": body["draft_id"]})).first()
    assert row.workspace_id == ws and row.title == "Summary of manual.pdf"
    assert row.prompt == "Made by Toolbox demo" and row.created_by == tenant.owner
    assert await addon.settings.get(_ctx(store, tenant.owner), "toolbox_demo", "last_summary",
                                    workspace_id=ws) == body["draft_id"]


@pytest.mark.asyncio(loop_scope="session")
async def test_routes_are_locked_to_signed_in_people(store, tenant):
    demo = _load_demo()
    app = FastAPI()
    demo.register(app)
    app.dependency_overrides[get_store] = lambda: store
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        res = await http.post("/addons/toolbox_demo/api/workspaces/1/files/1/summary")
    assert res.status_code == 401


@pytest.mark.asyncio(loop_scope="session")
async def test_no_helper_reaches_a_workspace_the_person_cannot_open(store, tenant, demo, monkeypatch):
    ours = await tenant.workspace("Ours")
    theirs = await tenant.workspace("Theirs")
    secret = await _document(store, tenant.owner, theirs, "secret.pdf", [(1, "Salaries.")])
    staff = await tenant.member("outsider", scope="workspace", workspaces=[ours])
    ctx = _ctx(store, staff)

    async def must_not_search(*args, **kwargs):
        raise AssertionError("searched a workspace the person cannot open")

    monkeypatch.setattr("api.addon.search.retrieve", must_not_search)

    for call, code in [
        (addon.documents.in_workspace(ctx, theirs), 403),
        (addon.documents.get(ctx, secret), 404),  # never 403: ids elsewhere stay unknown
        (addon.documents.pages(ctx, secret), 404),
        (addon.documents.original(ctx, secret), 404),
        (addon.search.search(ctx, theirs, "salaries"), 403),
        (addon.results.save_draft(ctx, theirs, title="x", content="y", made_by="t"), 403),
        (addon.results.save_file(ctx, theirs, filename="x.txt", data=b"y"), 403),
        (addon.settings.get(ctx, "toolbox_demo", "k", workspace_id=theirs), 403),
    ]:
        with pytest.raises(HTTPException) as refused:
            await call
        assert refused.value.status_code == code

    # Read-only staff can read their own workspace, but cannot write to it.
    assert await addon.documents.in_workspace(ctx, ours) == []
    with pytest.raises(HTTPException) as refused:
        await addon.results.save_draft(ctx, ours, title="x", content="y", made_by="t")
    assert refused.value.status_code == 403
    with pytest.raises(HTTPException) as refused:
        await addon.settings.put(ctx, "toolbox_demo", "k", 1, workspace_id=ours)
    assert refused.value.status_code == 403
    with pytest.raises(HTTPException) as refused:
        await addon.settings.put(ctx, "toolbox_demo", "k", 1)
    assert refused.value.status_code == 403

    # Through the add-on's own route too.
    res = await demo.as_(staff).post(f"/addons/toolbox_demo/api/workspaces/{theirs}/files/{secret}/summary")
    assert res.status_code == 404


@pytest.mark.asyncio(loop_scope="session")
async def test_someone_removed_midway_is_refused_on_the_next_call(store, tenant):
    ws = await tenant.workspace("Shared")
    file_id = await _document(store, tenant.owner, ws, "plan.md", [(1, "The plan.")])
    staff = await tenant.member("leaver", scope="workspace", workspaces=[ws])
    ctx = _ctx(store, staff)

    assert (await addon.documents.pages(ctx, file_id))[0]["text"] == "The plan."
    await store.org_repo.set_member_access(tenant.org, staff, "workspace", [])
    with pytest.raises(HTTPException) as refused:
        await addon.documents.pages(ctx, file_id)
    assert refused.value.status_code == 404


@pytest.mark.asyncio(loop_scope="session")
async def test_a_saved_file_is_an_ordinary_upload(store, tenant):
    ws = await tenant.workspace("Results")
    ctx = _ctx(store, tenant.owner)
    file_id = await addon.results.save_file(ctx, ws, filename="sorted.csv", data=b"date,amount\n2026-12-01,40\n")

    record = await store.file_repo.get_file_by_id(file_id)
    assert record["workspace_id"] == ws and record["file_url"]
    assert await addon.documents.original(ctx, file_id) == b"date,amount\n2026-12-01,40\n"
    async with store.file_repo.get_async_session() as session:
        queued = (await session.execute(
            text("SELECT count(*) FROM agent_runs WHERE file_id = :f AND run_type = 'ingest_file'"),
            {"f": file_id})).scalar()
    assert queued == 1

    for filename, data, code in [("sorted.csv", b"again", 409), ("movie.exe", b"x", 400), ("empty.txt", b"", 400)]:
        with pytest.raises(HTTPException) as refused:
            await addon.results.save_file(ctx, ws, filename=filename, data=data)
        assert refused.value.status_code == code


@pytest.mark.asyncio(loop_scope="session")
async def test_transcripts_and_search_come_back_with_their_places(store, tenant, monkeypatch):
    ws = await tenant.workspace("Lectures")
    ctx = _ctx(store, tenant.owner)
    lecture = await _document(
        store, tenant.owner, ws, "week1.mp3", [(1, "Welcome."), (2, "Today, valves.")],
        flags=lambda n: {"flags": {"type": "media", "start_time": (n - 1) * 60 + 2.5, "end_time": n * 60 - 1.0}},
    )
    assert await addon.documents.transcript(ctx, lecture) == [
        {"start": 2.5, "end": 59.0, "text": "Welcome."},
        {"start": 62.5, "end": 119.0, "text": "Today, valves."},
    ]
    notes = await _document(store, tenant.owner, ws, "notes.md", [(1, "Notes.")])
    with pytest.raises(HTTPException) as refused:
        await addon.documents.transcript(ctx, notes)
    assert refused.value.status_code == 400

    async def fake_retrieve(store_, *, query, user_id, top_k, workspace_id=None, **kwargs):
        assert workspace_id == ws and user_id == tenant.owner
        return [{"file_id": lecture, "file_name": "week1.mp3", "page_number": 2, "content": "Today, valves."}]

    monkeypatch.setattr("api.addon.search.retrieve", fake_retrieve)
    assert await addon.search.search(ctx, ws, "valves") == [{
        "file_id": lecture, "file_name": "week1.mp3", "page": 2, "place": "at 1:00", "text": "Today, valves.",
    }]


@pytest.mark.asyncio(loop_scope="session")
async def test_settings_per_install_and_per_workspace(store, tenant, monkeypatch):
    ws = await tenant.workspace("Settings")
    ctx = _ctx(store, tenant.owner)
    assert await addon.settings.get(ctx, "toolbox_demo", "tone", default="plain") == "plain"

    async def admin(self):
        return True

    monkeypatch.setattr(addon.Context, "is_install_admin", admin)
    try:
        await addon.settings.put(ctx, "toolbox_demo", "tone", {"style": "short"})
        await addon.settings.put(ctx, "toolbox_demo", "tone", "long", workspace_id=ws)
        assert await addon.settings.get(ctx, "toolbox_demo", "tone") == {"style": "short"}
        assert await addon.settings.get(ctx, "toolbox_demo", "tone", workspace_id=ws) == "long"
        await addon.settings.put(ctx, "toolbox_demo", "tone", "longer", workspace_id=ws)
        assert await addon.settings.get(ctx, "toolbox_demo", "tone", workspace_id=ws) == "longer"
        with pytest.raises(ValueError):
            await addon.settings.put(ctx, "toolbox_demo", "tone", "x" * 70000)
    finally:
        await addon.settings.put(ctx, "toolbox_demo", "tone", None)
    assert await addon.settings.get(ctx, "toolbox_demo", "tone") is None
