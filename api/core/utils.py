import gzip
import os
import asyncio
import re
import logging
from fastapi import UploadFile
import json
from typing import Dict, List, Any, Optional, Tuple
from datetime import timedelta
from urllib.parse import urlparse, unquote, quote

from .storage_backends import get_backend, content_type_for, SIGNED_URL_TTL



logger = logging.getLogger(__name__)


# Uploaded documents are private. The canonical URL below is the stable identity
# stored in files.file_url and baked into the citations of saved answers; it is
# deliberately NOT fetchable, and it names no real host. Access always goes
# through a short-lived signed URL minted per request by the active storage
# backend, after the caller's workspace access has been checked.
#
# The host below never resolves and is never contacted. It only has to be a
# well-formed https URL (so the frontend parses the citation and renders it as a
# link), carry the object path (so object_path_from_url can recover it), and be
# listed in ALLOWED_LINK_HOSTS (so the answer composer leaves our own citations
# clickable). .internal is reserved for exactly this kind of private name, so it
# can never collide with a real site. When a citation is clicked the frontend
# swaps in a freshly signed URL before anything is fetched.
DOCUMENT_URL_HOST = 'https://documents.syntext.internal'


def sanitize_extracted_text(text: Optional[str]) -> str:
    """Strip bytes Postgres will not store from extracted document text.

    PDF text extraction happily returns NUL bytes, which a Postgres text column
    rejects outright: "invalid byte sequence for encoding UTF8: 0x00". The
    insert fails, the whole ingestion transaction rolls back, and a document
    that extracted perfectly well is marked failed with nothing in the UI to say
    why.

    Other C0 control characters are dropped for the same reason they are
    useless here: they are not content, they survive into chunks, and they end
    up in the text an answer is grounded in. Tab, newline and carriage return
    are kept because they carry layout.
    """
    if not text:
        return ""
    return "".join(
        ch for ch in text
        if ch in ("\t", "\n", "\r") or ord(ch) >= 32
    )


def canonical_document_url(object_path: str) -> str:
    """Stable, unauthenticated-but-unreadable identity for a stored object.

    The path is percent-encoded. It was interpolated raw, so a document called
    "Employee Handbook 2026.pdf" produced a URL with literal spaces in it, and a
    citation to it is written into the answer as markdown. A space inside
    [text](url) ends the URL, so the link truncated at the first word and landed
    nowhere. Customer file names have spaces in them constantly; this was not an
    edge case, it was most of them.

    safe="/" keeps the path separators readable and encodes everything else,
    including the space, the hash and the question mark that would otherwise be
    read as a fragment or a query.
    """
    return f"{DOCUMENT_URL_HOST}/{quote(object_path, safe='/')}"


def object_path_from_url(file_url: str) -> Optional[str]:
    """Recover the backend-relative object path from a stored file_url.

    One shape, the one canonical_document_url writes.

    Unquoted on the way back because the path is percent-encoded going out, and
    the object's real name in storage is the decoded one.
    """
    if not file_url:
        return None
    prefix = f"{DOCUMENT_URL_HOST}/"
    if file_url.startswith(prefix):
        return unquote(urlparse(file_url[len(prefix):]).path)
    return None


def generate_signed_url(file_url: str, ttl: timedelta = SIGNED_URL_TTL, download: bool = False) -> Optional[str]:
    """Mint a short-lived read URL for a stored object.

    The active backend decides what kind of URL that is: a presigned URL for
    S3, or a signature-carrying link to this app's /files/raw route for local
    storage. Either way it opens in the viewer's iframe without a login header
    and honours the #page=N citation anchor. With download, the browser saves
    the file under the name it was uploaded with instead.

    Returns None rather than raising: a file whose URL cannot be signed should
    surface as "can't open this" in the viewer, not a 500 on the whole request.
    """
    object_path = object_path_from_url(file_url)
    if not object_path:
        logger.warning("Cannot sign unrecognised file_url: %s", file_url)
        return None
    try:
        return get_backend().signed_url(object_path, ttl, download=download)
    except Exception as e:
        logger.error(f"Error signing URL for {object_path}: {e}")
        return None

def workspace_object_path(workspace_id: int, file_id: int, filename: str) -> str:
    """Where a document lives: under its workspace, keyed by its row.

    Storage used to be keyed by the uploader — {firebase_uid}/{filename} —
    while access, retrieval and citations were all keyed by workspace. That one
    mismatch is what made deleting a person delete documents belonging to a
    company they had merely joined, and what forced the worker to reverse the
    uploader's uid out of a URL just to fetch bytes it already had the id for.

    A document belongs to a workspace. Deleting a workspace is now deleting a
    prefix, and deleting a person touches no storage at all.

    The row id leads the filename because the workspace folder is shared. Keyed
    on name alone, two people uploading invoice.pdf into the same workspace
    would write the same object: the second overwrites the first's bytes, two
    rows point at one object, and deleting either takes the other's document
    with it. Under the old uploader-keyed layout that could only collide with
    yourself, which read as replacing your own file. It cannot collide now,
    because no two rows share an id.
    """
    return f"workspaces/{workspace_id}/{file_id}-{filename}"


async def store_document(file: UploadFile, workspace_id: int, file_id: int, filename: str):
    try:
        logger.debug(f"Storing file {filename} for workspace {workspace_id}...")
        object_path = workspace_object_path(workspace_id, file_id, filename)
        content_type = content_type_for(filename)

        # Streamed from the spooled upload to storage, never held whole: a
        # recording can be gigabytes (api/ingestion/media.py).
        await file.seek(0)
        await asyncio.to_thread(get_backend().save_stream, object_path, file.file, content_type)
        size = file.size if file.size is not None else -1

        # Deliberately NOT a public link. The URL below is a private identity;
        # reads go through generate_signed_url() after an access check.
        url = canonical_document_url(object_path)
        logger.info(f"Stored {filename} ({size} bytes, {content_type}) at {url}")
        return url

    except Exception as e:
        logger.error(f"Error storing {filename}: {e}", exc_info=True)
        return None

async def store_document_bytes(data: bytes, workspace_id: int, file_id: int, filename: str):
    """Store bytes we already hold, under the same layout an upload uses.

    Exists for the document processor and draft export, which have a document in
    memory rather than as an UploadFile. Deliberately the same object path, the
    same content type and the same "never public" rule as store_document, because
    a generated document must be indistinguishable from an uploaded one
    everywhere downstream.
    """
    try:
        object_path = workspace_object_path(workspace_id, file_id, filename)
        content_type = content_type_for(filename)
        await asyncio.to_thread(get_backend().save, object_path, data, content_type)
        url = canonical_document_url(object_path)
        logger.info(f"Stored {filename} ({len(data)} bytes) at {url}")
        return url
    except Exception as e:
        logger.error(f"Error storing {filename}: {e}", exc_info=True)
        return None


async def add_document_bytes(
    store,
    *,
    user_id: int,
    workspace_id: int,
    filename: str,
    data: bytes,
    language: Optional[str] = None,
) -> Optional[int]:
    """Add a document we hold in memory to a workspace, and queue it for reading.

    The same three steps an upload takes, in the same order: the files row
    first (its id makes the stored object unique), then the object, then the
    ingestion run. Shared by approving a draft and by the add-on toolbox, which
    each had or would have had their own copy; two copies of this drift, and a
    drifted one leaves documents that show in the list and never answer.

    Callers check permission, the duplicate-name rule and limits first. Returns
    the new file id, or None if it could not be stored (nothing is left behind).
    """
    file_id = await store.file_repo.add_file(
        user_id=user_id,
        file_name=filename,
        file_url="",
        file_size_bytes=len(data),
        workspace_id=workspace_id,
    )
    if not file_id:
        return None
    document_url = await store_document_bytes(data, workspace_id, file_id, filename)
    if not document_url or not await store.file_repo.set_file_url(file_id, document_url):
        # A file row with no stored object is a document that appears in the
        # list and can never be opened.
        if document_url:
            await asyncio.to_thread(delete_document, document_url)
        await store.file_repo.delete_file_entry(file_id)
        return None
    payload = {
        "file_id": int(file_id),
        "user_id": int(user_id),
        "workspace_id": int(workspace_id),
        "filename": filename,
        "file_url": document_url,
        "comprehension_level": "beginner",
        "file_size_bytes": len(data),
    }
    if language:
        payload["language"] = language
    await store.agent_run_repo.enqueue_run(
        run_type="ingest_file",
        agent_name="IngestionAgent",
        agent_version=None,
        payload=payload,
        user_id=int(user_id),
        workspace_id=int(workspace_id),
        file_id=int(file_id),
        priority=200,
    )
    return int(file_id)


def download_bytes(object_path: str):
    """Fetch an object by its backend-relative path.

    files.file_url carries the full path, which is why nothing had to be moved
    when storage was keyed by workspace.
    """
    if not object_path:
        return None
    try:
        data = get_backend().read(object_path)
        if data is None:
            logger.warning(f"Object {object_path} not found in storage")
            return None
        logger.info(f"Read {object_path} from storage")
        return data
    except Exception as e:
        logger.error(f"Error reading {object_path} from storage: {e}")
        return None


def download_document(file_url: str):
    """Fetch a document by its stored URL."""
    return download_bytes(object_path_from_url(file_url))

def delete_document(file_url: str):
    """Delete one document by its stored URL."""
    object_path = object_path_from_url(file_url)
    if not object_path:
        logger.warning(f"Cannot delete unrecognised file_url: {file_url}")
        return
    try:
        get_backend().delete(object_path)
        logger.info(f"Deleted {object_path} from storage")
    except Exception as e:
        logger.error(f"Error deleting {object_path} from storage: {e}")


# --- What a document owns besides itself ---------------------------------------
#
# Reading a document makes more objects beside it: a picture of each diagram
# page, and the saved reading. All of them carry the file's id in front, so
# "12-" in the workspace's folder is everything document 12 owns. Until
# 2026-12-23 deleting or moving a document touched only the upload itself, and
# its pictures stayed behind.

READING = "reading.json.gz"


def _owned_prefix(file_url: str, file_id: int) -> Optional[str]:
    folder, _, leaf = (object_path_from_url(file_url or "") or "").rpartition("/")
    return f"{folder}/{int(file_id)}-" if folder and leaf.startswith(f"{int(file_id)}-") else None


def _other_objects(file_url: str, file_id: int, figure_urls: List[str]) -> List[str]:
    """Everything a document owns except the upload. figure_urls adds pictures
    an earlier move left in another workspace's folder."""
    prefix = _owned_prefix(file_url, file_id)
    found = set(get_backend().list_prefix(prefix)) if prefix else set()
    found |= {path for path in map(object_path_from_url, figure_urls) if path}
    return sorted(found - {object_path_from_url(file_url or "")})


async def remove_document(store, record: Dict[str, Any]) -> bool:
    """Delete a document: the upload, everything made from it, and its row.

    The one way to delete one, so no caller can forget a part. Callers check
    permission first.
    """
    file_id, url = int(record["id"]), record.get("file_url") or ""
    figures = await store.file_repo.figure_urls(file_id)

    def objects() -> None:
        try:
            for path in _other_objects(url, file_id, figures):
                get_backend().delete(path)
        except Exception as e:
            logger.error(f"Could not remove everything document {file_id} owns: {e}")
        if object_path_from_url(url):
            delete_document(url)

    await asyncio.to_thread(objects)
    return await store.file_repo.delete_file_entry(file_id)


def move_document(file_url: str, file_id: int, figure_urls: List[str], workspace_id: int) -> Optional[str]:
    """Move a document and everything it owns. Returns its new URL, or None if
    it could not be moved, in which case nothing was."""
    others = _other_objects(file_url, file_id, figure_urls)
    moved = move_object_to_workspace(file_url, workspace_id)
    if moved:
        for path in others:
            target = f"workspaces/{int(workspace_id)}/{path.rsplit('/', 1)[-1]}"
            if path != target and not get_backend().move(path, target):
                logger.warning(f"Could not move {path} with document {file_id}")
    return moved


async def save_reading(record: Dict[str, Any], reading: Dict[str, Any], name: str = READING) -> None:
    """Keep what was read from a document, beside it, compressed.

    Best effort: a document must not fail because its reading was not kept.
    """
    try:
        data = await asyncio.to_thread(
            lambda: gzip.compress(json.dumps(reading, ensure_ascii=False).encode("utf-8"), 6))
        await store_document_bytes(data, record["workspace_id"], int(record["id"]), name)
    except Exception as e:
        logger.warning(f"Could not keep the reading of document {record.get('id')}: {type(e).__name__}: {e}")


async def saved_reading(record: Dict[str, Any], version: str) -> Optional[Dict[str, Any]]:
    """The kept reading, if there is one made by this version of the reader."""
    prefix = _owned_prefix(record.get("file_url") or "", int(record["id"]))
    if not prefix:
        return None
    try:
        data = await asyncio.to_thread(get_backend().read, prefix + READING)
        reading = json.loads(gzip.decompress(data)) if data else None
        return reading if reading and reading.get("version") == version else None
    except Exception as e:
        logger.warning(f"Could not use the reading of document {record.get('id')}: {type(e).__name__}: {e}")
        return None


async def forget_reading(record: Dict[str, Any]) -> None:
    """So the next run reads the document itself again."""
    prefix = _owned_prefix(record.get("file_url") or "", int(record["id"]))
    if prefix:
        await asyncio.to_thread(get_backend().delete, prefix + READING)


def move_object_to_workspace(file_url: str, workspace_id: int) -> Optional[str]:
    """Relocate a stored object into another workspace's folder.

    Returns the new canonical URL, or None if it could not be moved.

    Without this the path and the row disagree the moment a document is moved
    between workspaces: the object stays under the old workspace's prefix while
    the row claims the new one. Deleting the old workspace would then destroy a
    document belonging to the new one, and deleting the new one would leave the
    object behind. The invariant this whole layout rests on is that a
    document's path names the workspace it is in.

    The leaf name comes from the object being moved, not from the row's
    file_name, so the id prefix that makes it unique travels with it. Rebuilding
    the name here would strip that prefix back off and hand the target workspace
    a collision.
    """
    source_path = object_path_from_url(file_url)
    if not source_path:
        logger.warning(f"Cannot move unrecognised file_url: {file_url}")
        return None

    target_path = f"workspaces/{workspace_id}/{source_path.rsplit('/', 1)[-1]}"
    if source_path == target_path:
        return file_url

    try:
        # The backend copies then deletes, rather than trusting a rename to be
        # atomic. A failed delete leaves a duplicate, which is recoverable; a
        # failed copy after a delete loses the document.
        if not get_backend().move(source_path, target_path):
            logger.warning(f"Cannot move {source_path}: not found")
            return None
        logger.info(f"Moved {source_path} to {target_path}")
        return canonical_document_url(target_path)
    except Exception as e:
        logger.error(f"Error moving {source_path} to {target_path}: {e}")
        return None


def delete_workspace_objects(workspace_id: int) -> int:
    """Delete everything stored for a workspace. Returns how many went.

    The whole point of mirroring workspaces in the bucket: removing a
    workspace's documents is removing a prefix, rather than working out which
    of somebody's uploads happened to live there.
    """
    prefix = f"workspaces/{workspace_id}/"
    deleted = 0
    try:
        backend = get_backend()
        for object_path in list(backend.list_prefix(prefix)):
            backend.delete(object_path)
            deleted += 1
        logger.info(f"Deleted {deleted} object(s) under {prefix}")
    except Exception as e:
        logger.error(f"Error deleting objects under {prefix}: {e}")
    return deleted
