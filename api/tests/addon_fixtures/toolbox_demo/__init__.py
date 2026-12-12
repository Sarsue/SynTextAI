"""A whole add-on built with the toolbox and nothing else from Syntext.

test_addon_toolbox.py checks that it imports only api.addon, then drives it:
read a document, ask the model, save a draft, remember a setting.
"""
from api import addon

NAME = "toolbox_demo"
router = addon.router(NAME)


@router.post("/workspaces/{workspace_id}/files/{file_id}/summary")
async def summarise(workspace_id: int, file_id: int, ctx: addon.Context = addon.signed_in):
    document = await addon.documents.get(ctx, file_id)
    if document["workspace_id"] != workspace_id:
        return {"error": "That document is in another workspace"}
    pages = await addon.documents.pages(ctx, file_id)
    text = "\n\n".join(p["text"] for p in pages)
    words = 40 if ctx.device.small_screen else 150
    summary = await addon.models.ask(ctx, f"Summarise in {words} words:\n\n{text}")
    draft_id = await addon.results.save_draft(
        ctx, workspace_id, title=f"Summary of {document['name']}", content=summary, made_by="Toolbox demo",
    )
    await addon.settings.put(ctx, NAME, "last_summary", draft_id, workspace_id=workspace_id)
    return {"draft_id": draft_id, "device": ctx.device.kind, "language": ctx.language}


def register(app):
    app.include_router(router)
