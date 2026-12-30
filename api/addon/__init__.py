"""The add-on toolbox: the only part of Syntext an add-on uses. Contract 2.

An add-on writes

    from api import addon

and imports nothing else from Syntext. Everything behind this package may
change between releases; what this package offers changes only with a new
contract number, and core/addons.py refuses an add-on built for a contract it
does not support.

What it offers:

    addon.tool(...)               a tool in the workspace's Tools menu: a function
                                  with a form. It runs on the worker, can be
                                  watched and stopped, and gets an addon.Job
    addon.Job                     who, where, progress(), check_stopped(), settings
    addon.Stopped                 raised inside a tool when someone pressed stop
    addon.tools.run               start a tool from code; addon.jobs.get and
                                  addon.jobs.stop follow and stop it
    addon.page(...)               one of the add-on's own pages, listed beside the tools
    addon.router(name)            web addresses under /addons/<name>/api, signed in only
    addon.static(app, name, dir)  files under /addons/<name>/static
    addon.signed_in               the Context of the person calling a route
    addon.Context                 who, their language, their device, can() and require()
    addon.documents               list, read by page, transcripts, the original file
    addon.search                  search a workspace, passages with their sources
    addon.answers                 ask a question of a workspace, with citations
    addon.conversations           read a chat in the workspace
    addon.models                  ask the install's own AI model, about words or pictures
    addon.checks                  make something, check it, and make it again until it is right
    addon.translation             translate words, pictures and speech, with every number checked
    addon.media                   hear a recording, tell its speakers apart, speak, make a new video
    addon.subtitles               cut sentences into subtitles, as a file or on the picture
    addon.template                find the blanks in a Word template, and fill them
    addon.results                 save a draft or a file into a workspace
    addon.settings                the add-on's own settings, per install or workspace

What a person needs, wherever it is asked (needs=, can(), require()), is a
word: "read", "upload", "delete" or "edit".

Contract 2 (2026-12-17) is contract 1 made smaller: the permission constants
became words, and document events, add-on tables and public routers were taken
out. None had a user. Contract 1 add-ons still load (core/addons.py), and
syntextai.com's supporters add-on, which uses none of them, is one.

The rule that makes it safe for a company's data: every helper checks
permission itself, on every call, against the database as it is now. Nothing
hands an add-on a list to keep. A person removed from a workspace is refused on
the next call, even inside a tool that is still running.

What it does not do: contain an add-on. An add-on is trusted code with the
app's full reach (core/addons.py). The toolbox makes add-ons steady to write
and keeps them working across releases; it is not a sandbox.
"""
from api.addon.context import Context, Device, router, signed_in, static
from api.addon import answers, checks, conversations, documents, jobs, media, models, pages, results, search, settings, subtitles, template, tools, translation
from api.addon.jobs import Job, Stopped
from api.addon.pages import page
from api.addon.tools import tool

CONTRACT = 2

__all__ = [
    "CONTRACT", "Context", "Device", "Job", "Stopped",
    "answers", "checks", "conversations", "documents", "jobs", "media", "models", "page", "pages",
    "results", "router", "search", "settings", "signed_in", "static", "subtitles", "template", "tool", "tools", "translation",
]
