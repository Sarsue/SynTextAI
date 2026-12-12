"""The add-on toolbox: the only part of Syntext an add-on uses. Contract 1.

Approved by Osas, 2026-12-12 (step 2 of add-on contract v1). An add-on writes

    from api import addon

and imports nothing else from Syntext. Everything behind this package may
change between releases; what this package offers changes only with a new
contract number, and core/addons.py refuses an add-on built for a contract it
does not support.

What it offers:

    addon.router(name)            web addresses under /addons/<name>/api,
                                  locked to signed-in people (public=True to open)
    addon.static(app, name, dir)  files under /addons/<name>/static
    addon.signed_in               the Context of the person calling a route
    addon.Context                 who, their language, their device, and can()/require()
    addon.documents               list, read by page, transcripts, the original file
    addon.search                  search a workspace, passages with their sources
    addon.models                  ask the install's own AI model
    addon.results                 save a draft or a file into a workspace
    addon.settings                the add-on's own settings, per install or workspace
    addon.database                the add-on's own tables, named addon_<name>_...
    addon.READ, UPLOAD, DELETE, EDIT_WORKSPACE    what a person may do

The rule that makes it safe for a company's data: every helper checks
permission itself, on every call, against the database as it is now. Nothing
hands an add-on a list to keep. A person removed from a workspace is refused on
the next call, even inside a tool that is still running.

What it does not do: contain an add-on. An add-on is trusted code with the
app's full reach (core/addons.py). The toolbox makes add-ons steady to write
and keeps them working across releases; it is not a sandbox.

Background jobs and events come with step 3, because they need the worker.
"""
from api.addon.context import (
    DELETE,
    EDIT_WORKSPACE,
    READ,
    UPLOAD,
    Context,
    Device,
    router,
    signed_in,
    static,
)
from api.addon import database, documents, models, results, search, settings

CONTRACT = 1

__all__ = [
    "CONTRACT",
    "Context",
    "Device",
    "DELETE",
    "EDIT_WORKSPACE",
    "READ",
    "UPLOAD",
    "database",
    "documents",
    "models",
    "results",
    "router",
    "search",
    "settings",
    "signed_in",
    "static",
]
