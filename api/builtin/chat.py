"""Chat, as a tool: a question in, text with its sources out.

Step 7 (Osas, 2026-12-12): "we should make chat a tool just like summarize, they
display text". It has the same shape as any tool: a form, a job, a text result.

    POST /api/v1/workspaces/{id}/tools/syntext/chat/runs
         {"question": "what is the cancellation fee?", "conversation": 12}

listed=False because Chat has its own question box in the app, which keeps the
conversation and shows the answer as it is written (routes/messages.py, its own
lane on the worker so an answer never waits behind a tool). Both call the same
pipeline, so there is one way an answer is made.
"""
from __future__ import annotations

from typing import Dict

from api import addon

FORM = {
    "type": "object",
    "properties": {
        "question": {"type": "string", "title": "Your question", "minLength": 1, "maxLength": 4000},
        "conversation": {"type": "integer", "title": "Continue this conversation", "minimum": 1},
    },
    "required": ["question"],
}


@addon.tool("syntext", "chat", title="Chat", description="Answers a question from this workspace's documents, with sources.",
            form=FORM, needs="read", produces="text", listed=False, group="ask")
async def chat(job: addon.Job, inputs: Dict) -> None:
    await job.progress(1, 1, "Reading your documents")
    answer = await addon.answers.ask(job, job.workspace_id, inputs["question"],
                                     conversation=inputs.get("conversation"))
    await addon.results.save_text(job, title=inputs["question"], text=answer["text"],
                                  sources=answer["sources"], private=True)
