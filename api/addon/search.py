"""Search a workspace, for add-ons: the same search every answer uses."""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import HTTPException, status

from api.addon.context import READ, Context
from api.ingestion import place_label
from api.query import retrieve
from api.search import SearchUnavailable


async def search(ctx: Context, workspace_id: int, query: str, *, limit: int = 8) -> List[Dict[str, Any]]:
    """Passages that match `query`, best first, each with its source.

    [{"file_id", "file_name", "page", "place", "text"}], where place is how a
    citation names the spot: "page 3", "sheet 2", "at 12:00", or None.
    """
    await ctx.require(READ, workspace_id)
    query = (query or "").strip()[:2000]
    if not query:
        return []
    try:
        found = await retrieve(
            ctx.store, query=query, user_id=ctx.user_id,
            top_k=max(1, min(int(limit), 50)), workspace_id=int(workspace_id),
        )
    except SearchUnavailable:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Search is not available right now")
    return [{
        "file_id": p.get("file_id"),
        "file_name": p.get("file_name"),
        "page": p.get("page_number"),
        "place": place_label(p.get("file_name") or "", p.get("page_number")),
        "text": p.get("content") or "",
    } for p in found]
