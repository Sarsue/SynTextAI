"""A watched folder: the files in one folder on this computer, kept in a workspace.

Osas, 2026-12-17, on connectors: "we can just monitor the one drive". OneDrive,
Dropbox, Google Drive for desktop and iCloud all keep an ordinary folder on the
computer, so watching that folder brings in a company's files with no app to
register with Microsoft or Google, no sign-in to keep alive and no public
address. It is the connector that suits an install on one computer.

HOW IT IS SET UP. `.env` names the folder (WATCH_FOLDER), and
docker-compose.selfhost.yml mounts it read-only at /app/watched in the worker
only, so Syntext can never change or delete anything in it. An owner or admin
then picks the workspace in Settings > Watched folder; the documents are added
as that person, and only while they may still add documents there.

WHAT A CHECK DOES, once a minute, in the worker:
- A new file is added. A file changed in the last 30 seconds waits, since it
  may still be saving; so do hidden files and Office's "~$" lock files.
- A changed file is read again. The old version keeps answering until the new
  one is ready, and stays if the new one cannot be read.
- A removed file is removed from the workspace. Not when the folder is missing
  or empty, or when more than half of it vanished at once: that is a drive
  that did not mount or a sync that went wrong, not somebody tidying up. The
  check stops and Settings says why.
- A document someone deleted in Syntext stays deleted until the file changes.

Two files with one name in different subfolders would break the one name per
workspace rule, so the second is called "<subfolder> - <name>".

What it keeps, in addon_settings under "syntext": `watch` (the workspace and
who chose it), `watch_files` (each file's size, time and document), and
`watch_status` (what Settings shows). Its messages are fixed sentences, so the
interface can translate them (frontend/src/components/WatchPanel.tsx). Nothing about it is in the files table, so
a watched document is an ordinary document in every other way.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

ROOT = os.getenv("WATCH_DIR", "/app/watched")
EVERY_S = 60
SETTLE_S = 30
MAX_MB = 100                    # the upload limit; the message below says it
MAX_SKIPPED_SHOWN = 20
OWNER = "syntext"
CONFIG, FILES, STATUS = "watch", "watch_files", "watch_status"
LOCK = "syntext.watch"

PROCESSED = "processed"
FAILED = ("failed",)


# --- What is kept --------------------------------------------------------------------------------------------------

async def _get(store: Any, key: str) -> Any:
    from sqlalchemy import text

    async with store.file_repo.get_async_session() as session:
        row = (await session.execute(
            text("SELECT value FROM addon_settings WHERE addon = :a AND key = :k AND workspace_id IS NULL"),
            {"a": OWNER, "k": key})).first()
    return row[0] if row else None


async def _put(store: Any, key: str, value: Any) -> None:
    from sqlalchemy import text

    where = {"a": OWNER, "k": key}
    async with store.file_repo.get_async_session() as session:
        async with session.begin():
            await session.execute(
                text("DELETE FROM addon_settings WHERE addon = :a AND key = :k AND workspace_id IS NULL"), where)
            if value is not None:
                await session.execute(
                    text("INSERT INTO addon_settings (addon, workspace_id, key, value) "
                         "VALUES (:a, NULL, :k, CAST(:v AS JSONB))"), {**where, "v": json.dumps(value)})


async def config(store: Any) -> Optional[Dict[str, int]]:
    found = await _get(store, CONFIG)
    return found if isinstance(found, dict) and found.get("workspace_id") else None


async def choose(store: Any, workspace_id: Optional[int], user_id: int) -> None:
    """Send the folder to this workspace, as this person; None stops watching.

    Documents already added stay where they are. A new workspace starts afresh."""
    await _put(store, CONFIG, {"workspace_id": int(workspace_id), "user_id": int(user_id)}
               if workspace_id else None)
    await _put(store, FILES, None)
    await _put(store, STATUS, None)


async def status(store: Any) -> Dict[str, Any]:
    found = await _get(store, STATUS)
    return found if isinstance(found, dict) else {}


# --- The folder ----------------------------------------------------------------------------------------------------

def readable(name: str) -> bool:
    from api.ingestion import SUPPORTED_EXTENSIONS

    if name.startswith((".", "~$")) or name.endswith((".tmp", ".partial", ".crdownload")):
        return False
    return os.path.splitext(name)[1].lower().lstrip(".") in SUPPORTED_EXTENSIONS


def listing(root: str = ROOT) -> Dict[str, Tuple[int, int]]:
    """Every readable file under root: its path from root, size and change time."""
    found: Dict[str, Tuple[int, int]] = {}
    for here, folders, names in os.walk(root):
        folders[:] = sorted(f for f in folders if not f.startswith("."))
        for name in names:
            if not readable(name):
                continue
            path = os.path.join(here, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            found[os.path.relpath(path, root).replace(os.sep, "/")] = (int(st.st_size), int(st.st_mtime_ns))
    return found


def _read(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --- Documents -----------------------------------------------------------------------------------------------------

async def _delete(store: Any, file_id: Optional[int]) -> None:
    """Remove one document the way the delete button does."""
    from api.core import query_cache
    from api.core.utils import delete_document, object_path_from_url

    if not file_id:
        return
    found = await store.file_repo.get_file_by_id(int(file_id))
    if not found:
        return
    url = found.get("file_url")
    if url and object_path_from_url(url):
        await asyncio.to_thread(delete_document, url)
    await store.file_repo.delete_file_entry(int(file_id))
    await query_cache.bump_document_version(found.get("workspace_id"))


async def _name(store: Any, workspace_id: int, path: str, own: Optional[str]) -> Optional[str]:
    """The document's name: the file's, or "<subfolder> - <name>" if that is taken."""
    parts = path.split("/")
    for name in (parts[-1], " - ".join(parts[-2:]) if len(parts) > 1 else None):
        if name and (name == own or not await store.file_repo.file_name_exists_in_workspace(workspace_id, name)):
            return name
    return None


# --- One check -----------------------------------------------------------------------------------------------------

async def check(store: Any, root: str = ROOT, now: Optional[float] = None) -> Dict[str, Any]:
    """Bring the workspace in line with the folder once. Returns what Settings shows."""
    from api.core.permissions import Capability, assert_workspace_capability
    from api.core.utils import add_document_bytes
    from api.ingestion.media import is_media, speech_available

    chosen = await config(store)
    if not chosen:
        return {}
    workspace_id, user_id = int(chosen["workspace_id"]), int(chosen["user_id"])
    now = time.time() if now is None else now
    report: Dict[str, Any] = {"checked_at": _now(), "workspace_id": workspace_id, "found": False,
                              "files": 0, "added": 0, "updated": 0, "removed": 0, "waiting": 0,
                              "skipped": [], "warning": None}
    kept = await _get(store, FILES)
    kept = kept if isinstance(kept, dict) and kept.get("workspace_id") == workspace_id else {}
    files: Dict[str, Dict[str, Any]] = dict(kept.get("files") or {})

    def finish() -> Dict[str, Any]:
        report["skipped"] = report["skipped"][:MAX_SKIPPED_SHOWN]
        return report

    try:
        await assert_workspace_capability(store, user_id, workspace_id, Capability.UPLOAD_DOCUMENT)
    except Exception:
        report["warning"] = ("The person who chose this workspace can no longer add documents to it. "
                             "Choose the workspace again.")
        return finish()

    present = await asyncio.to_thread(listing, root) if os.path.isdir(root) else {}
    report["found"] = os.path.isdir(root) and bool(present or os.listdir(root))
    report["files"] = len(present)
    if not present:
        if files:
            report["warning"] = ("The folder is empty or missing, so nothing was removed. "
                                 "Check that WATCH_FOLDER still points to it.")
        return finish()

    # Replacements started by an earlier check: keep the old version until the
    # new one answers, and keep it for good if the new one cannot be read.
    for path, entry in files.items():
        old = entry.get("old")
        if not old:
            continue
        new = await store.file_repo.get_file_by_id(int(entry["id"])) if entry.get("id") else None
        state = (new or {}).get("processing_status")
        if new is None or state in FAILED:
            await _delete(store, entry.get("id"))
            entry["id"], entry["old"] = old, None
            report["skipped"].append({"name": path, "why": "The new version could not be read; the old one stays."})
        elif state == PROCESSED:
            await _delete(store, old)
            entry["old"] = None

    gone = [p for p in files if p not in present]
    if gone and len(files) >= 4 and len(gone) * 2 > len(files):
        report["warning"] = ("Many files disappeared at once, so nothing was removed. "
                             "If you meant it, choose the workspace again to start afresh.")
    else:
        for path in gone:
            entry = files.pop(path)
            await _delete(store, entry.get("old"))
            if entry.get("id"):
                await _delete(store, entry.get("id"))
                report["removed"] += 1

    hears: Optional[bool] = None
    for path, (size, mtime) in sorted(present.items()):
        entry = files.get(path)
        if entry and entry.get("size") == size and entry.get("mtime") == mtime:
            continue
        if entry and entry.get("old"):
            continue                    # still reading the last change
        if now - mtime / 1e9 < SETTLE_S:
            report["waiting"] += 1
            continue
        media = is_media(path)
        if media:
            hears = await asyncio.to_thread(speech_available) if hears is None else hears
        why = None
        if size == 0:
            why = "It is empty."
        elif media and not hears:
            why = "Recordings need the speech service, which is off."
        elif not media and size > MAX_MB * 1024 * 1024:
            why = "It is over 100 MB."
        own = None
        if entry and entry.get("id"):
            own = ((await store.file_repo.get_file_by_id(int(entry["id"]))) or {}).get("file_name")
        name = None if why else await _name(store, workspace_id, path, own)
        if not why and not name:
            why = "Another document in the workspace has this name."
        data = None
        if not why:
            try:
                data = await asyncio.to_thread(_read, os.path.join(root, path))
            except OSError:
                why = "It could not be opened. If it is only in the cloud, make it available on this computer."
        if why:
            report["skipped"].append({"name": path, "why": why})
            files[path] = {**(entry or {}), "size": size, "mtime": mtime}     # not again until it changes
            continue
        new_id = await add_document_bytes(store, user_id=user_id, workspace_id=workspace_id,
                                          filename=name, data=data)
        if not new_id:
            report["skipped"].append({"name": path, "why": "It could not be stored. It will be tried again."})
            continue
        if entry and entry.get("id") and await store.file_repo.get_file_by_id(int(entry["id"])):
            files[path] = {"id": new_id, "size": size, "mtime": mtime, "old": entry["id"]}
            report["updated"] += 1
        else:
            files[path] = {"id": new_id, "size": size, "mtime": mtime}
            report["added"] += 1

    await _put(store, FILES, {"workspace_id": workspace_id, "files": files})
    return finish()


async def serve(store: Any, stop: asyncio.Event) -> None:
    """Check the folder every minute while the worker runs. One worker at a time."""
    from sqlalchemy import text

    while not stop.is_set():
        try:
            if await config(store):
                async with store.file_repo.get_async_session() as session:
                    async with session.begin():
                        mine = (await session.execute(
                            text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"), {"k": LOCK})).scalar()
                        if mine:
                            report = await check(store)
                            if report:
                                await _put(store, STATUS, report)
                                if report["added"] or report["updated"] or report["removed"] or report["warning"]:
                                    logger.info({"event": "watch.checked", **{k: report[k] for k in (
                                        "files", "added", "updated", "removed", "warning")}})
        except Exception:
            logger.exception("Watched folder check failed; trying again in a minute")
        try:
            await asyncio.wait_for(stop.wait(), timeout=EVERY_S)
        except asyncio.TimeoutError:
            pass
