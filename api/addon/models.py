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


async def ask(ctx: Context, prompt: str, *, max_tokens: int = 800) -> str:
    """The model's reply to `prompt`. Refuses (503) when the model gives none."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("ask() needs a prompt")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail="That is too much text to send to the AI model at once")
    reply = await llm_service.gradient_chat(prompt, max_tokens=max(16, min(int(max_tokens), 8000)))
    if not reply:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The AI model did not answer. Try again in a moment.")
    return reply
