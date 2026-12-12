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

Who sees a tool: people allowed `needs` in the workspace, on a device listed in
`devices`. Running one checks the same again on the server, checks every value
against the schema, and checks a picked document is in this workspace and of an
accepted type. Nothing from the browser is trusted.

Translations: `translations={"fr": {"title": ..., "description": ...,
"fields": {"sheet": {"title": ..., "description": ...}}}}`. Without them the
tool's own words show as written.
"""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from fastapi import HTTPException, status
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from sqlalchemy import text

from api.addon import jobs
from api.addon.context import DEVICE_KINDS, READ, UPLOAD, Context, check_name, not_found
from api.core.permissions import Capability

PRODUCES = ("draft", "file", "nothing")
DOCUMENT = "document"
MAX_FIELDS = 20
RECENT_RUNS = 10

_FIELD_KEYS = {
    "string": {"type", "title", "description", "default", "enum", "maxLength", "minLength"},
    "number": {"type", "title", "description", "default", "minimum", "maximum"},
    "integer": {"type", "title", "description", "default", "minimum", "maximum", "format", "accept"},
    "boolean": {"type", "title", "description", "default"},
}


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

    @property
    def documents(self) -> Dict[str, List[str]]:
        """The fields that pick a document, with the types each accepts."""
        return {key: [a.lower() for a in field.get("accept", [])]
                for key, field in self.form["properties"].items()
                if field.get("format") == DOCUMENT}


_tools: Dict[str, ToolSpec] = {}


def _check_form(where: str, form: Dict[str, Any]) -> Dict[str, Any]:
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
            raise ValueError(f"{where}: field {key} must be a string, number, integer or boolean")
        extra = set(field) - _FIELD_KEYS[kind]
        if extra:
            raise ValueError(f"{where}: field {key} has {sorted(extra)}, which Syntext cannot draw")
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
         needs: Capability = UPLOAD, produces: str = "draft", devices: Sequence[str] = DEVICE_KINDS,
         time_limit: int = jobs.DEFAULT_TIME_LIMIT, translations: Optional[Dict[str, Any]] = None,
         listed: bool = True):
    """Declare a tool for the Tools menu. The function is its job: (job, inputs).

    listed=False keeps a tool out of the menu when it has its own place in the
    app, as Write has in the composer. It still runs through the same address.
    """
    where = f"Tool {addon}.{name}"
    if not title or len(title) > 60:
        raise ValueError(f"{where}: title must be 1 to 60 characters")
    if produces not in PRODUCES:
        raise ValueError(f"{where}: produces must be one of {PRODUCES}")
    if not devices or set(devices) - set(DEVICE_KINDS):
        raise ValueError(f"{where}: devices must be from {DEVICE_KINDS}")
    checked = _check_form(where, form or {"type": "object", "properties": {}})
    declare_job = jobs.job(addon, name, needs=needs, time_limit=time_limit)

    def register(func):
        declare_job(func)
        _tools[f"{addon}.{name}"] = ToolSpec(addon, name, title, description[:300], checked, needs,
                                            produces, tuple(devices), translations or {}, listed)
        return func
    return register


def _shows_on(spec: ToolSpec, ctx: Context) -> bool:
    # A device that did not say (an old app, a script) sees everything rather
    # than nothing.
    return ctx.device.kind not in DEVICE_KINDS or ctx.device.kind in spec.devices


def _public(spec: ToolSpec) -> Dict[str, Any]:
    form = {k: v for k, v in spec.form.items() if k != "additionalProperties"}
    return {"addon": spec.addon, "name": spec.name, "title": spec.title, "description": spec.description,
            "form": form, "produces": spec.produces, "translations": spec.translations}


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


async def run(ctx: Context, workspace_id: int, addon: str, name: str, inputs: Any) -> str:
    """Check a filled-in form on the server and start the tool's job. Returns the job id."""
    spec = _tools.get(f"{addon}.{name}")
    if spec is None:
        raise not_found("tool")
    await ctx.require(spec.needs, workspace_id)
    if not _shows_on(spec, ctx):
        raise _refuse("This tool works on a computer.")
    if not isinstance(inputs, dict):
        raise _refuse("Fill in the form.")
    errors = sorted(Draft202012Validator(spec.form).iter_errors(inputs), key=lambda e: list(e.path))
    if errors:
        error = errors[0]
        field = error.path[0] if error.path else None
        label = spec.form["properties"].get(field, {}).get("title", field) if field else None
        if error.validator == "required":
            missing = error.message.split("'")[1] if "'" in error.message else ""
            label = spec.form["properties"].get(missing, {}).get("title", missing)
            raise _refuse(f"Fill in {label}.")
        raise _refuse(f"Check {label}." if label else "Check the form.")
    for key, accept in spec.documents.items():
        if key not in inputs:
            continue
        record = await ctx.store.file_repo.get_file_by_id(int(inputs[key]))
        if not record or record.get("workspace_id") != int(workspace_id) or not await ctx.can(READ, workspace_id):
            raise _refuse("Pick a document from this workspace.")
        if accept and os.path.splitext(record.get("file_name") or "")[1].lower() not in accept:
            raise _refuse(f"Pick a {', '.join(accept)} document.")
    return await jobs.start(ctx, addon, name, workspace_id, inputs)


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
        public = jobs._public(dict(row))
        public["started_by_name"] = row["username"]
        public["mine"] = row["user_id"] == ctx.user_id
        out.append(public)
    return out[:RECENT_RUNS]


def declared() -> List[str]:
    return sorted(_tools)


__all__ = ["available", "declared", "recent", "run", "tool"]
