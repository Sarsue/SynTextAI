"""Write a document from the workspace's own documents: Syntext's built-in tool.

Moved onto the tool system on 2026-12-12 (step 5 of add-on contract v1). It
used to run inside the web request (routes/drafts.py generate_draft): no
progress, no stop, and a dropped connection lost the document. Now it is a job
like any tool, started from Write in the composer, and it uses only the add-on
toolbox. The prompt and the rules below are the same ones, moved here.

    POST /api/v1/workspaces/{id}/tools/syntext/write/runs
         {"request": "write a sterilisation SOP", "conversation": 12}

The draft is NOT added to the knowledge base. It answers nothing until a person
opens it, reads it and approves it (routes/drafts.py ingest_draft).
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional

from fastapi import HTTPException, status

from api import addon

# Thirty passages: a document covers more ground than an answer.
TOP_K = 30

# A document is several times longer than an answer. Reasoning is spent from
# the same allowance as the writing, so with a chat-sized budget a two-page SOP
# with a table sometimes reasoned through all of it and came back empty, about
# one attempt in four. Spend it writing: the grounding rules are instructions
# to follow, not a problem to think through.
MAX_TOKENS = int(os.getenv("DRAFT_MAX_TOKENS", "4000"))
EFFORT = os.getenv("DRAFT_REASONING_EFFORT", "low").strip().lower() or None

FORM = {
    "type": "object",
    "properties": {
        "request": {"type": "string", "title": "What to write", "minLength": 3, "maxLength": 2000},
        # Only when asked for. Folding a chat in by default would let an
        # unrelated conversation quietly steer a document someone hands to staff.
        "conversation": {"type": "integer", "title": "Write from this conversation", "minimum": 1},
    },
    "required": ["request"],
}


@addon.tool("syntext", "write", title="Write a document",
            description="Writes a document from this workspace's documents, as a draft to check.",
            form=FORM, needs=addon.UPLOAD, produces="draft", listed=False)
async def write(job: addon.Job, inputs: Dict) -> None:
    request = inputs["request"].strip()
    await job.progress(1, 3, "Finding what your documents say")
    passages = await addon.search.search(job, job.workspace_id, request, limit=TOP_K)
    passages = [p for p in passages if (p.get("text") or "").strip()]
    if not passages:
        # Writing from nothing is the failure this product exists against:
        # fluent, confident, and sourced from the model's training data.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="There are no documents in this workspace that cover that. Upload the source material first.",
        )
    conversation = ""
    if inputs.get("conversation"):
        said = await addon.conversations.recent(job, inputs["conversation"], job.workspace_id)
        conversation = "\n".join(f"{m['sender']}: {m['text']}" for m in said)

    await job.progress(2, 3, "Writing")
    content = await addon.models.ask(
        job, prompt(request, passages, conversation, job.language), max_tokens=MAX_TOKENS, effort=EFFORT)
    if not content.strip():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Could not write the document. Try again.")

    await job.progress(3, 3, "Saving")
    await addon.results.save_draft(
        job, job.workspace_id,
        # The document names itself better than its request does. "A hand
        # hygiene quick reference for new staff. Use a table for when to..." is
        # what someone typed; "Hand Hygiene Quick Reference" is what they
        # wanted, and it is also the name of the .docx they download.
        title=heading_of(content) or title_from(request),
        content=content.strip(), made_by="Write", request=request, sources=passages,
    )


def prompt(request: str, passages: List[Dict], conversation: str, language: Optional[str]) -> str:
    """The grounding contract first, the formatting after.

    Retrieval returns its best pages because a search ranks, it does not judge,
    so the instruction not to fill gaps comes before anything about headings. A
    document is more dangerous than an answer: longer, official-looking, and
    handed to staff.
    """
    numbered = "\n\n".join(f"[Segment {i}]\n{p['text'].strip()}" for i, p in enumerate(passages, start=1))
    said = f"\n\nCONVERSATION THIS WAS ASKED IN:\n{conversation}\n" if conversation else ""
    # "Write in the language the request is written in" sent some English
    # requests to Dutch, every time, on gpt-oss-20b ("A one-page sterilisation
    # checklist for new staff", 3 of 3, 2026-12-12). Pointing at the request
    # and naming English fixed it (3 of 3) and kept French, Spanish, German,
    # Chinese, Vietnamese, Dutch and Russian requests in their own language.
    in_language = (f"Write the document in {language}." if language
                   else "Write the document in the same language as the words under WHAT TO WRITE. "
                        "If those words are English, write in English.")
    return (
        "You are writing a document for a small business, using ONLY the "
        "numbered segments below, which come from that business's own "
        "documents.\n\n"
        "GROUNDING, BEFORE ANYTHING ELSE:\n"
        "Write only what the segments support. Do not add steps, figures, "
        "deadlines, legal requirements or best practices from your own "
        "knowledge, however standard they seem. If the segments do not cover "
        "part of what was asked for, write that section as a single line "
        "reading: TO BE COMPLETED: <what is missing>. A gap the reader can see "
        "is useful; a gap filled with something plausible is dangerous, because "
        "staff will follow it.\n\n"
        "NEVER REFER TO THE SEGMENTS IN THE DOCUMENT:\n"
        "The numbering is scaffolding for you, not content. Do not write "
        "\"[Segment 4]\", \"(Segment 9)\", \"per the segments\" or anything like "
        "them. This document is going to be printed and handed to staff who "
        "have never heard of a segment, and a procedure that cites one reads as "
        "broken.\n\n"
        "FORM:\n"
        "Write in Markdown. Open with a single # title, then short sections "
        "under ## headings. Use numbered lists for anything performed in order. "
        "Use the business's own terms, figures and dates exactly as the "
        "segments give them. Write plainly, for somebody doing the job, not for "
        "a manager reading about it. No preamble, no closing summary, no note "
        "about being an AI: output the document itself and nothing else. "
        f"{in_language}\n\n"
        f"WHAT TO WRITE:\n{request}\n"
        f"{said}\n"
        f"SEGMENTS:\n{numbered}\n"
    )


def heading_of(content: str) -> str:
    """The document's own # heading, if it opens with one. A heading further
    down is a section, not the document's name."""
    for line in (content or "").split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        return stripped[2:].strip()[:200] if stripped.startswith("# ") else ""
    return ""


def title_from(request: str) -> str:
    """A usable title when the document has none, rather than a model call for six words."""
    text = " ".join((request or "").split())
    for lead in ("write a ", "write an ", "write ", "create a ", "create an ",
                 "create ", "draft a ", "draft an ", "draft ", "generate a ",
                 "generate an ", "generate ", "make a ", "make an ", "make "):
        if text.lower().startswith(lead):
            text = text[len(lead):]
            break
    text = text.rstrip(" .?!")
    if len(text) > 80:
        text = text[:77].rsplit(" ", 1)[0] + "..."
    return (text[:1].upper() + text[1:]) if text else "Untitled document"
