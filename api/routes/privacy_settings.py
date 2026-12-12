"""Settings > Privacy: the privacy filter's settings (api/privacy.py).

Owners and admins of the install read and change them, and try them on some
text before trusting them. Drawn by the frontend from privacy.SCHEMA, with the
same field kinds tools use, so a new setting needs no new screen.
"""
import copy
import os
from typing import Any, Dict

from fastapi import APIRouter, Body, HTTPException, status
from jsonschema import Draft202012Validator

from .. import privacy
from ..addon import settings as stored
from ..addon import signed_in
from ..addon.context import Context

privacy_router = APIRouter(prefix="/api/v1/privacy", tags=["privacy"])

_CHECK = {**copy.deepcopy(privacy.SCHEMA), "additionalProperties": False}
MAX_PREVIEW_CHARS = 20_000


async def _admin(ctx: Context) -> None:
    if not await ctx.is_install_admin():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only an owner or admin can see or change privacy settings.")


def _check(values: Any) -> Dict[str, Any]:
    if not isinstance(values, dict):
        raise HTTPException(status_code=422, detail="Check the settings.")
    errors = list(Draft202012Validator(_CHECK).iter_errors(values))
    if errors:
        field = errors[0].path[0] if errors[0].path else None
        label = privacy.SCHEMA["properties"].get(field, {}).get("title", "the settings")
        raise HTTPException(status_code=422, detail=f"Check {label}.")
    return values


async def _current() -> Dict[str, Any]:
    saved = await privacy.stored_values()
    found = await privacy.policy()
    values = {**privacy.DEFAULTS, **saved}
    if found is not None:
        values["chat"], values["indexing"] = found.chat, found.indexing
    return values


@privacy_router.get("")
async def get_privacy(ctx: Context = signed_in):
    await _admin(ctx)
    return {
        "schema": privacy.SCHEMA,
        "values": await _current(),
        # Where text goes. A local service never receives anything from outside.
        "local": {"chat": privacy.is_local(os.getenv("INFERENCE_BASE_URL", "https://inference.do-ai.run/v1")),
                  "indexing": privacy.is_local(os.getenv("DO_EMBEDDINGS_URL", ""))},
        "hidden_last_7_days": await privacy.counts(7),
    }


@privacy_router.put("")
async def put_privacy(values: Dict[str, Any] = Body(default_factory=dict), ctx: Context = signed_in):
    await _admin(ctx)
    await stored.put(ctx, privacy.SETTING_ADDON, privacy.SETTING_KEY, _check(values))
    privacy.forget()
    return {"values": await _current()}


@privacy_router.post("/preview")
async def preview_privacy(body: Dict[str, Any] = Body(default_factory=dict), ctx: Context = signed_in):
    """What these settings (or the saved ones) would send, for the test box."""
    await _admin(ctx)
    text = body.get("text")
    if not isinstance(text, str) or len(text) > MAX_PREVIEW_CHARS:
        raise HTTPException(status_code=422, detail=f"Paste up to {MAX_PREVIEW_CHARS:,} characters.")
    values = _check(body["values"]) if isinstance(body.get("values"), dict) else await _current()
    return privacy.preview(text, values)
