"""The homepage demo's routes (api/demo.py says what it does and keeps).

Public, for visitors: whether it is on, add one file or link, read its result
by an unguessable id. For owners and admins: turn it on, remove a listed link.
"""
import asyncio
import copy
import tempfile
import time
from typing import Any, Dict
from urllib.parse import unquote

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from jsonschema import Draft202012Validator

from .. import demo
from ..addon import settings as stored
from ..addon import signed_in
from ..addon.context import Context
from ..core.auth import get_store
from ..core.rate_limit import limiter
from ..core.storage_backends import LocalStorageBackend, content_type_for, get_backend
from ..ingestion.links import LinkRefused, kind_of
from ..ingestion.media import speech_available
from ..repositories.repository_manager import RepositoryManager

demo_router = APIRouter(prefix="/api/v1/demo", tags=["demo"])

_CHECK = {**copy.deepcopy(demo.SCHEMA), "additionalProperties": False}
_speech = (0.0, False)


async def _hears() -> bool:
    """Whether recordings can be read here, asked at most every 30 seconds."""
    global _speech
    at, found = _speech
    if not at or time.monotonic() - at > 30:
        found = isinstance(get_backend(), LocalStorageBackend) and await asyncio.to_thread(speech_available)
        _speech = (time.monotonic(), found)
    return found


async def _on(store: RepositoryManager) -> Dict[str, Any]:
    found = await demo.settings(store)
    if not found["on"] or await demo._redis() is None:
        return {}
    return found


@demo_router.get("")
async def get_demo(store: RepositoryManager = Depends(get_store)):
    """What the homepage needs to draw the box. {"on": false} and nothing else
    when an admin has not turned it on."""
    found = await _on(store)
    if not found:
        return {"on": False}
    hears = await _hears()
    return {
        "on": True,
        "extensions": [e for e, k in demo.KINDS.items() if hears or k not in ("recording", "video")],
        "max_mb": demo.MAX_MB,
        "youtube": hears,
        "links": await demo.recent(store) if found["show_links"] else [],
    }


def _full(exc: demo.Full) -> HTTPException:
    minutes = max(1, -(-exc.wait // 60))
    reason = "You have reached the limit for now." if exc.mine else "Others are trying this right now."
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS, headers={"Retry-After": str(exc.wait)},
        detail={"message": f"{reason} Try again in {minutes} min.", "minutes": minutes, "mine": exc.mine})


async def _ready(request: Request, store: RepositoryManager) -> str:
    if not await _on(store):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return demo.visitor_of(request.client.host if request.client else None, request.headers)


@demo_router.post("/file", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("60/minute")
async def add_file(request: Request, store: RepositoryManager = Depends(get_store)):
    """One file, as the request's body, its name in X-File-Name (URL-encoded).

    Not a form: a form is read in full before any of this code runs, so a
    visitor over the limit could still make the server take 200 MB each time.
    """
    visitor = await _ready(request, store)
    name = unquote(request.headers.get("x-file-name", "")).replace("\\", "/").rsplit("/", 1)[-1].strip()[:200]
    kind = demo.KINDS.get(name.rsplit(".", 1)[-1].lower()) if "." in name else None
    if kind is None or (kind in ("recording", "video") and not await _hears()):
        raise HTTPException(status_code=415, detail="That kind of file cannot be read here.")
    limit = demo.MAX_MB[kind] * 1024 * 1024
    try:
        size = int(request.headers.get("content-length", ""))
    except ValueError:
        raise HTTPException(status_code=411, detail="The file's size is missing.")
    too_big = HTTPException(status_code=413, detail=f"That file is too large. The limit here is {demo.MAX_MB[kind]} MB.")
    if size > limit:
        raise too_big
    if size == 0:
        raise HTTPException(status_code=400, detail="That file is empty.")
    try:
        slots = await demo.take_slots(kind, visitor)
    except demo.Full as exc:
        raise _full(exc)
    job_id = demo.new_id()
    path = demo.object_path(job_id, name)
    try:
        await demo.expect({"id": job_id, "kind": kind, "name": name, "path": path, "slots": slots})
        with tempfile.TemporaryFile() as held:
            got = 0
            async for chunk in request.stream():
                got += len(chunk)
                if got > limit:
                    raise too_big
                held.write(chunk)
            held.seek(0)
            await asyncio.to_thread(get_backend().save_stream, path, held, content_type_for(path))
        await demo.queue(job_id)
    except BaseException:  # a visitor who closes the page mid-upload cancels this
        await demo.drop(job_id, slots)
        await asyncio.to_thread(get_backend().delete, path)
        raise
    return {"id": job_id}


@demo_router.post("/link", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("60/minute")
async def add_link(request: Request, body: Dict[str, Any] = Body(...), store: RepositoryManager = Depends(get_store)):
    visitor = await _ready(request, store)
    url = body.get("url")
    if not isinstance(url, str) or len(url) > 2000:
        raise HTTPException(status_code=400, detail="Paste a full link that starts with http:// or https://")
    url = url.strip()
    try:
        kind = {"youtube": "video", "web": "page"}[kind_of(url)]
    except LinkRefused as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if kind == "video" and not await _hears():
        raise HTTPException(status_code=415, detail="Videos cannot be read here.")
    try:
        slots = await demo.take_slots(kind, visitor)
    except demo.Full as exc:
        raise _full(exc)
    job_id = demo.new_id()
    await demo.expect({"id": job_id, "kind": kind, "name": url, "url": url, "slots": slots})
    await demo.queue(job_id)
    return {"id": job_id}


@demo_router.get("/results/{job_id}")
async def get_result(job_id: str):
    found = await demo.result(job_id)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This summary is gone. Add the file again.")
    return found


async def _admin(ctx: Context) -> None:
    if not await ctx.is_install_admin():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only an owner or admin can change the homepage demo.")


@demo_router.get("/settings")
async def get_settings(ctx: Context = signed_in):
    await _admin(ctx)
    return {"schema": demo.SCHEMA, "values": await demo.settings(ctx.store), "available": await demo._redis() is not None,
            "links": [{k: l[k] for k in ("id", "title", "url", "at")} for l in await demo.recent(ctx.store)]}


@demo_router.put("/settings")
async def put_settings(values: Dict[str, Any] = Body(...), ctx: Context = signed_in):
    await _admin(ctx)
    if list(Draft202012Validator(_CHECK).iter_errors(values)):
        raise HTTPException(status_code=422, detail="Check the settings.")
    await stored.put(ctx, demo.SETTING_ADDON, "demo", {**demo.DEFAULTS, **values})
    return {"values": await demo.settings(ctx.store)}


@demo_router.delete("/links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_link(link_id: str, ctx: Context = signed_in):
    await _admin(ctx)
    await demo.forget_link(ctx.store, link_id)
