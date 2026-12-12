"""Read a conversation, for add-ons: what someone asked and was told in a chat.

Added 2026-12-12 for Write (api/builtin/write.py), which can write a document
"from this conversation". Only a conversation that belongs to the workspace
being worked in is read; any other id reads as empty, so an id from the browser
cannot carry another workspace's chat into a result.
"""
from __future__ import annotations

import logging
from typing import Dict, List

from api.addon.context import READ, Context

logger = logging.getLogger(__name__)


async def recent(ctx: Context, conversation_id: int, workspace_id: int, *, limit: int = 20) -> List[Dict[str, str]]:
    """The last messages of a conversation in this workspace: [{"sender", "text"}], oldest first."""
    await ctx.require(READ, workspace_id)
    try:
        messages = await ctx.store.chat_repo.get_messages_for_chat_history(
            int(conversation_id), ctx.user_id, accessible_workspace_ids=[int(workspace_id)])
    except Exception:
        logger.warning("Could not read conversation %s", conversation_id, exc_info=True)
        return []
    out = []
    for m in (messages or [])[-max(1, min(int(limit), 100)):]:
        text = (m.get("content") or "").strip()
        if text:
            out.append({"sender": m.get("sender") or m.get("role") or "user", "text": text})
    return out
