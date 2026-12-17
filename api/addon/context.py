"""Who is calling, from which device, and what they may do (the add-on toolbox).

The device part is the first piece of the device module (one of Syntext's five
modules, see api/language/__init__.py). Until 2026-12-12 the server never knew
whether a person was on a phone or a computer. The app now says so on every
request in the X-Syntext-Device header (frontend/src/api.ts); a request without
it, such as an add-on page's own fetch, falls back to the browser's user agent.
Syntext's own features can read it the same way.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.staticfiles import StaticFiles

from api.core.auth import authenticate_user, get_store
from api.core.permissions import Capability, assert_workspace_capability, can

READ = Capability.READ
UPLOAD = Capability.UPLOAD_DOCUMENT
DELETE = Capability.DELETE_DOCUMENT
EDIT_WORKSPACE = Capability.EDIT_WORKSPACE

# What an add-on says a person needs, in words (contract 2). The words, not
# Syntext's internal capability names, are the contract: those may be renamed.
NEEDS = {"read": READ, "upload": UPLOAD, "delete": DELETE, "edit": EDIT_WORKSPACE}


def need(value: Any) -> Capability:
    """A `needs` word as the capability it stands for."""
    if isinstance(value, Capability) and value in NEEDS.values():
        return value
    if value in NEEDS:
        return NEEDS[value]
    raise ValueError(f"needs={value!r}: use one of {', '.join(map(repr, NEEDS))}")

DEVICE_HEADER = "x-syntext-device"
DEVICE_KINDS = ("phone", "tablet", "desktop")

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def check_name(name: str) -> str:
    """An add-on name as used in addresses and settings: lowercase, short."""
    if not isinstance(name, str) or not _NAME.match(name):
        raise ValueError(
            f"Add-on name {name!r} must be lowercase letters, digits and _, "
            "starting with a letter, at most 40 characters"
        )
    return name


@dataclass(frozen=True)
class Device:
    """What the person is holding.

    kind       "phone", "tablet", "desktop", or "unknown"
    installed  True in the installed app, False in a browser tab
    width      the screen's width in CSS pixels, when the app said
    """
    kind: str = "unknown"
    installed: bool = False
    width: Optional[int] = None

    @property
    def small_screen(self) -> bool:
        return self.kind == "phone"


def _from_user_agent(agent: str) -> str:
    if not agent:
        return "unknown"
    if re.search(r"iPad|Tablet|Android(?!.*Mobile)", agent):
        return "tablet"
    if re.search(r"Mobi|iPhone|iPod|Android", agent):
        return "phone"
    return "desktop"


def read_device(request: Request) -> Device:
    """The device a request came from. Never raises: a bad header reads as unknown."""
    fields = {}
    for part in (request.headers.get(DEVICE_HEADER) or "")[:200].split(";"):
        key, _, value = part.partition("=")
        fields[key.strip().lower()] = value.strip().lower()
    kind = fields.get("kind")
    if kind not in DEVICE_KINDS:
        kind = _from_user_agent(request.headers.get("user-agent", ""))
    width = fields.get("width", "")
    return Device(
        kind=kind,
        installed=fields.get("installed") == "1",
        width=int(width) if width.isdigit() and 0 < int(width) < 20000 else None,
    )


@dataclass
class Context:
    """The person calling an add-on route.

    user_id    their Syntext user id
    language   the language they chose for answers, or None to match each question
    device     the Device they are on
    """
    user_id: int
    language: Optional[str]
    device: Device
    store: Any = field(repr=False, compare=False)

    async def can(self, needs: Any, workspace_id: int) -> bool:
        """Whether this person may do `needs` ("read", "upload", "delete",
        "edit") in the workspace, right now."""
        role = await self.store.workspace_repo.get_user_role_in_workspace(int(workspace_id), self.user_id)
        return can(role, need(needs))

    async def require(self, needs: Any, workspace_id: int) -> None:
        """Refuse (403, in Syntext's own words) unless this person may, right now."""
        await assert_workspace_capability(self.store, self.user_id, int(workspace_id), need(needs))

    async def is_install_admin(self) -> bool:
        """Whether this person runs the install: an owner or admin of its company."""
        home = (await self.store.org_repo.get_instance_settings()).get("home_organization_id")
        if not home:
            return False
        return await self.store.org_repo.get_role(home, self.user_id) in ("owner", "admin")


async def _context(
    request: Request,
    user=Depends(authenticate_user),
    store=Depends(get_store),
) -> Context:
    user_id = int(user["user_id"])
    return Context(
        user_id=user_id,
        language=await store.user_repo.get_answer_language(user_id),
        device=read_device(request),
        store=store,
    )


signed_in = Depends(_context)


def router(name: str) -> APIRouter:
    """An APIRouter for the add-on's own addresses, under /addons/<name>/api,
    locked to signed-in people.

    Contract 1 had public=True, which opened every route on the router and
    asked the add-on to limit callers itself. Nothing used it, and an open
    door on a self-hosted server is not a default to offer: taken out in
    contract 2, 2026-12-17. An add-on that truly needs a public address
    writes its own FastAPI route and owns what that means.
    """
    check_name(name)
    return APIRouter(prefix=f"/addons/{name}/api", dependencies=[signed_in], tags=[f"add-on: {name}"])


def static(app: Any, name: str, folder: str) -> None:
    """Serve the add-on's files (scripts, styles, pictures) at /addons/<name>/static."""
    from api.addon import pages

    check_name(name)
    if not os.path.isdir(folder):
        raise ValueError(f"Add-on {name}: no folder at {folder}")
    pages.serve(name, folder)
    app.mount(f"/addons/{name}/static", StaticFiles(directory=folder), name=f"addon-{name}-static")


def not_found(what: str = "document") -> HTTPException:
    # The same answer for "does not exist" and "not yours", so an add-on route
    # cannot be used to learn which ids exist in other workspaces.
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No such {what}")
