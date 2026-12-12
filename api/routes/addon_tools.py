"""The Tools menu (api/addon/tools.py): list a workspace's tools, run one, and
see its recent runs. Every handler goes through the toolbox, which checks the
person's role in the workspace on each call.
"""
from typing import Any, Dict

from fastapi import APIRouter, Body

from ..addon import signed_in, tools
from ..addon.context import Context

addon_tools_router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["add-on tools"])


@addon_tools_router.get("/tools")
async def list_tools(workspace_id: int, ctx: Context = signed_in):
    """The tools this person may run here, on this device."""
    return {"tools": await tools.available(ctx, workspace_id)}


@addon_tools_router.get("/tool-runs")
async def list_tool_runs(workspace_id: int, ctx: Context = signed_in):
    """The latest runs in this workspace."""
    return {"runs": await tools.recent(ctx, workspace_id)}


@addon_tools_router.post("/tools/{addon}/{name}/runs", status_code=202)
async def run_tool(workspace_id: int, addon: str, name: str,
                   inputs: Dict[str, Any] = Body(default_factory=dict), ctx: Context = signed_in):
    """Check the form and start the tool. Watch it at /api/v1/addon-jobs/{id}."""
    return {"job_id": await tools.run(ctx, workspace_id, addon, name, inputs)}
