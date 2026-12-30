"""Syntext's own tools are built on the add-on toolbox alone (api/builtin).

That is the proof the contract is real (step 5, 2026-12-12): if Write can be
written with nothing but `api.addon`, so can anyone's tool. The import check
reads the source, so a shortcut into Syntext's internals fails here first.
"""
import ast
import pathlib
import sys

import pytest

import api.builtin  # noqa: F401  declares Write, as the app and the worker do
from api import addon
from api.addon import tools

pytestmark = pytest.mark.asyncio(loop_scope="session")

BUILTIN = pathlib.Path(__file__).resolve().parent.parent / "builtin"
# What a built-in tool may import besides the toolbox: Python itself, and
# FastAPI's HTTPException for a refusal in Syntext's own words.
ALLOWED = {"api.addon", "api", "api.builtin", "fastapi", "__future__"}


def _imports(path):
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            yield node.module or ""


@pytest.mark.parametrize("path", sorted(BUILTIN.glob("*.py")), ids=lambda p: p.name)
def test_a_builtin_tool_uses_only_the_toolbox(path):
    for module in _imports(path):
        top = module.split(".")[0]
        if top in sys.stdlib_module_names or module in ALLOWED or module.startswith("api.builtin"):
            continue
        if module == "api" and path.name != "__init__.py":
            continue  # `from api import addon`
        pytest.fail(f"{path.name} imports {module}; built-in tools use only api.addon")


async def test_write_is_declared_but_not_in_the_tools_menu(store, tenant):
    assert "syntext.write" in tools.declared()
    ws = await tenant.workspace("Menu")
    ctx = addon.Context(user_id=tenant.owner, language=None, device=addon.Device(kind="desktop"), store=store)
    assert all((t["addon"], t["name"]) != ("syntext", "write") for t in await tools.available(ctx, ws)), (
        "Write lives in the composer; listing it in the Tools menu puts it in two places"
    )


async def test_write_runs_do_not_appear_in_the_tools_list(store, tenant):
    """A free install has no tools. Writing a document must not make a Tools
    section appear with Write's runs in it."""
    from api.addon import jobs
    ws = await tenant.workspace("Quiet")
    ctx = addon.Context(user_id=tenant.owner, language=None, device=addon.Device(kind="desktop"), store=store)
    job_id = await jobs.start(ctx, "syntext", "write", ws, {"request": "an SOP"})
    try:
        assert await tools.recent(ctx, ws) == []
    finally:
        await jobs.stop(ctx, job_id)


async def test_listed_tools_speak_every_interface_language():
    """Their titles sit in the same list as Chat and Find, which are translated."""
    # The files in frontend/src/i18n/locales, which the API image does not carry.
    locales = ("de", "es", "fr", "it", "ko", "nl", "pt", "ru", "vi", "zh")
    for key in ("syntext.summarize", "syntext.tidy", "syntext.fill_template"):
        spec = tools._tools[key]
        fields = set(spec.form["properties"]) | set((spec.settings or {}).get("properties", {}))
        for language in locales:
            words = spec.translations[language]
            assert words["title"] and words["description"] and fields <= set(words["fields"]), (key, language)
