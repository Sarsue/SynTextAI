"""Somebody's own Word template, for add-ons: what is left to fill in, and filling it.

    found = await addon.template.read(job, file_id)
    found.blanks        [Blank(number, kind, label, options, columns, signature, many)]
    found.text          the words, with [[3]] where blank 3 is
    found.notes         what was seen and left alone: "code", "pictures", "more"
    found.language      the language it is written in, in English ("French"), or None
    found.file          the template's own bytes

    data = await addon.template.fill(found.file, {3: "Acme Ltd", 4: [["Seal", "2"]]})

kind is "text", "date", "choice" (one of options, or several with "; " between them when
many), "rows" (a list of rows, one cell for each of columns) or "section" (paragraphs and
lists, as Markdown). A signature is never filled. What counts as a blank is code, not a
model: api/services/word_template.py lists it.

For a draft a person can correct, write each blank with `entry` and save the template
beside it as results.save_draft(files={KEPT: found.file}). Word then downloads the
template, filled in as the draft reads at that moment, and so does Add to knowledge base.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict

from fastapi import HTTPException, status

from api.addon import documents
from api.addon.context import Context
from api.language import detect_language, language_name
from api.services import word_template
from api.services.word_template import GAP, KEPT, Blank, Template, beside, chosen, entry, values

_ONE = asyncio.Semaphore(2)


async def read(ctx: Context, file_id: int) -> Template:
    """The blanks in a .docx of the workspace."""
    data = await documents.original(ctx, file_id)
    try:
        async with _ONE:
            found = await asyncio.to_thread(word_template.read, data)
    except word_template.NotWord:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Syntext could not open that file as a Word document. Open it in Word and save it as .docx.")
    found.file = data
    code = detect_language(re.sub(r"\[\[[^\]]*\]\]|[#|_]", " ", found.text))
    found.language = language_name(code) if code else None
    return found


async def fill(template: bytes, answers: Dict[int, Any]) -> bytes:
    """The template with these answers in it. What has none stays, highlighted."""
    return await asyncio.to_thread(word_template.fill, template, answers)


__all__ = ["Blank", "GAP", "KEPT", "Template", "beside", "chosen", "entry", "fill", "read", "values"]
