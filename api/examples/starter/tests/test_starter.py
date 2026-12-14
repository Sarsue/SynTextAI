"""Run inside Syntext, against a real database: docs/DEVELOPERS.md, Testing it."""
import api.app  # noqa: F401  loads the plug-ins, so the import below finds this one
import starter
from api import addon

PAGES = [{"page": 1, "text": "Mr. Art Vance starts the lease.\nART  VANCE pays in May."},
         {"page": 2, "text": "Nothing here."}]


async def test_it_finds_whole_words_in_any_case():
    assert [m["page"] for m in starter.find(PAGES, "art vance")] == [1, 1]
    assert len(starter.find(PAGES, "art")) == 2          # not "starts"
    assert starter.find(PAGES, "  ") == []


async def test_languages_without_spaces():
    assert len(starter.find([{"page": 1, "text": "纳税人有权。每位纳税人都有权。"}], "纳税人")) == 2


async def test_the_tool_lists_each_mention_with_its_page(store, tenant, monkeypatch):
    workspace = await tenant.workspace("Starter")
    ctx = addon.Context(user_id=tenant.owner, language=None, device=addon.Device(), store=store)
    document = await addon.results.save_file(ctx, workspace, filename="lease.md", data=b"x")

    async def pages(ctx, file_id):
        return PAGES
    monkeypatch.setattr(addon.documents, "pages", pages)
    job = await addon.tools.run(ctx, workspace, starter.NAME, "mentions", {"document": document, "phrase": "Art Vance"})
    assert await addon.jobs.run_job(store, job) == "succeeded"
    answer = (await addon.jobs.get(ctx, job))["text"]
    assert answer["text"].startswith("2 mentions.")
    assert [(p["file_id"], p["page"]) for p in answer["passages"]] == [(document, 1)] * 2

    found = (await addon.tools.answer(ctx, workspace, starter.NAME, "overview", {"phrase": "art vance"}))["answer"]
    assert found["read"] == 1 and found["documents"][0]["count"] == 2
