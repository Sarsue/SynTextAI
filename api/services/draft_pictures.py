"""The pictures in a draft: a translated diagram beside the words of its page.

The draft's Markdown says where one goes, on a line of its own:

    ![Page 7: Pressostat, Compresseur](picture:p7-1)

and the PNG is kept beside the workspace's documents under the draft's id, so it
is backed up, and deleted, with them. The name is all a draft holds: an address
would expire, and would let edited text point the page at anything.
"""
from __future__ import annotations

import logging
import re
from typing import Dict

from api.core.storage_backends import get_backend
from api.core.utils import canonical_document_url, generate_signed_url

logger = logging.getLogger(__name__)

LINE = re.compile(r"^!\[([^\]]*)\]\(picture:([a-z0-9-]{1,40})\)$")


def _path(workspace_id: int, draft_id: int, name: str = "") -> str:
    return f"workspaces/{int(workspace_id)}/draft-{int(draft_id)}-" + (f"{name}.png" if name else "")


def names(content: str) -> list[str]:
    return list(dict.fromkeys(m[2] for m in map(LINE.match, map(str.strip, (content or "").split("\n"))) if m))


def save(workspace_id: int, draft_id: int, pictures: Dict[str, bytes]) -> None:
    for name, png in pictures.items():
        get_backend().save(_path(workspace_id, draft_id, name), png, "image/png")


def links(draft: Dict) -> Dict[str, str]:
    """Short-lived addresses for the pictures a draft shows."""
    found = {name: generate_signed_url(canonical_document_url(_path(draft["workspace_id"], draft["id"], name)))
             for name in names(draft["content"])}
    return {name: url for name, url in found.items() if url}


def read(draft: Dict) -> Dict[str, bytes]:
    found = {name: get_backend().read(_path(draft["workspace_id"], draft["id"], name)) for name in names(draft["content"])}
    return {name: png for name, png in found.items() if png}


def delete(workspace_id: int, draft_id: int) -> None:
    """Every picture the draft was given, also those edited out of its text."""
    try:
        for path in list(get_backend().list_prefix(_path(workspace_id, draft_id))):
            get_backend().delete(path)
    except Exception as e:
        logger.error(f"Could not remove the pictures of draft {draft_id}: {e}")


def without(content: str) -> str:
    """The words alone, for the knowledge base: what a picture says, in place of the picture."""
    return "\n".join(m[1] if (m := LINE.match(line.strip())) else line for line in content.split("\n"))
