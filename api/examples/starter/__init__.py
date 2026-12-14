"""A starter plug-in: a tool and a page. Copy this folder and change it.

    the tool   "Find every mention" in the Tools list. Syntext draws its form
               and its result.
    the page   static/page.html, the plug-in's own screen: the same search
               across the whole workspace. It is in the Tools list too, and the
               tool's result links to it.

Both call `find`, so the work is written once. To make it yours, rename the
folder, change "name" in addon.json to match, and replace `find`.
"""
import os
import re
from typing import Dict, List
from urllib.parse import quote

from api import addon

NAME = __name__            # the folder's name, so renaming the folder is enough
AROUND = 90                # characters shown on each side of a mention
MOST = 100                 # mentions listed for one document
DOCUMENTS = 50             # documents the page reads at once


# --- The work: plain Python, easy to test --------------------------------------

# Chinese, Japanese and Thai do not put spaces between words, so a phrase there
# may touch its neighbours. Elsewhere "art" must not match "start".
_NO_SPACES = re.compile(r"[฀-๿぀-ヿ㐀-鿿]")


def find(pages: List[Dict], phrase: str) -> List[Dict]:
    """Every mention of `phrase`, in any case: [{"page", "text"}]."""
    words = r"\s+".join(re.escape(word) for word in phrase.split())
    if not words:
        return []
    if not _NO_SPACES.search(phrase):
        words = rf"(?<!\w){words}(?!\w)"
    found = []
    for page in pages:
        text = page["text"] or ""
        for match in re.finditer(words, text, re.IGNORECASE):
            start, end = max(0, match.start() - AROUND), match.end() + AROUND
            around = " ".join(text[start:end].split())
            found.append({"page": page["page"],
                          "text": ("…" if start else "") + around + ("…" if end < len(text) else "")})
    return found


# --- The tool: a form, a job and a result ---------------------------------------

@addon.tool(
    NAME, "mentions",
    title="Find every mention",
    description="Lists every place a name or phrase appears in a document. Uses no AI model.",
    form={
        "type": "object",
        "properties": {
            "document": {"type": "integer", "format": "document", "title": "Document"},
            "phrase": {"type": "string", "title": "Name or phrase", "minLength": 2, "maxLength": 100},
        },
        "required": ["document", "phrase"],
    },
    needs=addon.READ,      # anyone who can read the workspace may run it
    produces="text",       # an answer on the screen, no new document
    uses_model=False,      # a promise Syntext holds it to
    translations={
        "fr": {"title": "Trouver chaque mention",
               "description": "Liste chaque endroit où un nom ou une expression apparaît. Sans modèle d’IA.",
               "fields": {"document": {"title": "Document"}, "phrase": {"title": "Nom ou expression"}}},
    },
)
async def mentions(job: addon.Job, inputs: Dict) -> None:
    document = await addon.documents.get(job, inputs["document"])
    await job.progress(1, 2, f"Reading {document['name']}")
    found = find(await addon.documents.pages(job, document["id"]), inputs["phrase"])
    await job.progress(2, 2, "Listing the mentions")
    page = f"/addons/{NAME}/static/page.html?workspace={job.workspace_id}&phrase={quote(inputs['phrase'])}"
    count = "1 mention" if len(found) == 1 else f"{len(found)} mentions"
    shown = f" The first {MOST} are below." if len(found) > MOST else ""
    await addon.results.save_text(
        job,
        title=document["name"],
        text=f"{count}.{shown} [Look in every document]({page})",
        passages=[{**m, "file_id": document["id"], "file_name": document["name"]} for m in found[:MOST]],
    )


# --- The page: your own screen, and the tool it asks --------------------------------

addon.page(NAME, "everywhere", title="Mentions everywhere", file="page.html",
           translations={"fr": {"title": "Mentions partout"}})


# quick: it answers the page straight away, with what it returns.
# listed=False: only the page runs it, so it is not in the Tools list.
@addon.tool(
    NAME, "overview",
    title="Mentions in every document",
    form={
        "type": "object",
        "properties": {"phrase": {"type": "string", "title": "Name or phrase", "minLength": 2, "maxLength": 100}},
        "required": ["phrase"],
    },
    quick=True,
    listed=False,
)
async def overview(lookup: addon.Lookup, inputs: Dict) -> Dict:
    documents = await addon.documents.in_workspace(lookup, lookup.workspace_id, limit=DOCUMENTS)
    rows = []
    for document in documents:
        found = find(await addon.documents.pages(lookup, document["id"]), inputs["phrase"])
        if found:
            rows.append({"id": document["id"], "name": document["name"], "count": len(found),
                         "page": found[0]["page"], "text": found[0]["text"]})
    return {"read": len(documents), "documents": sorted(rows, key=lambda r: -r["count"])}


def register(app) -> None:
    """Syntext calls this once, when the app starts."""
    addon.static(app, NAME, os.path.join(os.path.dirname(__file__), "static"))
