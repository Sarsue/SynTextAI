"""Add-ons: code an install adds without changing Syntext itself.

An add-on is a Python package in the add-ons folder (/app/addons, or
SYNTEXT_ADDONS_DIR). The compose file mounts ./addons there, read only, and
the folder is empty unless the install's owner put something in it.

Why this exists (Osas, 2026-12-11): syntextai.com takes Bitcoin gifts for the
open source and lists supporters. That belongs to the site, not to the
product, so it lives in a private add-on and never ships to anyone else.

An add-on package provides:

    addon.json, its label, read before any of its code runs:
        {"name": "supporters",      the folder's own name
         "version": "1.0.0",        the add-on's version
         "contract": 1,             the add-on contract it was built for
         "description": "...",      one plain line
         "requires": ["ffmpeg"]}    optional: software the server must have
        No label, a bad label, or a contract this Syntext does not support:
        the add-on is refused with a log line saying why, and none of its code
        runs. Reading the label first matters because importing a package runs
        it; an add-on built for another contract must not half-work.

    def register(app) -> None
        Adds its routes, startup work and static files to the FastAPI app.
        Called before the app's own catch-all static mount, so its paths win.

    HOME_ASSETS = [{"script": "/addons/x/home.js", "style": "/addons/x/home.css"}]
        Optional. The home page loads these and gives them the empty
        <div id="home-addons"> to fill.

An add-on that fails to load is logged and skipped. It never stops the app.

Add-ons are trusted code. Once loaded, an add-on can reach everything the app
can: every document, user and setting. Nothing here contains it. Only install
add-ons you wrote or trust as much as Syntext itself (docs/DEVELOPERS.md).
"""
from __future__ import annotations

import importlib
import json
import logging
import re
import os
import sys
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

DEFAULT_DIR = "/app/addons"

# The add-on contract versions this Syntext supports. Version 1: trusted
# add-ons, approved 2026-12-11.
CONTRACT_VERSIONS = (1,)

_VERSION = re.compile(r"^\d+\.\d+\.\d+$")

_home_assets: List[Dict[str, str]] = []
_installed: List[Dict[str, Any]] = []


class LabelError(ValueError):
    """An add-on's addon.json is missing or wrong; the message says how."""


def read_label(folder: str, name: str) -> Dict[str, Any]:
    """The add-on's label, checked. Raises LabelError saying what is wrong."""
    path = os.path.join(folder, name, "addon.json")
    try:
        with open(path, encoding="utf-8") as fh:
            label = json.load(fh)
    except FileNotFoundError:
        raise LabelError("it has no addon.json")
    except (OSError, ValueError) as exc:
        raise LabelError(f"its addon.json cannot be read ({exc})")
    if not isinstance(label, dict):
        raise LabelError("its addon.json is not an object")
    if label.get("name") != name:
        raise LabelError(f"addon.json names it {label.get('name')!r}, but its folder is {name!r}")
    if not isinstance(label.get("version"), str) or not _VERSION.match(label["version"]):
        raise LabelError("addon.json needs a version like \"1.0.0\"")
    contract = label.get("contract")
    if isinstance(contract, bool) or not isinstance(contract, int):
        raise LabelError("addon.json needs a contract number, like 1")
    if contract not in CONTRACT_VERSIONS:
        supported = ", ".join(str(v) for v in CONTRACT_VERSIONS)
        raise LabelError(f"it was built for add-on contract {contract}; this Syntext supports {supported}")
    if not isinstance(label.get("description"), str) or not label["description"].strip():
        raise LabelError("addon.json needs a one-line description")
    requires = label.get("requires", [])
    if not isinstance(requires, list) or not all(isinstance(r, str) for r in requires):
        raise LabelError("addon.json requires must be a list of names")
    return {"name": name, "version": label["version"], "contract": contract,
            "description": label["description"].strip(), "requires": requires}


def addons_dir() -> str:
    return os.getenv("SYNTEXT_ADDONS_DIR", DEFAULT_DIR)


def _import_all():
    """Import every add-on with a good label. Yields (name, module, label)."""
    folder = addons_dir()
    if not os.path.isdir(folder):
        return
    if folder not in sys.path:
        sys.path.insert(0, folder)
    for name in sorted(os.listdir(folder)):
        if name.startswith((".", "_")) or not os.path.isfile(os.path.join(folder, name, "__init__.py")):
            continue
        try:
            label = read_label(folder, name)
        except LabelError as exc:
            logger.error("Add-on %s refused: %s", name, exc)
            continue
        try:
            module = importlib.import_module(name)
        except Exception:
            logger.exception("Add-on %s failed to load; skipped", name)
            continue
        yield name, module, label


def load(app: Any) -> List[str]:
    """Register every add-on package in the folder. Returns the names loaded."""
    loaded = []
    for name, module, label in _import_all():
        try:
            module.register(app)
        except Exception:
            logger.exception("Add-on %s failed to load; skipped", name)
            continue
        for asset in getattr(module, "HOME_ASSETS", []) or []:
            if isinstance(asset, dict):
                _home_assets.append({k: str(v) for k, v in asset.items() if k in ("script", "style")})
        from api.addon import pages  # here, because the toolbox needs the app's modules

        for page in pages.unserved(name):
            logger.error("Add-on %s: page %s is not shown, because addon.static was not called", name, page)
        loaded.append(name)
        _installed.append(label)
        logger.info("Add-on loaded: %s %s (contract %s)", name, label["version"], label["contract"])
    return loaded


def load_for_worker() -> List[str]:
    """Import every add-on for the worker, so its jobs and event handlers exist.

    The worker serves no web pages, so register(app) is not called; importing
    is what declares jobs (@addon.job) and handlers. Same label check, same
    rule that a broken add-on is skipped and never stops the worker.
    """
    loaded = []
    for name, module, label in _import_all():
        loaded.append(name)
        logger.info("Add-on loaded in worker: %s %s (contract %s)", name, label["version"], label["contract"])
    return loaded


def home_assets() -> List[Dict[str, str]]:
    return list(_home_assets)


def installed() -> List[Dict[str, Any]]:
    """The labels of the add-ons that loaded, for the owner's view later."""
    return [dict(label) for label in _installed]
