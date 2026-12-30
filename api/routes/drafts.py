"""Documents SyntextAI writes, and what has to be true before one can answer.

A draft is written by the model from the workspace's own documents and from the
conversation, and it is NOT part of the knowledge base. Nothing here can make it
one. Approving a draft is a separate, deliberate act that writes the bytes to
storage and creates an ordinary `files` row queued for ingestion, which is the
same path an upload takes.

That separation is the point of the feature, not a detail of it. If a generated
draft could be retrieved on its own, the model's output would become the model's
source of truth: it writes a plausible SOP with one wrong figure, that is
ingested, and afterwards it cites itself with a page reference that looks
exactly like a real one. Drafts live in their own table, retrieval joins `files`
and never joins that table, so a draft is unretrievable by construction rather
than by a flag somebody remembers to check.
"""
import asyncio
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic import BaseModel, Field

from ..core.auth import authenticate_user, get_store
from ..core.limits import assert_can_create_doc
from ..core.permissions import Capability, assert_workspace_capability
from ..core.rate_limit import limiter, UPLOAD_RATE_LIMIT
from ..core.utils import add_document_bytes
from ..core.websocket_manager import websocket_manager
from ..repositories.repository_manager import RepositoryManager
from ..services import draft_files, word_template
from ..services.document_export import markdown_to_docx, markdown_to_pdf, safe_filename

logger = logging.getLogger(__name__)

drafts_router = APIRouter(prefix="/api/v1/drafts", tags=["drafts"])

# Writing a draft is the built-in Write tool (api/builtin/write.py), a job on
# the worker since 2026-12-12. These routes read, edit, export, approve and
# delete what it wrote.


class UpdateRequest(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    content: Optional[str] = None



async def _announce(store: RepositoryManager, workspace_id: int, action: str,
                    draft_id: Optional[int] = None) -> None:
    """Tell everyone looking at this workspace that its documents changed.

    The list used to be fetched once per mount, so a document written on one
    screen was invisible on a colleague's until they reloaded the page. Reloading
    on open and on tab focus covered the common case and still left two people
    working side by side out of step.

    Sent to every member with a live socket, not just whoever acted, because the
    point is the colleague who did not. The API process holds the sockets, so
    this goes straight through the manager rather than back out over HTTP the way
    the worker has to.

    Never raises. A notification that fails must not fail the request that earned
    it: the document is written either way, and the list still reloads when the
    panel is next opened.
    """
    try:
        members = await store.workspace_repo.list_members(int(workspace_id))
        payload = {"workspace_id": int(workspace_id), "action": action, "draft_id": draft_id}
        for m in members:
            uid = m.get("user_id")
            if uid is None:
                continue
            await websocket_manager.send_message(str(uid), "draft_changed", payload)
    except Exception as e:
        logger.warning(f"Could not announce draft change in workspace {workspace_id}: {e}")


async def _authorized_draft(
    draft_id: int, user_id: int, store: RepositoryManager, capability: Capability
) -> Dict[str, Any]:
    """One draft, or a refusal.

    404 rather than 403 when naming a draft by id, so a stranger cannot discover
    which ids exist by reading the refusal. The workspace check is what keeps
    one company's drafts out of another's, and it is done here rather than in
    the repository so that no query can reach a draft without it.
    """
    draft = await store.draft_repo.get(draft_id)
    if not draft:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found")
    await assert_workspace_capability(store, user_id, draft["workspace_id"], capability)
    return draft


@drafts_router.get("")
async def list_drafts(
    workspace_id: int = Query(...),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    user_id = user_data["user_id"]
    await assert_workspace_capability(store, user_id, workspace_id, Capability.READ)
    result = await store.draft_repo.list_for_workspace(
        workspace_id, skip=(page - 1) * page_size, limit=page_size
    )
    return {**result, "page": page, "page_size": page_size}


@drafts_router.get("/{draft_id}")
async def get_draft(
    draft_id: int = Path(...),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    draft = await _authorized_draft(draft_id, user_data["user_id"], store, Capability.READ)
    return {**draft, "files": await asyncio.to_thread(draft_files.links, draft),
            # Word is then the person's own template, filled in, and there is no PDF of it.
            "template": await asyncio.to_thread(draft_files.has, draft, word_template.KEPT)}


@drafts_router.patch("/{draft_id}")
async def update_draft(
    draft_id: int = Path(...),
    body: UpdateRequest = None,
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Edit a draft. Editing is why this is a document and not a chat message."""
    user_id = user_data["user_id"]
    fields = body.model_fields_set if body else set()
    if not fields:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Nothing to update")

    await _authorized_draft(draft_id, user_id, store, Capability.UPLOAD_DOCUMENT)
    updated = await store.draft_repo.update(
        draft_id,
        title=body.title if "title" in fields else None,
        content=body.content if "content" in fields else None,
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not update the document",
        )
    if "title" in fields:
        # Only a rename changes what the list shows. Announcing every keystroke
        # of an edit would have colleagues' lists flickering while somebody
        # types.
        await _announce(store, updated["workspace_id"], "renamed", draft_id)
    return updated


# What each format needs, so adding a third is a row rather than a branch.
_EXPORT_FORMATS = {
    "docx": (
        markdown_to_docx,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "Word document",
    ),
    "pdf": (markdown_to_pdf, "application/pdf", "PDF"),
}


@drafts_router.get("/{draft_id}/export")
async def export_draft(
    draft_id: int = Path(...),
    format: str = Query("docx", description="docx or pdf"),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """The draft as a file: Word to edit further, PDF to hand out.

    Reading, so it is held to READ: somebody who may see a document may take a
    copy of it, and refusing that while showing them the text on screen would be
    theatre.

    Both formats carry the provenance note at the top, before the content. They
    leave the product and get emailed, printed and pinned to a wall, which is
    exactly when everyone forgets a machine drafted it.
    """
    chosen = (format or "docx").strip().lower()
    if chosen not in _EXPORT_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="That format is not available. Choose docx or pdf.",
        )
    build, media_type, human_name = _EXPORT_FORMATS[chosen]

    draft = await _authorized_draft(draft_id, user_data["user_id"], store, Capability.READ)
    template = await asyncio.to_thread(draft_files.read, draft, word_template.KEPT)
    if template and chosen == "pdf":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="This is your own Word template. Download it as Word, then save it as a PDF there.")

    try:
        # Both writers are synchronous and a long document is real work, so this
        # goes to a thread rather than stalling the event loop for every other
        # request on the process.
        payload = await asyncio.to_thread(word_template.from_draft, template, draft["content"]) if template else await asyncio.to_thread(
            build,
            draft["content"],
            title=draft["title"],
            sources=draft.get("sources"),
            pictures=await asyncio.to_thread(draft_files.pictures, draft),
        )
    except Exception as e:
        logger.error(f"Could not build {chosen} for draft {draft_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not build the {human_name}",
        )

    filename = safe_filename(draft["title"], chosen)
    logger.info({
        "event": "draft.exported", "draft_id": draft_id,
        "format": chosen, "bytes": len(payload),
    })
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            # The filename is already stripped to characters that cannot break
            # out of the header value.
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@drafts_router.post("/{draft_id}/ingest", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit(UPLOAD_RATE_LIMIT)
async def ingest_draft(
    request: Request,
    draft_id: int = Path(...),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Approve a draft into the knowledge base, so it can answer questions.

    This is the only way a generated document ever becomes retrievable, and it
    takes a person. It creates an ordinary `files` row and queues the same
    ingestion an upload queues: an approval is another way in, not a way around,
    so a draft is held to the plan limit and the duplicate-name rule like
    anything else.
    """
    user_id = user_data["user_id"]
    draft = await _authorized_draft(draft_id, user_id, store, Capability.UPLOAD_DOCUMENT)

    if draft["status"] == "ingested" and draft["ingested_file_id"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That document is already in the knowledge base",
        )

    workspace_id = draft["workspace_id"]
    await assert_can_create_doc(store, user_id, workspace_id=workspace_id)

    # A filled-in template goes in as the Word document itself, not as the list it was checked in.
    template = await asyncio.to_thread(draft_files.read, draft, word_template.KEPT)
    filename = safe_filename(draft["title"], "docx") if template else f"{draft['title']}.md"
    if await store.file_repo.file_name_exists_in_workspace(workspace_id, filename):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A document with that name is already in this workspace. Rename it first.",
        )

    payload = (await asyncio.to_thread(word_template.from_draft, template, draft["content"]) if template
               else _markdown_with_provenance(draft).encode("utf-8"))
    file_id = await add_document_bytes(
        store, user_id=user_id, workspace_id=workspace_id,
        filename=filename, data=payload, language="English",
    )
    if not file_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not store the document",
        )

    await store.draft_repo.mark_ingested(draft_id, file_id)
    await _announce(store, workspace_id, "ingested", draft_id)
    logger.info(
        {"event": "draft.ingested", "draft_id": draft_id,
         "file_id": file_id, "workspace_id": workspace_id, "user_id": user_id}
    )
    return {"draft_id": draft_id, "file_id": file_id, "status": "ingested"}


@drafts_router.delete("/{draft_id}")
async def delete_draft(
    draft_id: int = Path(...),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Delete the draft. Any document already approved from it stays.

    Approving produced a real document with its own life in the knowledge base,
    and throwing away the draft it came from should not silently remove it.
    """
    user_id = user_data["user_id"]
    draft = await _authorized_draft(draft_id, user_id, store, Capability.DELETE_DOCUMENT)
    workspace_id = draft["workspace_id"]
    if not await store.draft_repo.delete(draft_id):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not delete the document",
        )
    await asyncio.to_thread(draft_files.delete, workspace_id, draft_id)
    await _announce(store, workspace_id, "deleted", draft_id)
    return {"draft_id": draft_id, "deleted": True}


# --- helpers -----------------------------------------------------------------

def _markdown_with_provenance(draft: Dict[str, Any]) -> str:
    """What actually gets stored when a draft is approved.

    The provenance note is part of the document, not metadata beside it. Once
    this is in the knowledge base it will be retrieved, cited and read by people
    who were not in the room when it was generated, and the one thing they need
    to know is that a person approved a machine's draft rather than writing it.
    """
    lines = [draft_files.without(draft["content"]).rstrip(), "", "---", ""]
    lines.append(
        "*Written by SyntextAI from this workspace's documents, and approved by "
        "a person before being added to the knowledge base.*"
    )
    sources = draft.get("sources") or []
    if sources:
        seen = []
        for s in sources:
            name = s.get("file_name")
            if name and name not in seen:
                seen.append(name)
        if seen:
            lines.append("")
            lines.append("*Drawn from: " + ", ".join(seen[:10]) + ".*")
    return "\n".join(lines) + "\n"
