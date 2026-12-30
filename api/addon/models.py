"""Ask the install's own AI model, for add-ons.

The same connection and the same usage records as Syntext's own answers, so
whatever model the install chose (an outside provider or its own server) is
the one an add-on uses, and nothing leaves that the install did not allow.
"""
from __future__ import annotations

import base64
import os
from typing import Sequence

from fastapi import HTTPException, status

from api.addon.context import Context
from api.services import llm_service

MAX_PROMPT_CHARS = 200_000
MAX_PICTURES = 12
# The model that looks at pictures. On 2026-12-30 it found 8 of 9 known faults in a film's
# pictures and clips, the same ones each time, for $0.0002 a look.
SEES = (os.getenv("MODEL_VISION_ID") or "").strip() or (
    "meta-llama/Llama-4-Maverick-17B-128E-Instruct-FP8" if "deepinfra" in llm_service.INFERENCE_BASE_URL else "")


EFFORTS = ("none", "low", "medium", "high")
TASKS = ("writing", "translation", "facts")


async def ask(ctx: Context, prompt: str, *, max_tokens: int = 800, effort: str | None = None,
              task: str = "writing") -> str:
    """The model's reply to `prompt`. Refuses (503) when the model gives none.

    max_tokens is the room for the reply, up to 8000: a long document needs
    several thousand. effort ("none", "low", "medium", "high") is how much a
    reasoning model may think first; thinking is spent from the same room, so
    long writing wants "low". Ignored by models that do not reason.

    task is what the model is for. "translation" goes to the model the install
    translates with, which knows more languages. "facts", taking exact values out of
    passages and checking them, goes there too: filling in templates on 2026-12-30 it kept
    another product's figures out where the smaller model did not. Anything else goes to
    the one that answers questions.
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
    if task not in TASKS:
        raise ValueError(f"task must be one of {TASKS}")
    options = {"reasoning_effort": effort}
    if task in ("translation", "facts") and llm_service.TRANSLATION_MODEL != llm_service.CHAT_MODEL:
        # Without the effort setting, which some models refuse.
        options = {"model": llm_service.TRANSLATION_MODEL}
    reply = await llm_service.gradient_chat(prompt, max_tokens=max(16, min(int(max_tokens), 8000)), **options)
    if not reply:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The AI model did not answer. Try again in a moment.")
    return reply


def can_look() -> bool:
    """Whether this install has a model that sees. Set one with MODEL_VISION_ID."""
    return bool(SEES and llm_service.MODEL_ACCESS_KEY)


async def look(ctx: Context, prompt: str, pictures: Sequence[bytes], *, max_tokens: int = 1200) -> str:
    """The model's reply about some pictures (JPEG or PNG, up to 12), which it sees in this order
    before the words. Refuses (503) when the install has no model that sees, or it gives no reply.

    The words are hidden as the install's privacy settings say. A picture cannot be, and is sent
    as it is: a tool that sends people's own pictures has to say so to them.
    """
    if getattr(ctx, "uses_model", True) is False:
        raise ValueError("This tool is declared uses_model=False, so it may not ask the AI model")
    if not (prompt or "").strip() or not 0 < len(pictures) <= MAX_PICTURES:
        raise ValueError(f"look() needs a prompt and one to {MAX_PICTURES} pictures")
    if not can_look():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="This Syntext has no AI model that can look at pictures. Its admin can set one with MODEL_VISION_ID.")
    from api import privacy

    masker = await privacy.for_chat()
    kind = lambda p: "png" if p[:4] == b"\x89PNG" else "jpeg"
    content = [{"type": "image_url", "image_url": {"url": f"data:image/{kind(p)};base64,{base64.b64encode(p).decode()}"}} for p in pictures]
    content.append({"type": "text", "text": masker.prompt(prompt) if masker else prompt})
    body = await llm_service._post_json(
        f"{llm_service.INFERENCE_BASE_URL.rstrip('/')}/chat/completions",
        {"Content-Type": "application/json", "Authorization": f"Bearer {llm_service.MODEL_ACCESS_KEY}"},
        {"model": SEES, "messages": [{"role": "user", "content": content}], "max_tokens": max(16, min(int(max_tokens), 4000)), "temperature": 0},
        accept=llm_service._has_content)
    if not body:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The AI model did not answer. Try again in a moment.")
    if masker:
        await privacy.count(masker.counts)
    reply = str(body["choices"][0]["message"]["content"]).strip()
    return masker.unmask(reply) if masker else reply
