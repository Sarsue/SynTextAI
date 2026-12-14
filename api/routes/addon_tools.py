"""The Tools menu (api/addon/tools.py): list a workspace's tools, run one, and
see its recent runs. Every handler goes through the toolbox, which checks the
person's role in the workspace on each call.
"""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Query, Response

from .. import history
from ..addon import documents, pages, signed_in, tools
from ..addon.context import Context

addon_tools_router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["add-on tools"])


@addon_tools_router.get("/tools")
async def list_tools(workspace_id: int, ctx: Context = signed_in):
    """The tools this person may run here, and the add-on pages they may open, on this device."""
    return {"tools": await tools.available(ctx, workspace_id), "pages": await pages.available(ctx, workspace_id)}


@addon_tools_router.get("/documents")
async def list_documents(workspace_id: int, limit: int = Query(200, ge=1, le=1000), ctx: Context = signed_in):
    """The workspace's documents, newest first, for add-on pages (/addon.js)."""
    return {"documents": await documents.in_workspace(ctx, workspace_id, limit=limit)}


@addon_tools_router.get("/tool-runs")
async def list_tool_runs(workspace_id: int, ctx: Context = signed_in):
    """The latest runs in this workspace."""
    return {"runs": await tools.recent(ctx, workspace_id)}


@addon_tools_router.get("/history")
async def list_history(workspace_id: int, tool: Optional[str] = Query(None, max_length=100),
                       limit: int = Query(50, ge=1, le=history.MAX_ITEMS), ctx: Context = signed_in):
    """The caller's own chats, searches and tool runs here, newest first."""
    return await history.mine(ctx, workspace_id, tool, limit)


@addon_tools_router.delete("/history/{kind}/{item_id}", status_code=204)
async def delete_history_item(workspace_id: int, kind: str, item_id: str, ctx: Context = signed_in):
    """Delete one of the caller's own items. What it made stays."""
    await history.remove(ctx, workspace_id, kind, item_id)


@addon_tools_router.post("/tools/{addon}/{name}/runs", status_code=202)
async def run_tool(workspace_id: int, addon: str, name: str, response: Response,
                   inputs: Dict[str, Any] = Body(default_factory=dict), ctx: Context = signed_in):
    """Check the form and run the tool. A job answers 202 with a job_id, to watch
    at /api/v1/addon-jobs/{id}. A quick tool answers 200 with its answer."""
    if tools.is_quick(addon, name):
        response.status_code = 200
        return await tools.answer(ctx, workspace_id, addon, name, inputs)
    return {"job_id": await tools.run(ctx, workspace_id, addon, name, inputs)}


@addon_tools_router.get("/tools/{addon}/{name}/settings")
async def get_tool_settings(workspace_id: int, addon: str, name: str, ctx: Context = signed_in):
    """The tool's settings here, and whether this person may change them."""
    return await tools.get_settings(ctx, workspace_id, addon, name)


@addon_tools_router.put("/tools/{addon}/{name}/settings")
async def put_tool_settings(workspace_id: int, addon: str, name: str,
                            values: Dict[str, Any] = Body(default_factory=dict), ctx: Context = signed_in):
    """Change the tool's settings for this workspace. Checked against its schema."""
    return {"values": await tools.put_settings(ctx, workspace_id, addon, name, values)}


@addon_tools_router.get("/tools/{addon}/{name}/recipes")
async def list_tool_recipes(workspace_id: int, addon: str, name: str, ctx: Context = signed_in):
    """Saved, named forms for this tool."""
    return {"recipes": await tools.recipes(ctx, workspace_id, addon, name)}


@addon_tools_router.post("/tools/{addon}/{name}/recipes", status_code=201)
async def save_tool_recipe(workspace_id: int, addon: str, name: str,
                           body: Dict[str, Any] = Body(default_factory=dict), ctx: Context = signed_in):
    """Save a filled-in form under a name, without its document fields."""
    return {"recipe": await tools.save_recipe(ctx, workspace_id, addon, name, body.get("title"), body.get("inputs"))}


@addon_tools_router.delete("/tools/{addon}/{name}/recipes/{recipe_id}", status_code=204)
async def delete_tool_recipe(workspace_id: int, addon: str, name: str, recipe_id: str, ctx: Context = signed_in):
    await tools.delete_recipe(ctx, workspace_id, addon, name, recipe_id)
