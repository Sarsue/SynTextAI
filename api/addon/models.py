"""Ask the install's own AI model, for add-ons.

The same connection and the same usage records as Syntext's own answers, so
whatever model the install chose (an outside provider or its own server) is
the one an add-on uses, and nothing leaves that the install did not allow.
"""
from __future__ import annotations

from fastapi import HTTPException, status

from api.addon.context import Context
from api.services import llm_service

MAX_PROMPT_CHARS = 200_000


EFFORTS = ("none", "low", "medium", "high")


async def ask(ctx: Context, prompt: str, *, max_tokens: int = 800, effort: str | None = None) -> str:
    """The model's reply to `prompt`. Refuses (503) when the model gives none.

    max_tokens is the room for the reply, up to 8000: a long document needs
    several thousand. effort ("none", "low", "medium", "high") is how much a
    reasoning model may think first; thinking is spent from the same room, so
    long writing wants "low". Ignored by models that do not reason.
    """
    if getattr(ctx, "uses_model", True) is False:
        raise ValueError("This tool is declared uses_model=False, so it may not ask the AI model")
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("ask() needs a prompt")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail="That is too much text to send to the AI model at once")
    if effort is not None and effort not in EFFORTS:
        raise ValueError(f"effort must be one of {EFFORTS}")
    reply = await llm_service.gradient_chat(prompt, max_tokens=max(16, min(int(max_tokens), 8000)),
                                            reasoning_effort=effort)
    if not reply:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The AI model did not answer. Try again in a moment.")
    return reply
