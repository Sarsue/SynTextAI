"""Ask the workspace's documents a question, for add-ons.

The answer a person gets in Chat: the same search, writing and checking, the
same cache and the same record of what it cost. An add-on never builds its own.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import HTTPException, status

from api.addon.context import READ, Context


async def ask(ctx: Context, workspace_id: int, question: str, *,
              conversation: Optional[int] = None) -> Dict[str, Any]:
    """{"text", "sources"}: Markdown with its source links, and the pages it was
    written from as {"file_id", "file_name", "page"}.

    conversation   one of this person's conversations, for what was said before

    Takes ten seconds or more, so call it from a job.
    """
    from api.core.limits import assert_can_ask
    from api.workflows.tasks import run_query_pipeline

    if getattr(ctx, "uses_model", True) is False:
        raise ValueError("This tool is declared uses_model=False, so it may not ask the AI model")
    question = (question or "").strip()
    if not question:
        raise ValueError("ask() needs a question")
    await ctx.require(READ, workspace_id)
    await assert_can_ask(ctx.store, ctx.user_id, workspace_id=int(workspace_id))
    said = ""
    if conversation is not None:
        if not await ctx.store.chat_repo.user_owns_chat_history(int(conversation), ctx.user_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat history not found")
        said = await ctx.store.chat_repo.format_user_chat_history(int(conversation), ctx.user_id)
    result = await run_query_pipeline(
        user_id=ctx.user_id, message=question, language=ctx.language, comprehension_level="beginner",
        formatted_history=said, workspace_id=int(workspace_id))
    answer = (result.get("response") or "").strip()
    if not answer:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The AI model did not answer. Try again in a moment.")
    sources, seen = [], set()
    for chunk in result.get("context_chunks") or []:
        key = (chunk.get("file_id"), chunk.get("page_number"))
        if key[0] is not None and key not in seen:
            seen.add(key)
            sources.append({"file_id": key[0], "file_name": chunk.get("file_name"), "page": key[1]})
    return {"text": answer, "sources": sources}
