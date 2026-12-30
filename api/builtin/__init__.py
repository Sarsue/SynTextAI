"""Syntext's own tools, built on the add-on toolbox like any add-on.

Step 5 of add-on contract v1 (Osas, 2026-12-12): if Syntext's own features can
be built from the toolbox alone, the contract is real, and every gap they find
is filled for add-ons too. test_builtin_tools.py fails if a module here imports
anything from Syntext except `api.addon`.

Imported by the app (api/app.py) and the worker (api/workers/worker.py), so the
tools are declared in both, as an add-on's are.
"""
from api.builtin import chat, fill_template, summarize, tidy, translate, translate_video, write  # noqa: F401
