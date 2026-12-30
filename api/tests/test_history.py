"""Tool history (api/history.py): your own chats, searches and tool runs, in one list.

The promise that matters most is that it is yours alone. The rest: newest
first, a plug-in's runs appear by themselves, one tool at a time when asked,
nothing links to a document that is gone, and deleting an item keeps its files.
"""
import json

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from api import addon, history
from api.addon import tools

pytestmark = pytest.mark.asyncio(loop_scope="session")

NAME = "historytest"


@addon.tool(NAME, "count", title="Count words", needs="read", produces="text",
            form={"type": "object", "properties": {
                "document": {"type": "integer", "format": "document", "title": "Document"}}},
            translations={"fr": {"title": "Compter les mots"}})
async def count(job: addon.Job, inputs):
    pass


def _ctx(store, user_id):
    return addon.Context(user_id=user_id, language=None, device=addon.Device(kind="desktop"), store=store)


async def _run(store, user, workspace, tool, *, status="succeeded", inputs=None, result=None, ago=0):
    name, job = tool.split(".")
    async with store.agent_run_repo.get_async_session() as session:
        run_id = (await session.execute(
            text("INSERT INTO agent_runs (run_type, agent_name, status, payload, result, user_id, workspace_id, "
                 "priority, attempts, max_attempts, created_at) VALUES ('addon_job', 'x', :s, CAST(:p AS jsonb), "
                 "CAST(:r AS jsonb), :u, :w, 100, 0, 1, now() - make_interval(mins => :ago)) RETURNING id"),
            {"s": status, "p": json.dumps({"addon": name, "job": job, "inputs": inputs or {}}),
             "r": json.dumps(result or {}), "u": user, "w": workspace, "ago": ago})).scalar()
        await session.commit()
    return str(run_id)


async def _chat(store, user, workspace, question, ago=0):
    chat = await store.chat_repo.add_chat_history("New Chat", user, workspace)
    await store.chat_repo.add_message(question, "user", user, chat)
    async with store.agent_run_repo.get_async_session() as session:
        await session.execute(text("UPDATE messages SET timestamp = (now() AT TIME ZONE 'UTC') - "
                                   "make_interval(mins => :ago) WHERE chat_history_id = :c"), {"ago": ago, "c": chat})
        await session.commit()
    return chat


async def _titles(store, user, workspace, **kwargs):
    return [i["title"] for i in (await history.mine(_ctx(store, user), workspace, **kwargs))["items"]]


async def test_one_list_newest_first_and_one_tool_when_asked(store, tenant):
    ws = await tenant.workspace("History")
    me = tenant.owner
    doc = await store.file_repo.add_file(user_id=me, file_name="Handbook.pdf", file_url="", workspace_id=ws)
    await _chat(store, me, ws, "How many vacation days?", ago=40)
    await _run(store, me, ws, f"{NAME}.count", inputs={"document": doc}, ago=30)
    await _run(store, me, ws, "syntext.write", inputs={"request": "An onboarding checklist"}, status="failed", ago=20)
    await history.save_search(store, me, ws, "refund policy")
    # A chat with nothing in it is not history.
    await store.chat_repo.add_chat_history("New Chat", me, ws)

    items = (await history.mine(_ctx(store, me), ws))["items"]
    assert [(i["tool"], i["title"]) for i in items] == [
        ("find", "refund policy"), ("write", "An onboarding checklist"),
        (f"{NAME}.count", "Handbook.pdf"), ("chat", "How many vacation days?")]
    assert items[1]["status"] == "failed" and items[1]["words"] == "An onboarding checklist"
    assert items[2]["tool_titles"] == {"fr": "Compter les mots"}

    assert await _titles(store, me, ws, tool="write") == ["An onboarding checklist"]
    assert await _titles(store, me, ws, tool="chat") == ["How many vacation days?"]
    assert await _titles(store, me, ws, tool=f"{NAME}.count") == ["Handbook.pdf"]
    # Translate is two tools to the server and one to a person. Change is all of its group.
    await _run(store, me, ws, "syntext.translate", inputs={"document": doc}, status="failed", ago=2)
    await _run(store, me, ws, "syntext.translate_video", inputs={"language": "Français"}, status="failed", ago=1)
    assert await _titles(store, me, ws, tool="syntext.translate") == ["Français", "Handbook.pdf"]
    assert await _titles(store, me, ws, tool="change") == ["Français", "Handbook.pdf", "Handbook.pdf"]
    first = await history.mine(_ctx(store, me), ws, limit=1)
    assert len(first["items"]) == 1 and first["more"] is True


async def test_it_is_yours_alone(store, tenant):
    ws, other = await tenant.workspace("Shared"), await tenant.workspace("Closed")
    staff = await tenant.member("colleague", scope="workspace", workspaces=[ws])
    chat = await _chat(store, tenant.owner, ws, "Private question")
    run = await _run(store, tenant.owner, ws, f"{NAME}.count")
    await history.save_search(store, tenant.owner, ws, "salary")

    assert await _titles(store, staff, ws) == []
    # Nor does a search show among the workspace's recent runs.
    assert all(r["job"] for r in await tools.recent(_ctx(store, staff), ws))
    # Not even the owner's word deletes a colleague's, and "not yours" reads as "not there".
    for kind, item in (("chat", str(chat)), ("run", run), ("search", run)):
        with pytest.raises(HTTPException) as refused:
            await history.remove(_ctx(store, staff), ws, kind, item)
        assert refused.value.status_code == 404
    with pytest.raises(HTTPException):
        await history.mine(_ctx(store, staff), other)
    assert len(await _titles(store, tenant.owner, ws)) == 3


async def test_deleting_keeps_what_was_made_and_a_gone_document_is_not_linked(store, tenant):
    ws = await tenant.workspace("Deleting")
    me = tenant.owner
    async with store.agent_run_repo.get_async_session() as session:
        draft = (await session.execute(
            text("INSERT INTO generated_documents (workspace_id, created_by, title, prompt, content, status) "
                 "VALUES (:w, :u, 'Checklist', 'p', 'c', 'draft') RETURNING id"), {"w": ws, "u": me})).scalar()
        await session.commit()
    made = {"outputs": [{"kind": "draft", "id": draft}, {"kind": "file", "id": 999999999}]}
    run = await _run(store, me, ws, "syntext.write", inputs={"request": "r"}, result=made)
    going = await _run(store, me, ws, f"{NAME}.count", status="running", ago=5)

    item = (await history.mine(_ctx(store, me), ws))["items"][0]
    assert item["title"] == "Checklist" and item["outputs"] == [{"kind": "draft", "id": draft}]

    await history.remove(_ctx(store, me), ws, "run", run)
    with pytest.raises(HTTPException) as refused:
        await history.remove(_ctx(store, me), ws, "run", going)
    assert refused.value.status_code == 409
    async with store.agent_run_repo.get_async_session() as session:
        assert (await session.execute(text("SELECT 1 FROM generated_documents WHERE id = :i"), {"i": draft})).first()
    async with store.agent_run_repo.get_async_session() as session:
        await session.execute(text("DELETE FROM agent_runs WHERE id = :i"), {"i": going})
        await session.commit()


async def test_the_app_saves_a_search_once_and_reopening_leaves_it_where_it_was(store, tenant, client, monkeypatch):
    ws = await tenant.workspace("Searches")

    async def embed(_text):
        return [0.01] * 1024

    async def found(**_kwargs):
        return []

    monkeypatch.setattr("api.query.retrieval.get_text_embedding", embed)
    monkeypatch.setattr(store.search_index, "search", found)
    http = client.as_(tenant.owner)
    for words in ("first", "second", "first"):
        assert (await http.get(f"/api/v1/search?q={words}&workspace_id={ws}")).status_code == 200
    assert await _titles(store, tenant.owner, ws) == ["first", "second"]
    await http.get(f"/api/v1/search?q=second&workspace_id={ws}&remember=false")
    body = (await http.get(f"/api/v1/workspaces/{ws}/history?tool=find")).json()
    assert [i["title"] for i in body["items"]] == ["first", "second"]

    gone = await http.delete(f"/api/v1/workspaces/{ws}/history/search/{body['items'][0]['id']}")
    assert gone.status_code == 204
    assert await _titles(store, tenant.owner, ws) == ["second"]
