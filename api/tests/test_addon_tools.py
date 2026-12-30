"""The Tools menu (api/addon/tools.py) keeps the step 4 plan's promises.

Who sees a tool, on which device; the server checks every form value and every
picked document; recent runs show who ran what; a form Syntext cannot draw is
refused when the add-on loads.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy import text

from api import addon
from api.addon import jobs, tools

pytestmark = pytest.mark.asyncio(loop_scope="session")

NAME = "tooltest"

SHEET_FORM = {
    "type": "object",
    "properties": {
        "sheet": {"type": "integer", "format": "document", "title": "Spreadsheet", "accept": [".xlsx", ".csv"]},
        "country": {"type": "string", "title": "Country", "enum": ["Canada", "United States"]},
        "rows": {"type": "integer", "title": "Rows", "minimum": 1, "maximum": 1000},
        "notes": {"type": "boolean", "title": "Add notes"},
    },
    "required": ["sheet"],
}


@addon.tool(NAME, "sort", title="Sort expenses", description="Suggests a category for each line.",
            form=SHEET_FORM, needs="upload", produces="file",
            translations={"fr": {"title": "Trier les dépenses"}})
async def sort(job: addon.Job, inputs):
    await addon.results.save_draft(job, job.workspace_id, title="Sorted", content=str(inputs), made_by="tooltest")


@addon.tool(NAME, "peek", title="Peek", needs="read", produces="nothing")
async def peek(job: addon.Job, inputs):
    pass


@addon.tool(NAME, "editor", title="Clip editor", needs="upload", devices=("desktop",))
async def editor(job: addon.Job, inputs):
    pass


def _ctx(store, user_id, kind="desktop"):
    return addon.Context(user_id=user_id, language=None, device=addon.Device(kind=kind), store=store)


async def _file(store, owner, workspace_id, name):
    return await store.file_repo.add_file(user_id=owner, file_name=name, file_url="", workspace_id=workspace_id)


def _names(listed):
    return [t["name"] for t in listed if t["addon"] == NAME]


async def test_people_see_only_the_tools_they_may_use_on_their_device(store, tenant):
    ws = await tenant.workspace("Tools")
    other = await tenant.workspace("Other")
    staff = await tenant.member("reader", scope="workspace", workspaces=[ws])
    outsider = await tenant.member("outsider", scope="workspace", workspaces=[other])

    assert _names(await tools.available(_ctx(store, tenant.owner), ws)) == ["editor", "peek", "sort"]
    assert _names(await tools.available(_ctx(store, tenant.owner, "phone"), ws)) == ["peek", "sort"]
    # Staff who can only read see no tool that writes.
    assert _names(await tools.available(_ctx(store, staff), ws)) == ["peek"]
    with pytest.raises(HTTPException) as refused:
        await tools.available(_ctx(store, outsider), ws)
    assert refused.value.status_code == 403

    listed = {t["name"]: t for t in await tools.available(_ctx(store, tenant.owner), ws)}
    assert listed["sort"]["form"]["properties"]["sheet"]["accept"] == [".xlsx", ".csv"]
    assert "additionalProperties" not in listed["sort"]["form"]
    # One that picks a document is under Change, any other under Create.
    assert listed["sort"]["group"] == "change" and listed["editor"]["group"] == "create"
    with pytest.raises(ValueError, match="group must be one of"):
        addon.tool(NAME, "lost", title="Lost", group="mutate")
    assert listed["sort"]["translations"]["fr"]["title"] == "Trier les dépenses"


async def test_the_server_checks_every_value(store, tenant):
    ws = await tenant.workspace("Checks")
    other = await tenant.workspace("Elsewhere")
    sheet = await _file(store, tenant.owner, ws, "march.xlsx")
    letter = await _file(store, tenant.owner, ws, "letter.pdf")
    foreign = await _file(store, tenant.owner, other, "april.xlsx")
    ctx = _ctx(store, tenant.owner)

    async def refused(inputs):
        with pytest.raises(HTTPException) as exc:
            await tools.run(ctx, ws, NAME, "sort", inputs)
        assert exc.value.status_code == 422
        return exc.value.detail

    assert await refused({}) == "Fill in Spreadsheet."
    assert await refused({"sheet": sheet, "country": "Mars"}) == "Check Country."
    assert await refused({"sheet": sheet, "rows": 0}) == "Check Rows."
    assert await refused({"sheet": "seven"}) == "Check Spreadsheet."
    assert await refused({"sheet": sheet, "sneaky": 1}) == "Check the form."
    assert await refused({"sheet": foreign}) == "Pick a document from this workspace."
    assert await refused({"sheet": 999999999}) == "Pick a document from this workspace."
    assert await refused({"sheet": letter}) == "Pick a .xlsx, .csv document."

    job_id = await tools.run(ctx, ws, NAME, "sort", {"sheet": sheet, "country": "Canada", "notes": True})
    assert await jobs.run_job(store, job_id) == "succeeded"


async def test_running_checks_permission_and_device_again(store, tenant):
    ws = await tenant.workspace("Again")
    staff = await tenant.member("reader2", scope="workspace", workspaces=[ws])
    sheet = await _file(store, tenant.owner, ws, "may.csv")

    with pytest.raises(HTTPException) as no_upload:
        await tools.run(_ctx(store, staff), ws, NAME, "sort", {"sheet": sheet})
    assert no_upload.value.status_code == 403
    with pytest.raises(HTTPException) as on_phone:
        await tools.run(_ctx(store, tenant.owner, "phone"), ws, NAME, "editor", {})
    assert on_phone.value.status_code == 422
    with pytest.raises(HTTPException) as unknown:
        await tools.run(_ctx(store, tenant.owner), ws, NAME, "nothing_here", {})
    assert unknown.value.status_code == 404


async def test_recent_runs_show_who_ran_what(store, tenant):
    ws = await tenant.workspace("Runs")
    staff = await tenant.member("watcher", scope="workspace", workspaces=[ws])
    sheet = await _file(store, tenant.owner, ws, "june.xlsx")
    job_id = await tools.run(_ctx(store, tenant.owner), ws, NAME, "sort", {"sheet": sheet})
    await jobs.run_job(store, job_id)

    runs = await tools.recent(_ctx(store, staff), ws)
    assert [r["id"] for r in runs] == [job_id]
    assert runs[0]["status"] == "done" and runs[0]["job"] == "sort"
    assert runs[0]["started_by_name"].startswith("owner-") and runs[0]["mine"] is False
    assert [o["kind"] for o in runs[0]["outputs"]] == ["draft"]


async def test_the_routes(store, tenant, client):
    ws = await tenant.workspace("Routes")
    sheet = await _file(store, tenant.owner, ws, "july.xlsx")
    owner = client.as_(tenant.owner)

    res = await owner.get(f"/api/v1/workspaces/{ws}/tools", headers={"X-Syntext-Device": "kind=phone"})
    assert res.status_code == 200 and "editor" not in _names(res.json()["tools"])
    res = await owner.post(f"/api/v1/workspaces/{ws}/tools/{NAME}/sort/runs", json={"sheet": sheet})
    assert res.status_code == 202
    job_id = res.json()["job_id"]
    res = await owner.post(f"/api/v1/workspaces/{ws}/tools/{NAME}/sort/runs", json={})
    assert res.status_code == 422 and res.json()["detail"] == "Fill in Spreadsheet."
    res = await owner.get(f"/api/v1/workspaces/{ws}/tool-runs")
    assert [r["id"] for r in res.json()["runs"]] == [job_id]
    outsider = await tenant.member("nosy", scope="workspace", workspaces=[])
    assert (await client.as_(outsider).get(f"/api/v1/workspaces/{ws}/tool-runs")).status_code == 403
    async with store.agent_run_repo.get_async_session() as session:
        await session.execute(text("UPDATE agent_runs SET status = 'cancelled' WHERE id = :i"), {"i": job_id})
        await session.commit()


@pytest.mark.parametrize("form, problem", [
    ({"type": "object", "properties": {"x": {"type": "object"}}}, "must be a string"),
    ({"type": "object", "properties": {"x": {"type": "array"}}}, "list holds text"),
    ({"type": "object", "properties": {"x": {"type": "string", "pattern": "a+"}}}, "cannot draw"),
    ({"type": "object", "properties": {"x": {"type": "integer", "format": "email"}}}, "only format"),
    ({"type": "object", "properties": {"x": {"type": "integer", "format": "document", "accept": ["xlsx"]}}}, "accept"),
    ({"type": "object", "properties": {}, "required": ["x"]}, "not in properties"),
    ({"type": "object", "properties": {"x": {"type": "string", "enum": []}}}, "enum"),
    ({"type": "string"}, "JSON Schema object"),
])
def test_a_form_syntext_cannot_draw_is_refused_at_load(form, problem):
    with pytest.raises(ValueError) as exc:
        addon.tool(NAME, "broken", title="Broken", form=form)
    assert problem in str(exc.value)
