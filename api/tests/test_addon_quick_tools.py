"""Quick tools: a tool that answers in the same request, with no job behind it.

Held to the same checks as a job (who, which device, the form, the documents),
and to what makes it safe to run inside the app: seconds, a few at once for one
person, no AI model, and plain words when it fails.
"""
import asyncio
import datetime as dt

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import text

from api import addon
from api.addon import tools
from api.routes import addon_tools

pytestmark = pytest.mark.asyncio(loop_scope="session")

NAME = "quicktest"
FORM = {"type": "object", "required": ["word"],
        "properties": {"word": {"type": "string", "title": "Word", "minLength": 2},
                       "document": {"type": "integer", "format": "document", "title": "Document"}}}


def _ctx(store, user_id, kind="desktop"):
    return addon.Context(user_id=user_id, language="fr", device=addon.Device(kind=kind), store=store)


@pytest.fixture
def quick(monkeypatch):
    """Declare a quick tool for one test."""
    monkeypatch.setattr(tools, "_tools", dict(tools._tools))

    def declare(func, name="look", **options):
        addon.tool(NAME, name, title="Look", form=FORM, quick=True, **options)(func)
        return name
    return declare


async def _ask(ctx, ws, name="look", **inputs):
    response = Response()
    said = await addon_tools.run_tool(ws, NAME, name, response, inputs, ctx)
    return response.status_code, said


async def test_it_answers_in_the_same_request_and_keeps_nothing(store, tenant, quick):
    ws = await tenant.workspace("Quick")

    async def look(lookup, inputs):
        await lookup.progress(1, 2, "harmless")
        await addon.results.save_text(lookup, title="Seen", text=inputs["word"])
        return {"workspace": lookup.workspace_id, "language": lookup.language, "day": dt.date(2026, 12, 13),
                "limit": lookup.settings["limit"]}
    quick(look, settings={"type": "object", "properties": {"limit": {"type": "integer", "default": 3}}})

    code, said = await _ask(_ctx(store, tenant.owner), ws, word="lease")
    assert code == 200
    assert said["answer"] == {"workspace": ws, "language": "fr", "day": "2026-12-13", "limit": 3}
    assert (said["text"]["title"], said["text"]["text"]) == ("Seen", "lease")
    async with store.agent_run_repo.get_async_session() as session:
        assert (await session.execute(text("SELECT count(*) FROM agent_runs WHERE workspace_id = :w"),
                                      {"w": ws})).scalar() == 0
    listed = {t["name"]: t["quick"] for t in await tools.available(_ctx(store, tenant.owner), ws)}
    assert listed["look"] is True and listed["summarize"] is False


async def test_it_is_checked_like_any_tool(store, tenant, quick):
    ws, other = await tenant.workspace("Quick checks"), await tenant.workspace("Not theirs")
    reader = await tenant.member("reader", workspaces=[ws])
    stranger = await tenant.member("stranger", workspaces=[other])
    ran = []

    async def look(lookup, inputs):
        ran.append(inputs)
    quick(look)
    quick(look, "edit", needs=addon.UPLOAD, devices=("desktop",))
    elsewhere = await addon.results.save_file(_ctx(store, tenant.owner), other, filename="b.md", data=b"x")

    async def refused(code, user, name="look", kind="desktop", **inputs):
        with pytest.raises(HTTPException) as error:
            await _ask(_ctx(store, user, kind), ws, name, **inputs)
        assert error.value.status_code == code
    await refused(403, stranger, word="lease")
    await refused(403, reader, "edit", word="lease")
    await refused(422, tenant.owner, "edit", "phone", word="lease")
    await refused(422, reader)                                       # nothing filled in
    await refused(422, reader, word="lease", extra=1)
    await refused(422, tenant.owner, word="lease", document=elsewhere)
    assert ran == []
    assert (await _ask(_ctx(store, reader), ws, word="lease"))[0] == 200
    assert not tools._answering                                     # a refusal gives its place back


async def test_it_fails_in_plain_words_and_never_asks_the_model(store, tenant, quick):
    ws = await tenant.workspace("Quick failures")
    ctx = _ctx(store, tenant.owner)

    async def slow(lookup, inputs):
        await asyncio.sleep(5)

    async def broken(lookup, inputs):
        raise RuntimeError("secret detail")

    async def refuses(lookup, inputs):
        raise HTTPException(409, "That word is taken.")

    async def asks(lookup, inputs):
        await addon.models.ask(lookup, "hello")

    async def saves(lookup, inputs):
        await addon.results.save_file(lookup, ws, filename="x.md", data=b"x")
    quick(saves, "saves")
    quick(slow, "slow", time_limit=1)
    quick(broken, "broken")
    quick(refuses, "refuses")
    quick(asks, "asks")
    for name, code, words in (("slow", 504, "It took too long and was stopped."), ("refuses", 409, "That word is taken."),
                              ("broken", 500, "Something went wrong in this tool. The details are in the server log."),
                              ("saves", 500, "Something went wrong in this tool. The details are in the server log."),
                              ("asks", 500, "Something went wrong in this tool. The details are in the server log.")):
        with pytest.raises(HTTPException) as error:
            await _ask(ctx, ws, name, word="lease")
        assert (error.value.status_code, error.value.detail) == (code, words)
    assert await addon.documents.in_workspace(ctx, ws) == []


async def test_one_person_gets_a_few_at_once(store, tenant, quick):
    ws = await tenant.workspace("Quick queue")
    go = asyncio.Event()

    async def look(lookup, inputs):
        await go.wait()
    quick(look)
    ctx = _ctx(store, tenant.owner)
    running = [asyncio.create_task(_ask(ctx, ws, word="lease")) for _ in range(tools.MAX_QUICK_PER_PERSON)]
    await asyncio.sleep(0.2)
    with pytest.raises(HTTPException) as error:
        await _ask(ctx, ws, word="lease")
    assert error.value.status_code == 429
    go.set()
    await asyncio.gather(*running)
    assert (await _ask(ctx, ws, word="lease"))[0] == 200


async def test_a_wrong_quick_tool_is_refused_when_the_addon_loads(quick):
    async def look(lookup, inputs):
        pass
    for wrong in ({"time_limit": 60}, {"time_limit": -1}, {"produces": "file"}):
        with pytest.raises(ValueError):
            quick(look, **wrong)
