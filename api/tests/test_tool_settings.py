"""Tool settings and recipes (step 6 part 1): behaviour people tune without code.

A tool declares settings in the same format as its form; Syntext saves them per
workspace and the job reads them as they were when it started. A recipe is a
filled-in form saved under a name, without its document fields.
"""
import pytest
from fastapi import HTTPException

from api import addon
from api.addon import jobs, tools

pytestmark = pytest.mark.asyncio(loop_scope="session")

NAME = "settingtest"
seen = {}


@addon.tool(NAME, "clean", title="Clean a list", needs=addon.READ, produces="nothing",
            form={"type": "object", "properties": {
                "sheet": {"type": "integer", "format": "document", "title": "Spreadsheet"},
                "purpose": {"type": "string", "title": "What it is for"},
                "rules": {"type": "array", "title": "Rules", "items": {"type": "string"}, "maxItems": 5}},
                  "required": ["sheet", "purpose"]},
            settings={"type": "object", "properties": {
                "strict": {"type": "boolean", "title": "Strict", "default": False},
                "words": {"type": "array", "title": "Words to hide", "items": {"type": "string"}, "default": []},
                "limit": {"type": "integer", "title": "Limit", "minimum": 1, "maximum": 10, "default": 3}}})
async def clean(job: addon.Job, inputs):
    seen[job.job_id] = dict(job.settings)


def _ctx(store, user_id):
    return addon.Context(user_id=user_id, language=None, device=addon.Device(kind="desktop"), store=store)


async def _file(store, owner, ws):
    return await store.file_repo.add_file(user_id=owner, file_name="list.csv", file_url="", workspace_id=ws)


async def test_saved_settings_reach_the_job_as_they_were_when_it_started(store, tenant):
    ws = await tenant.workspace("Settings")
    owner = _ctx(store, tenant.owner)
    sheet = await _file(store, tenant.owner, ws)

    assert (await tools.get_settings(owner, ws, NAME, "clean"))["values"] == {"strict": False, "words": [], "limit": 3}
    await tools.put_settings(owner, ws, NAME, "clean", {"strict": True, "words": ["Okafor"]})
    job_id = await tools.run(owner, ws, NAME, "clean", {"sheet": sheet, "purpose": "x"})
    # Changed after the run started: the run keeps what it started with.
    await tools.put_settings(owner, ws, NAME, "clean", {"strict": False})
    assert await jobs.run_job(store, job_id) == "succeeded"
    assert seen[job_id] == {"strict": True, "words": ["Okafor"], "limit": 3}

    listed = [t for t in await tools.available(owner, ws) if t["addon"] == NAME][0]
    assert listed["settings"]["properties"]["words"]["type"] == "array"


async def test_settings_are_checked_and_only_editors_change_them(store, tenant):
    ws = await tenant.workspace("Settings rights")
    owner = _ctx(store, tenant.owner)
    staff = _ctx(store, await tenant.member("settings-reader", scope="workspace", workspaces=[ws]))
    for bad in ({"limit": 99}, {"strict": "yes"}, {"words": "Okafor"}, {"unknown": 1}):
        with pytest.raises(HTTPException) as refused:
            await tools.put_settings(owner, ws, NAME, "clean", bad)
        assert refused.value.status_code == 422, bad
    seen_by_staff = await tools.get_settings(staff, ws, NAME, "clean")
    assert seen_by_staff["can_change"] is False
    with pytest.raises(HTTPException) as no:
        await tools.put_settings(staff, ws, NAME, "clean", {"strict": True})
    assert no.value.status_code == 403
    # Another workspace's settings are its own.
    other = await tenant.workspace("Settings other")
    await tools.put_settings(owner, ws, NAME, "clean", {"limit": 7})
    assert (await tools.get_settings(owner, other, NAME, "clean"))["values"]["limit"] == 3


async def test_recipes_are_saved_without_documents_reused_and_deleted(store, tenant):
    ws = await tenant.workspace("Recipes")
    owner = _ctx(store, tenant.owner)
    staff = _ctx(store, await tenant.member("recipe-reader", scope="workspace", workspaces=[ws]))
    sheet = await _file(store, tenant.owner, ws)

    recipe = await tools.save_recipe(owner, ws, NAME, "clean", "Monthly card statement",
                                     {"sheet": sheet, "purpose": "Expenses for my accountant",
                                      "rules": ["Amount below 0 means remove"]})
    assert recipe["inputs"] == {"purpose": "Expenses for my accountant", "rules": ["Amount below 0 means remove"]}
    # Same name replaces; staff may use recipes but not save them.
    await tools.save_recipe(owner, ws, NAME, "clean", "monthly card statement", {"purpose": "Second"})
    listed = await tools.recipes(staff, ws, NAME, "clean")
    assert [(r["title"], r["inputs"]["purpose"]) for r in listed] == [("monthly card statement", "Second")]
    with pytest.raises(HTTPException) as no:
        await tools.save_recipe(staff, ws, NAME, "clean", "Mine", {"purpose": "x"})
    assert no.value.status_code == 403
    for title, inputs in (("", {"purpose": "x"}), ("x" * 81, {"purpose": "x"}), ("Bad", {"purpose": 5}),
                          ("No purpose", {})):
        with pytest.raises(HTTPException) as refused:
            await tools.save_recipe(owner, ws, NAME, "clean", title, inputs)
        assert refused.value.status_code == 422, title
    with pytest.raises(HTTPException) as no:
        await tools.delete_recipe(staff, ws, NAME, "clean", listed[0]["id"])
    assert no.value.status_code == 403
    await tools.delete_recipe(owner, ws, NAME, "clean", listed[0]["id"])
    assert await tools.recipes(owner, ws, NAME, "clean") == []
    with pytest.raises(HTTPException) as gone:
        await tools.delete_recipe(owner, ws, NAME, "clean", listed[0]["id"])
    assert gone.value.status_code == 404


def test_a_list_field_and_settings_are_checked_when_the_tool_loads():
    with pytest.raises(ValueError, match="list holds text"):
        addon.tool(NAME, "bad1", title="Bad", form={"type": "object", "properties": {
            "x": {"type": "array", "items": {"type": "integer"}}}})(lambda job, inputs: None)
    with pytest.raises(ValueError, match="cannot pick a document"):
        addon.tool(NAME, "bad2", title="Bad", settings={"type": "object", "properties": {
            "x": {"type": "integer", "format": "document"}}})(lambda job, inputs: None)
