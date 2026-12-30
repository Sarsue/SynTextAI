"""What a draft shows beside its words: a translated diagram, a video, its subtitles.

The draft's Markdown says where one goes, on a line of its own:

    ![Page 7: Pressostat, Compresseur](picture:p7-1)        a PNG
    ![Safety training (Français)](video:film)               an MP4, with a player
    ![Board meeting (Français)](audio:film)                 an M4A, with a player
    [Subtitles](file:subtitles.srt)                         something to download

and the file is kept beside the workspace's documents under the draft's id, so it is
backed up, and deleted, with them. The name is all a draft holds: an address would
expire, and would let edited text point the page at anything.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from api.core.storage_backends import content_type_for, get_backend
from api.core.utils import canonical_document_url, generate_signed_url

logger = logging.getLogger(__name__)

ENDINGS = {"picture": ".png", "video": ".mp4", "audio": ".m4a", "file": ""}
LINE = re.compile(r"^!?\[([^\]]*)\]\((picture|video|audio|file):([a-z0-9-]{1,40}(?:\.[a-z0-9]{2,5})?)\)$")


def _path(workspace_id: int, draft_id: int, name: str = "") -> str:
    return f"workspaces/{int(workspace_id)}/draft-{int(draft_id)}-{name}"


def named(content: str) -> List[Tuple[str, str]]:
    """(kind, name) of everything the text shows."""
    found = (LINE.match(line.strip()) for line in (content or "").split("\n"))
    return list(dict.fromkeys((m[2], m[3]) for m in found if m))


def save(workspace_id: int, draft_id: int, files: Dict[str, Union[bytes, Path]]) -> None:
    """files: by name with its ending, as "p7-1.png"."""
    for name, held in files.items():
        path = _path(workspace_id, draft_id, name)
        if isinstance(held, Path):
            with open(held, "rb") as source:        # a video is not read into memory
                get_backend().save_stream(path, source, content_type_for(name))
        else:
            get_backend().save(path, held, content_type_for(name))


def links(draft: Dict) -> Dict[str, str]:
    """Short-lived addresses for what a draft shows, by "kind:name"."""
    out = {}
    for kind, name in named(draft["content"]):
        url = generate_signed_url(canonical_document_url(_path(draft["workspace_id"], draft["id"], name + ENDINGS[kind])),
                                  download=kind == "file")
        if url:
            out[f"{kind}:{name}"] = url
    return out


def read(draft: Dict, name: str) -> Optional[bytes]:
    return get_backend().read(_path(draft["workspace_id"], draft["id"], name))


def has(draft: Dict, name: str) -> bool:
    path = _path(draft["workspace_id"], draft["id"], name)
    return path in set(get_backend().list_prefix(path))


def pictures(draft: Dict) -> Dict[str, bytes]:
    """The PNGs a draft shows, by name, for its Word and PDF copies."""
    found = {name: read(draft, f"{name}.png") for kind, name in named(draft["content"]) if kind == "picture"}
    return {name: png for name, png in found.items() if png}


def delete(workspace_id: int, draft_id: int) -> None:
    """Every file the draft was given, also those edited out of its text."""
    try:
        for path in list(get_backend().list_prefix(_path(workspace_id, draft_id))):
            get_backend().delete(path)
    except Exception as e:
        logger.error(f"Could not remove the files of draft {draft_id}: {e}")


def without(content: str) -> str:
    """The words alone, for the knowledge base: what a picture says, in place of the picture."""
    out = []
    for line in content.split("\n"):
        found = LINE.match(line.strip())
        if not found:
            out.append(line)
        elif found[2] == "picture":
            out.append(found[1])
    return "\n".join(out)
