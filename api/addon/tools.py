"""Tools: what an add-on offers people in a workspace's Tools menu.

Approved by Osas, 2026-12-12 (step 4 of add-on contract v1). A tool is a job
(api/addon/jobs.py) with a title, a description and a form. Syntext draws the
form from the tool's JSON Schema, so a simple tool needs no screens of its own.

    @addon.tool("expense_presort", "sort",
                title="Sort expenses",
                description="Suggests a category for each line, for your accountant.",
                form={"type": "object",
                      "properties": {
                          "sheet": {"type": "integer", "format": "document",
                                    "title": "Spreadsheet", "accept": [".xlsx", ".csv"]},
                          "country": {"type": "string", "title": "Country",
                                      "enum": ["Canada", "United States"]}},
                      "required": ["sheet"]},
                needs=addon.UPLOAD, produces="file")
    async def sort(job: addon.Job, inputs: dict):
        ...

The fields a form may have, in version 1:
    text            {"type": "string"}, with maxLength, minLength, default
    a choice        {"type": "string", "enum": [...]}
    number          {"type": "number"} or {"type": "integer"}, with minimum, maximum
    yes or no       {"type": "boolean"}
    a document      {"type": "integer", "format": "document", "accept": [".xlsx"]}:
                    one document in this workspace, optionally only those types
    a list of text  {"type": "array", "items": {"type": "string"}}, with maxItems:
                    drawn as one line per item

Settings and recipes (step 6, 2026-12-12): behaviour people tune without code.
    settings=       a second schema, in the same format (no document fields),
                    saved per workspace by people who may edit it. The job
                    reads job.settings: the defaults with what was saved on
                    top, fixed when the run started.
    recipes         a filled-in form saved under a name ("Monthly card
                    statement for my accountant"), without its document
                    fields, so next month someone picks the recipe and the new
                    file. Saved and deleted by people who may edit the
                    workspace; used by anyone who may run the tool.

Quick tools (2026-12-13): quick=True answers in the same request, with no job
    behind it, for a lookup a page makes while someone types. Same form, same
    checks, same address. It gets a Lookup instead of a Job. What it returns
    goes to the page that asked; results.save_text shows on the screen. Nothing
    is kept, so it is not in the recent runs or History. It runs inside the app
    with every other request, so it has seconds, not minutes, and no AI model.

Who sees a tool: people allowed `needs` in the workspace, on a device listed in
`devices`. Running one checks the same again on the server, checks every value
against the schema, and checks a picked document is in this workspace and of an
accepted type. Nothing from the browser is trusted.

Translations: `translations={"fr": {"title": ..., "description": ...,
"fields": {"sheet": {"title": ..., "description": ...}}}}`. Without them the
tool's own words show as written.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import os
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from fastapi import HTTPException, status
from fastapi.encoders import jsonable_encoder
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from sqlalchemy import text

from api.addon import jobs
from api.addon.context import DEVICE_KINDS, EDIT_WORKSPACE, READ, UPLOAD, Context, check_name, not_found
from api.core.permissions import Capability

logger = logging.getLogger(__name__)

PRODUCES = ("text", "draft", "file", "nothing")
DOCUMENT = "document"
MAX_FIELDS = 20
RECENT_RUNS = 10
QUICK_TIME_LIMIT = 10
MAX_QUICK_TIME_LIMIT = 30
MAX_QUICK_PER_PERSON = 5      # at once, like jobs

_FIELD_KEYS = {
    "string": {"type", "title", "description", "default", "enum", "maxLength", "minLength"},
    "number": {"type", "title", "description", "default", "minimum", "maximum"},
    "integer": {"type", "title", "description", "default", "minimum", "maximum", "format", "accept"},
    "boolean": {"type", "title", "description", "default"},
    "array": {"type", "title", "description", "default", "items", "maxItems"},
}
MAX_LIST_ITEMS = 50
MAX_RECIPES = 30
SETTINGS_KEY = "tool.{name}.settings"
RECIPES_KEY = "tool.{name}.recipes"


@dataclass
class ToolSpec:
    addon: str
    name: str
    title: str
    description: str
    form: Dict[str, Any]
    needs: Capability
    produces: str
    devices: tuple
    translations: Dict[str, Any]
    listed: bool = True
    settings: Optional[Dict[str, Any]] = None
    uses_model: bool = True
    # A quick tool's function and its seconds; a job's are in jobs.JobSpec.
    quick: Optional[Callable[..., Awaitable[Any]]] = None
    time_limit: int = QUICK_TIME_LIMIT

    @property
    def documents(self) -> Dict[str, List[str]]:
        """The fields that pick a document, with the types each accepts."""
        return {key: [a.lower() for a in field.get("accept", [])]
                for key, field in self.form["properties"].items()
                if field.get("format") == DOCUMENT}


@dataclass
class Lookup(Context):
    """What a quick tool runs with: a Context with the workspace it was asked in.

    Shaped like a Job where that makes sense, so a tool that grows slow becomes a
    job by dropping quick=True. Nobody watches it, so progress() does nothing.
    """
    workspace_id: int = 0
    settings: Dict[str, Any] = field(default_factory=dict)
    uses_model: bool = False
    saves_documents: bool = False
    text: Optional[Dict[str, Any]] = None

    async def progress(self, done: int, total: Optional[int] = None, message: str = "") -> None:
        pass

    async def check_stopped(self) -> None:
        pass

    async def record_text(self, text: Dict[str, Any]) -> None:
        self.text = text


_tools: Dict[str, ToolSpec] = {}
_answering: Counter = Counter()      # quick tools running now, by person


def _check_form(where: str, form: Dict[str, Any], documents: bool = True) -> Dict[str, Any]:
    """Refuse a form Syntext cannot draw, when the add-on loads, not when someone opens it."""
    if not isinstance(form, dict) or form.get("type") != "object" or not isinstance(form.get("properties"), dict):
        raise ValueError(f"{where}: form must be a JSON Schema object with properties")
    if set(form) - {"type", "properties", "required"}:
        raise ValueError(f"{where}: form may only have type, properties and required")
    if len(form["properties"]) > MAX_FIELDS:
        raise ValueError(f"{where}: at most {MAX_FIELDS} fields")
    for key, field in form["properties"].items():
        check_name(key)
        kind = field.get("type") if isinstance(field, dict) else None
        if kind not in _FIELD_KEYS:
            raise ValueError(f"{where}: field {key} must be a string, number, integer, boolean or array")
        extra = set(field) - _FIELD_KEYS[kind]
        if extra:
            raise ValueError(f"{where}: field {key} has {sorted(extra)}, which Syntext cannot draw")
        if kind == "array":
            items = field.get("items")
            if not isinstance(items, dict) or items.get("type") != "string" or set(items) - {"type", "maxLength"}:
                raise ValueError(f"{where}: field {key}: a list holds text: items {{\"type\": \"string\"}}")
            if not 1 <= int(field.get("maxItems", MAX_LIST_ITEMS)) <= MAX_LIST_ITEMS:
                raise ValueError(f"{where}: field {key}: maxItems is 1 to {MAX_LIST_ITEMS}")
            field.setdefault("maxItems", MAX_LIST_ITEMS)
        if field.get("format") == DOCUMENT and not documents:
            raise ValueError(f"{where}: field {key}: settings cannot pick a document")
        if "format" in field and field["format"] != DOCUMENT:
            raise ValueError(f"{where}: field {key}: the only format is \"document\"")
        if "accept" in field and (field.get("format") != DOCUMENT or not all(
                isinstance(a, str) and a.startswith(".") for a in field["accept"])):
            raise ValueError(f"{where}: field {key}: accept is a list like [\".xlsx\"] on a document field")
        if "enum" in field and not (field["enum"] and all(isinstance(v, str) for v in field["enum"])):
            raise ValueError(f"{where}: field {key}: enum must list text choices")
    for key in form.get("required", []):
        if key not in form["properties"]:
            raise ValueError(f"{where}: required field {key} is not in properties")
    checked = copy.deepcopy(form)
    checked["additionalProperties"] = False
    try:
        Draft202012Validator.check_schema(checked)
    except SchemaError as exc:
        raise ValueError(f"{where}: form is not valid JSON Schema: {exc.message}") from exc
    return checked


def tool(addon: str, name: str, *, title: str, description: str = "", form: Optional[Dict[str, Any]] = None,
         needs: Optional[Capability] = None, produces: Optional[str] = None, devices: Sequence[str] = DEVICE_KINDS,
         time_limit: Optional[int] = None, translations: Optional[Dict[str, Any]] = None,
         listed: bool = True, settings: Optional[Dict[str, Any]] = None, uses_model: bool = True,
         quick: bool = False):
    """Declare a tool for the Tools menu. The function is its job: (job, inputs).

    listed=False keeps a tool out of the menu when it has its own place in the
    app, as Write has in the composer. It still runs through the same address.

    uses_model=False promises the tool never asks the AI model, so it costs
    nothing to run. People see it, and addon.models refuses the job if it tries.

    quick=True answers straight away: (lookup, inputs), up to 10 seconds unless
    time_limit says more (30 at most), and never the AI model. It needs READ
    and produces text unless told otherwise; a job needs UPLOAD and makes a draft.
    """
    from api.addon import pages

    where = f"Tool {addon}.{name}"
    if f"{addon}.{name}" in pages.declared():
        raise ValueError(f"{where}: a page already has this name")
    needs = needs or (READ if quick else UPLOAD)
    produces = produces or ("text" if quick else "draft")
    if quick and produces not in ("text", "nothing"):
        raise ValueError(f"{where}: a quick tool produces text or nothing; saving a document is a job")
    seconds = int(time_limit or (QUICK_TIME_LIMIT if quick else jobs.DEFAULT_TIME_LIMIT))
    if quick and not 1 <= seconds <= MAX_QUICK_TIME_LIMIT:
        raise ValueError(f"{where}: a quick tool has 1 to {MAX_QUICK_TIME_LIMIT} seconds; longer work is a job")
    if not title or len(title) > 60:
        raise ValueError(f"{where}: title must be 1 to 60 characters")
    if produces not in PRODUCES:
        raise ValueError(f"{where}: produces must be one of {PRODUCES}")
    if not devices or set(devices) - set(DEVICE_KINDS):
        raise ValueError(f"{where}: devices must be from {DEVICE_KINDS}")
    checked = _check_form(where, copy.deepcopy(form or {"type": "object", "properties": {}}))
    checked_settings = _check_form(f"{where} settings", copy.deepcopy(settings), documents=False) if settings else None
    check_name(addon)
    check_name(name)
    declare_job = None if quick else jobs.job(addon, name, needs=needs, time_limit=seconds, uses_model=uses_model)

    def register(func):
        if declare_job:
            declare_job(func)
        _tools[f"{addon}.{name}"] = ToolSpec(addon, name, title, description[:300], checked, needs,
                                            produces, tuple(devices), translations or {}, listed,
                                            checked_settings, uses_model and not quick,
                                            func if quick else None, seconds)
        return func
    return register


def _shows_on(spec: ToolSpec, ctx: Context) -> bool:
    # A device that did not say (an old app, a script) sees everything rather
    # than nothing.
    return ctx.device.kind not in DEVICE_KINDS or ctx.device.kind in spec.devices


def _public(spec: ToolSpec) -> Dict[str, Any]:
    form = {k: v for k, v in spec.form.items() if k != "additionalProperties"}
    settings = ({k: v for k, v in spec.settings.items() if k != "additionalProperties"}
                if spec.settings else None)
    return {"addon": spec.addon, "name": spec.name, "title": spec.title, "description": spec.description,
            "form": form, "settings": settings, "produces": spec.produces, "translations": spec.translations,
            "uses_model": spec.uses_model, "quick": spec.quick is not None}


async def available(ctx: Context, workspace_id: int) -> List[Dict[str, Any]]:
    """The tools this person may run in the workspace, on the device they are holding."""
    await ctx.require(READ, workspace_id)
    out = []
    for key in sorted(_tools):
        spec = _tools[key]
        if spec.listed and _shows_on(spec, ctx) and await ctx.can(spec.needs, workspace_id):
            out.append(_public(spec))
    return out


def _refuse(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=message)


def _spec(addon: str, name: str) -> ToolSpec:
    spec = _tools.get(f"{addon}.{name}")
    if spec is None:
        raise not_found("tool")
    return spec


def _check_values(schema: Dict[str, Any], values: Any) -> None:
    """Refuse values that do not fit a form or settings schema, naming the field."""
    if not isinstance(values, dict):
        raise _refuse("Fill in the form.")
    errors = sorted(Draft202012Validator(schema).iter_errors(values), key=lambda e: list(e.path))
    if errors:
        error = errors[0]
        field = error.path[0] if error.path else None
        label = schema["properties"].get(field, {}).get("title", field) if field else None
        if error.validator == "required":
            missing = error.message.split("'")[1] if "'" in error.message else ""
            label = schema["properties"].get(missing, {}).get("title", missing)
            raise _refuse(f"Fill in {label}.")
        raise _refuse(f"Check {label}." if label else "Check the form.")


async def settings_for(ctx: Context, workspace_id: int, spec: ToolSpec) -> Dict[str, Any]:
    """The defaults with the workspace's saved settings on top. A saved value
    that no longer fits (the tool changed since) falls back to its default."""
    if not spec.settings:
        return {}
    from api.addon import settings as stored

    out = {k: copy.deepcopy(f["default"]) for k, f in spec.settings["properties"].items() if "default" in f}
    saved = await stored.get(ctx, spec.addon, SETTINGS_KEY.format(name=spec.name),
                             workspace_id=workspace_id, default={}) or {}
    for key, value in saved.items():
        if key in spec.settings["properties"]:
            one = {"type": "object", "properties": {key: spec.settings["properties"][key]}}
            if not list(Draft202012Validator(one).iter_errors({key: value})):
                out[key] = value
    return out


async def get_settings(ctx: Context, workspace_id: int, addon: str, name: str) -> Dict[str, Any]:
    spec = _spec(addon, name)
    await ctx.require(spec.needs, workspace_id)
    return {"values": await settings_for(ctx, workspace_id, spec),
            "can_change": await ctx.can(EDIT_WORKSPACE, workspace_id)}


async def put_settings(ctx: Context, workspace_id: int, addon: str, name: str, values: Any) -> Dict[str, Any]:
    from api.addon import settings as stored

    spec = _spec(addon, name)
    if not spec.settings:
        raise _refuse("This tool has no settings.")
    _check_values({**spec.settings, "required": []}, values)
    await stored.put(ctx, spec.addon, SETTINGS_KEY.format(name=spec.name), values, workspace_id=workspace_id)
    return await settings_for(ctx, workspace_id, spec)


async def recipes(ctx: Context, workspace_id: int, addon: str, name: str) -> List[Dict[str, Any]]:
    from api.addon import settings as stored

    spec = _spec(addon, name)
    await ctx.require(spec.needs, workspace_id)
    return await stored.get(ctx, spec.addon, RECIPES_KEY.format(name=spec.name),
                            workspace_id=workspace_id, default=[]) or []


async def save_recipe(ctx: Context, workspace_id: int, addon: str, name: str,
                      title: Any, inputs: Any) -> Dict[str, Any]:
    """Save a filled-in form under a name. Document fields are left out: a
    recipe is reused with next month's file. The same name replaces."""
    import datetime as dt
    import uuid

    from api.addon import settings as stored

    spec = _spec(addon, name)
    await ctx.require(EDIT_WORKSPACE, workspace_id)
    title = (title or "").strip() if isinstance(title, str) else ""
    if not 1 <= len(title) <= 80:
        raise _refuse("Give the recipe a name, up to 80 characters.")
    if not isinstance(inputs, dict):
        raise _refuse("Fill in the form.")
    kept = {k: v for k, v in inputs.items() if k not in spec.documents}
    _check_values({**spec.form, "required": [r for r in spec.form.get("required", []) if r not in spec.documents]},
                  kept)
    saved = [r for r in await recipes(ctx, workspace_id, addon, name) if r.get("title", "").lower() != title.lower()]
    if len(saved) >= MAX_RECIPES:
        raise _refuse(f"A tool can keep {MAX_RECIPES} recipes. Delete one first.")
    recipe = {"id": uuid.uuid4().hex[:12], "title": title, "inputs": kept,
              "saved_by": ctx.user_id, "saved_at": dt.datetime.now(dt.timezone.utc).isoformat()}
    await stored.put(ctx, spec.addon, RECIPES_KEY.format(name=spec.name), saved + [recipe], workspace_id=workspace_id)
    return recipe


async def delete_recipe(ctx: Context, workspace_id: int, addon: str, name: str, recipe_id: str) -> None:
    from api.addon import settings as stored

    spec = _spec(addon, name)
    await ctx.require(EDIT_WORKSPACE, workspace_id)
    saved = await recipes(ctx, workspace_id, addon, name)
    left = [r for r in saved if r.get("id") != recipe_id]
    if len(left) == len(saved):
        raise not_found("recipe")
    await stored.put(ctx, spec.addon, RECIPES_KEY.format(name=spec.name), left or None, workspace_id=workspace_id)


def is_quick(addon: str, name: str) -> bool:
    return _spec(addon, name).quick is not None


async def _check_run(ctx: Context, workspace_id: int, spec: ToolSpec, inputs: Any) -> None:
    """Everything checked before a tool runs: the person, the device, the form, the documents."""
    await ctx.require(spec.needs, workspace_id)
    if not _shows_on(spec, ctx):
        raise _refuse("This tool works on a computer.")
    _check_values(spec.form, inputs)
    from api import privacy

    # A person's own words in the form (a Write request, a purpose) go to the
    # AI model; a detail the company refuses to send stops the run here.
    if spec.uses_model:
        words = [v for v in inputs.values() if isinstance(v, str)]
        words += [x for v in inputs.values() if isinstance(v, list) for x in v if isinstance(x, str)]
        await privacy.check_words("\n".join(words))
    for key, accept in spec.documents.items():
        if key not in inputs:
            continue
        record = await ctx.store.file_repo.get_file_by_id(int(inputs[key]))
        if not record or record.get("workspace_id") != int(workspace_id) or not await ctx.can(READ, workspace_id):
            raise _refuse("Pick a document from this workspace.")
        if accept and os.path.splitext(record.get("file_name") or "")[1].lower() not in accept:
            raise _refuse(f"Pick a {', '.join(accept)} document.")


async def run(ctx: Context, workspace_id: int, addon: str, name: str, inputs: Any) -> str:
    """Check a filled-in form on the server and start the tool's job. Returns the job id."""
    spec = _spec(addon, name)
    if spec.quick:
        raise ValueError(f"{addon}.{name} is a quick tool: use tools.answer()")
    await _check_run(ctx, workspace_id, spec, inputs)
    return await jobs.start(ctx, addon, name, workspace_id, inputs,
                            settings=await settings_for(ctx, workspace_id, spec))


async def answer(ctx: Context, workspace_id: int, addon: str, name: str, inputs: Any) -> Dict[str, Any]:
    """Check the form and run a quick tool here and now. Returns what it
    returned ("answer") and what it saved with results.save_text ("text")."""
    spec = _spec(addon, name)
    if not spec.quick:
        raise ValueError(f"{addon}.{name} is a job: use tools.run()")
    if _answering[ctx.user_id] >= MAX_QUICK_PER_PERSON:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="You already have several tools running. Wait for one to finish.")
    _answering[ctx.user_id] += 1
    try:
        await _check_run(ctx, workspace_id, spec, inputs)
        lookup = Lookup(user_id=ctx.user_id, language=ctx.language, device=ctx.device, store=ctx.store,
                        workspace_id=int(workspace_id), settings=await settings_for(ctx, workspace_id, spec))
        try:
            said = jsonable_encoder(await asyncio.wait_for(spec.quick(lookup, inputs), timeout=spec.time_limit))
        except HTTPException:
            raise           # a refusal, in words for people
        except asyncio.TimeoutError as exc:
            logger.warning("Quick tool %s.%s passed its %s seconds", addon, name, spec.time_limit)
            raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=jobs._plain_error(exc)) from exc
        except Exception as exc:
            logger.exception("Quick tool %s.%s failed", addon, name)
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                                detail=jobs._plain_error(exc)) from exc
        return {"answer": said, "text": lookup.text}
    finally:
        _answering[ctx.user_id] -= 1
        if not _answering[ctx.user_id]:
            del _answering[ctx.user_id]


async def recent(ctx: Context, workspace_id: int) -> List[Dict[str, Any]]:
    """The workspace's latest tool runs, for everyone who may read it: who ran
    what, when, and how it went, so a team does not run the same thing twice."""
    await ctx.require(READ, workspace_id)
    async with ctx.store.agent_run_repo.get_async_session() as session:
        rows = (await session.execute(
            text("SELECT r.id, r.status, r.payload, r.result, r.user_id, r.workspace_id, r.last_error, "
                 "r.attempts, r.created_at, r.finished_at, u.username "
                 "FROM agent_runs r LEFT JOIN users u ON u.id = r.user_id "
                 "WHERE r.run_type = :t AND r.workspace_id = :w ORDER BY r.created_at DESC LIMIT :n"),
            {"t": jobs.RUN_TYPE, "w": int(workspace_id), "n": RECENT_RUNS * 3})).mappings().all()
    out = []
    for row in rows:
        payload = row["payload"] or {}
        spec = _tools.get(f"{payload.get('addon')}.{payload.get('job')}")
        # Runs of tools with their own place in the app (Write) show there,
        # not here; otherwise a free install with no tools would grow a Tools
        # section the first time someone wrote a document.
        if spec is not None and not spec.listed:
            continue
        public = jobs._public(dict(row), ctx.user_id)
        public["started_by_name"] = row["username"]
        public["mine"] = row["user_id"] == ctx.user_id
        out.append(public)
    return out[:RECENT_RUNS]


def declared() -> List[str]:
    return sorted(_tools)


__all__ = ["Lookup", "answer", "available", "declared", "delete_recipe", "get_settings", "is_quick", "put_settings", "recent", "recipes",
           "run", "save_recipe", "settings_for", "tool"]
