"""An add-on's own settings, for add-ons: per install, or per workspace.

Kept in addon_settings (migration 20261212_addon_settings), which Syntext owns,
so an add-on needs no table of its own just to remember a choice. Values are
JSON, at most 64 KB each. Not for secrets: a key the add-on needs belongs in the
server's environment, never in the database or the browser.

Who may change them: install settings, an owner or admin of the install's
company; workspace settings, whoever may edit that workspace. Anyone who may
read the workspace may read its settings, and anyone signed in may read install
settings, so never store anything there a staff member should not see.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from fastapi import HTTPException, status
from sqlalchemy import text

from api.addon.context import EDIT_WORKSPACE, READ, Context, check_name

MAX_VALUE_BYTES = 64 * 1024
_KEY = re.compile(r"^[a-z][a-z0-9_.-]{0,79}$")


def _check_key(key: str) -> str:
    if not isinstance(key, str) or not _KEY.match(key):
        raise ValueError(f"Setting name {key!r} must be lowercase, starting with a letter, at most 80 characters")
    return key


async def get(ctx: Context, addon_name: str, key: str, *, workspace_id: Optional[int] = None,
              default: Any = None) -> Any:
    """A setting's value, or `default` when it was never set."""
    check_name(addon_name)
    _check_key(key)
    if workspace_id is not None:
        await ctx.require(READ, workspace_id)
    async with ctx.store.file_repo.get_async_session() as session:
        row = (await session.execute(
            text("SELECT value FROM addon_settings WHERE addon = :addon AND key = :key "
                 "AND workspace_id IS NOT DISTINCT FROM :ws"),
            {"addon": addon_name, "key": key, "ws": int(workspace_id) if workspace_id is not None else None},
        )).first()
    return default if row is None else row[0]


async def put(ctx: Context, addon_name: str, key: str, value: Any, *,
              workspace_id: Optional[int] = None) -> None:
    """Set a setting. None removes it."""
    check_name(addon_name)
    _check_key(key)
    if workspace_id is not None:
        await ctx.require(EDIT_WORKSPACE, workspace_id)
    elif not await ctx.is_install_admin():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only an owner or admin can change this setting.")
    params = {"addon": addon_name, "key": key, "ws": int(workspace_id) if workspace_id is not None else None}
    encoded = None
    if value is not None:
        encoded = json.dumps(value)
        if len(encoded.encode("utf-8")) > MAX_VALUE_BYTES:
            raise ValueError("A setting can hold at most 64 KB")
    async with ctx.store.file_repo.get_async_session() as session:
        async with session.begin():
            await session.execute(
                text("DELETE FROM addon_settings WHERE addon = :addon AND key = :key "
                     "AND workspace_id IS NOT DISTINCT FROM :ws"), params)
            if encoded is not None:
                await session.execute(
                    text("INSERT INTO addon_settings (addon, workspace_id, key, value) "
                         "VALUES (:addon, :ws, :key, CAST(:value AS JSONB))"),
                    {**params, "value": encoded})
