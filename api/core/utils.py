from firebase_admin import auth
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


def generate_signed_url(file_url: str, ttl: timedelta = SIGNED_URL_TTL) -> Optional[str]:
    """Mint a short-lived read URL for a stored object.

    The active backend decides what kind of URL that is: a presigned URL for
    S3, or a signature-carrying link to this app's /files/raw route for local
    storage. Either way it opens in the viewer's iframe without a login header
    and honours the #page=N citation anchor.

    Returns None rather than raising: a file whose URL cannot be signed should
    surface as "can't open this" in the viewer, not a 500 on the whole request.
    """
    object_path = object_path_from_url(file_url)
    if not object_path:
        logger.warning("Cannot sign unrecognised file_url: %s", file_url)
        return None
    try:
        return get_backend().signed_url(object_path, ttl)
    except Exception as e:
        logger.error(f"Error signing URL for {object_path}: {e}")
        return None

def decode_firebase_token(token):
    try:
        logger.debug("Decoding Firebase token...")
        # Verify the token
        decoded_token = auth.verify_id_token(token)
        # Access user information from decoded token
        display_name = decoded_token.get('name', None)
        email = decoded_token.get('email', None)
        user_id = decoded_token.get('user_id', None)
        logger.info(f"Successfully decoded token for user: {email}")
        return True, {'name': display_name, 'email': email, 'user_id': user_id}
    except auth.ExpiredIdTokenError:
        logger.error("Token has expired")
        return False, {'error': 'Token has expired'}
    except auth.InvalidIdTokenError as e:
        logger.error(f"Invalid Token Error: {e}")
        return False, {'error': 'Invalid token'}
    except Exception as e:
        logger.error(f"Unexpected error decoding token: {e}")
        return False, {'error': str(e)}

def get_user_id(token):
    try:
        logger.debug("Extracting user ID from token...")
        token = token.split("Bearer ")[1]
        success, user_info = decode_firebase_token(token)
        if success:
            logger.info(f"Successfully extracted user ID: {user_info['user_id']}")
        else:
            logger.error(f"Failed to extract user ID: {user_info['error']}")
        return success, user_info
    except Exception as e:
        logger.error(f"Error extracting user ID: {e}")
        return False, {'error': str(e)}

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

        # Read the upload in 1MB chunks, then hand the whole thing to the
        # backend. The previous GCS path streamed straight to the object; the
        # backends here take bytes, which keeps local and S3 identical and is
        # fine for documents, which are not large enough to stream.
        chunks = []
        while chunk := await file.read(1024 * 1024):
            chunks.append(chunk)
        data = b"".join(chunks)

        await asyncio.to_thread(get_backend().save, object_path, data, content_type)

        # Deliberately NOT a public link. The URL below is a private identity;
        # reads go through generate_signed_url() after an access check.
        url = canonical_document_url(object_path)
        logger.info(f"Stored {filename} ({len(data)} bytes, {content_type}) at {url}")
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
