"""Settings > Watched folder (api/watch.py says what it does). Owners and admins only."""
from typing import Optional

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from .. import watch
from ..addon import signed_in
from ..addon.context import Context
from ..core.permissions import Capability, assert_workspace_capability

watch_router = APIRouter(prefix="/api/v1/watch", tags=["watch"])


async def _admin(ctx: Context) -> None:
    if not await ctx.is_install_admin():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only an owner or admin can change the watched folder.")


@watch_router.get("")
async def get_watch(ctx: Context = signed_in):
    await _admin(ctx)
    chosen = await watch.config(ctx.store)
    return {"workspace_id": chosen["workspace_id"] if chosen else None,
            "status": await watch.status(ctx.store) if chosen else {}}


class Choice(BaseModel):
    workspace_id: Optional[int] = None


@watch_router.put("")
async def put_watch(body: Choice, ctx: Context = signed_in):
    await _admin(ctx)
    if body.workspace_id is not None:
        # The documents are added as the person choosing, so they must be
        # allowed to add them there.
        await assert_workspace_capability(ctx.store, ctx.user_id, body.workspace_id, Capability.UPLOAD_DOCUMENT)
    await watch.choose(ctx.store, body.workspace_id, ctx.user_id)
    return {"workspace_id": body.workspace_id, "status": {}}
