"""How a question is searched across languages.

Part of the language module (api/language). Today this is an instruction to
the agents that write the searches: they translate their own queries into each
document's language. A translation model or query rewriter would replace it
here, without touching the agents.
"""
from __future__ import annotations

from typing import Any, Dict, List

from api.language.languages import language_name


def language_note(docs: List[Dict[str, Any]]) -> str:
    """The instruction that makes the agents search in each document's language.

    The search engine matches meaning across languages only partly and exact
    words not at all: on 2026-12-06 a question asked in the document's own
    language found the right page in the top 5 for 32 of 34 questions, asked in
    another language for 11 of 17. Every document's language is detected at
    ingest, and the agent writing the searches can translate, so it is told
    which languages to search in.

    Told only that, it searched every language and then cited whichever copy
    it found: IRS Pub 1 asked in Spanish was cited from the English Pub 1, in
    Chinese and Korean from Pub 17, 3 of 3 times each (2026-12-08). So a
    document in the question's language is preferred when it answers."""
    names = sorted({n for n in (language_name(d.get("language")) for d in docs) if n})
    if not names:
        return ""
    return (
        f"\n\nThe documents are written in: {', '.join(names)}. A question is often asked in a "
        "different language from the document that answers it. Search in the language of each "
        "document that could answer: translate your query into it, in the same turn as your "
        "other searches, as well as in the question's language. When a document written in the "
        "question's language answers, choose its passages over the same facts in another "
        "language: the reader asked in that language and should be pointed to a page they can read."
    )
