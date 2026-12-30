"""Pages: an add-on's own screens, listed beside the tools and shown in the app.

Approved by Osas, 2026-12-13. Until then a page opened at its own address, in
its own tab, and did not know which workspace the person was in.

    addon.page("expenses", "review", title="Review expenses", file="review.html")

The file is one of those addon.static serves. The app shows it in a frame and
puts the workspace and the language in its address, where the browser helper
(/addon.js, frontend/public/addon.js) reads them.

Every other address of Syntext refuses to be framed, by anyone (api/app.py). A
declared page may be framed by Syntext itself and nobody else. The frame is not
a sandbox: the page is trusted code on Syntext's own address, like the rest of
its add-on.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from api.addon.context import DEVICE_KINDS, READ, Context, check_name, need
from api.core.permissions import Capability

logger = logging.getLogger(__name__)

_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*(/[A-Za-z0-9][A-Za-z0-9_.-]*)*\.html$")


@dataclass
class PageSpec:
    addon: str
    name: str
    title: str
    file: str
    needs: Capability
    devices: tuple
    translations: Dict[str, Any]
    group: str
    served: bool = False  # addon.static has the file

    @property
    def url(self) -> str:
        return f"/addons/{self.addon}/static/{self.file}"


_pages: Dict[str, PageSpec] = {}


def page(addon: str, name: str, *, title: str, file: str, needs: str = "read",
         devices: Sequence[str] = DEVICE_KINDS, translations: Optional[Dict[str, Any]] = None,
         group: str = "create") -> None:
    """List one of the add-on's own pages beside the tools, shown inside the app."""
    from api.addon import tools

    where = f"Page {addon}.{name}"
    check_name(addon)
    check_name(name)
    if not title or len(title) > 60:
        raise ValueError(f"{where}: title must be 1 to 60 characters")
    if not isinstance(file, str) or not _FILE.match(file):
        raise ValueError(f"{where}: file is an .html file in the static folder, like \"page.html\"")
    if not devices or set(devices) - set(DEVICE_KINDS):
        raise ValueError(f"{where}: devices must be from {DEVICE_KINDS}")
    if group not in tools.GROUPS:
        raise ValueError(f"{where}: group must be one of {tools.GROUPS}")
    key = f"{addon}.{name}"
    if key in tools.declared():
        raise ValueError(f"{where}: a tool already has this name")
    _pages[key] = PageSpec(addon, name, title, file, need(needs), tuple(devices), translations or {}, group)


def declared() -> List[str]:
    return sorted(_pages)


def serve(addon: str, folder: str) -> None:
    """addon.static calls this: the pages whose files it serves can be opened."""
    for spec in _pages.values():
        if spec.addon == addon:
            if not os.path.isfile(os.path.join(folder, spec.file)):
                raise ValueError(f"Page {spec.addon}.{spec.name}: no file {spec.file} in {folder}")
            spec.served = True


def report_unserved() -> List[str]:
    """Say in the log which pages nobody will see. Called once every add-on has loaded."""
    names = [f"{s.addon}.{s.name}" for s in _pages.values() if not s.served]
    for name in names:
        logger.error("Page %s is not shown, because its add-on did not call addon.static", name)
    return names


def may_be_framed(path: str) -> bool:
    """Whether Syntext may show this address in a frame: a declared page's file, exactly."""
    return any(spec.served and spec.url == path for spec in _pages.values())


async def available(ctx: Context, workspace_id: int) -> List[Dict[str, Any]]:
    """The pages this person may open in the workspace, on the device they are holding."""
    await ctx.require(READ, workspace_id)
    out = []
    for key in sorted(_pages):
        spec = _pages[key]
        shows = ctx.device.kind not in DEVICE_KINDS or ctx.device.kind in spec.devices
        if spec.served and shows and await ctx.can(spec.needs, workspace_id):
            out.append({"addon": spec.addon, "name": spec.name, "title": spec.title, "url": spec.url,
                        "translations": spec.translations, "group": spec.group})
    return out


__all__ = ["available", "declared", "may_be_framed", "page", "report_unserved", "serve"]
