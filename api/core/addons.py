"""Add-ons: code an install adds without changing Syntext itself.

An add-on is a Python package in the add-ons folder (/app/addons, or
SYNTEXT_ADDONS_DIR). The compose file mounts ./addons there, read only, and
the folder is empty unless the install's owner put something in it.

Why this exists (Osas, 2026-12-11): syntextai.com takes Bitcoin gifts for the
open source and lists supporters. That belongs to the site, not to the
product, so it lives in a private add-on and never ships to anyone else.

An add-on package provides:

    def register(app) -> None
        Adds its routes, startup work and static files to the FastAPI app.
        Called before the app's own catch-all static mount, so its paths win.

    HOME_ASSETS = [{"script": "/addons/x/home.js", "style": "/addons/x/home.css"}]
        Optional. The home page loads these and gives them the empty
        <div id="home-addons"> to fill.

An add-on that fails to load is logged and skipped. It never stops the app.
"""
from __future__ import annotations

import importlib
import logging
import os
import sys
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

DEFAULT_DIR = "/app/addons"

_home_assets: List[Dict[str, str]] = []


def addons_dir() -> str:
    return os.getenv("SYNTEXT_ADDONS_DIR", DEFAULT_DIR)


def load(app: Any) -> List[str]:
    """Register every add-on package in the folder. Returns the names loaded."""
    folder = addons_dir()
    if not os.path.isdir(folder):
        return []
    if folder not in sys.path:
        sys.path.insert(0, folder)
    loaded = []
    for name in sorted(os.listdir(folder)):
        if name.startswith((".", "_")) or not os.path.isfile(os.path.join(folder, name, "__init__.py")):
            continue
        try:
            module = importlib.import_module(name)
            module.register(app)
        except Exception:
            logger.exception("Add-on %s failed to load; skipped", name)
            continue
        for asset in getattr(module, "HOME_ASSETS", []) or []:
            if isinstance(asset, dict):
                _home_assets.append({k: str(v) for k, v in asset.items() if k in ("script", "style")})
        loaded.append(name)
        logger.info("Add-on loaded: %s", name)
    return loaded


def home_assets() -> List[Dict[str, str]]:
    return list(_home_assets)
