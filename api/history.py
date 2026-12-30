"""Tool history: one person's own work in a workspace, newest first.

Approved by Osas, 2026-12-12 ("chat history becomes tool history"). Chats,
Find searches and every tool run (documents written, summaries, tidied sheets,
and any plug-in's tools) are one list, because they are all tools to the
person using them.

PRIVATE. Every query here is bound to the caller's user id. What colleagues ran
is shown under each tool instead (api/addon/tools.py, `recent`), where private
text is hidden from them.

Nothing is copied into a history table. A chat is its conversation, a tool run
is its agent_runs row, and a search is an agent_runs row that was never queued
(run_type "search", already succeeded). So a plug-in's runs appear with no work
from its author, and deleting a workspace or a person removes their history.

A search keeps its words, not its results. Opening it searches again, so it can
never show a passage from a document that was deleted or closed to this person.
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import text

from api.addon import jobs, tools
from api.addon.context import READ, Context, not_found

logger = logging.getLogger(__name__)

SEARCH_RUN = "search"
MAX_ITEMS = 500
# Older searches than this many, per person and workspace, are dropped when a
# new one is saved. A search is seconds of work, not something to archive.
MAX_SEARCHES = 200
TITLE_CHARS = 140

# The three tools with their own screens keep the short keys the app uses.
_OWN_SCREENS = {"syntext.chat": "chat", "syntext.write": "write"}
_JOB_KEYS = {short: full for full, short in _OWN_SCREENS.items()}

_CHATS = """
    SELECT 'chat' AS kind, h.id::text AS id, 'chat' AS tool, m.last AT TIME ZONE 'UTC' AS at,
           'succeeded' AS status, COALESCE(q.content, h.title) AS words, NULL::jsonb AS payload, NULL::jsonb AS result
    FROM chat_histories h
    JOIN (SELECT c.id, max(x.timestamp) AS last, min(x.id) FILTER (WHERE x.sender = 'user') AS first
          FROM chat_histories c JOIN messages x ON x.chat_history_id = c.id
          WHERE c.user_id = :u GROUP BY c.id) m ON m.id = h.id AND m.last IS NOT NULL
    LEFT JOIN messages q ON q.id = m.first
    WHERE h.user_id = :u AND (h.workspace_id = :w OR h.workspace_id IS NULL)
"""
# A chat with no workspace predates workspaces, or was started by the old New
# chat button, which forgot to say where. It is still this person's own.

_RUNS = """
    SELECT CASE WHEN r.run_type = :search THEN 'search' ELSE 'run' END AS kind, r.id::text AS id,
           CASE WHEN r.run_type = :search THEN 'find'
                ELSE (r.payload->>'addon') || '.' || (r.payload->>'job') END AS tool,
           r.created_at AS at, r.status, r.payload->>'query' AS words, r.payload, r.result
    FROM agent_runs r
    WHERE r.user_id = :u AND r.workspace_id = :w AND r.run_type IN (:job, :search)
      AND NOT (r.run_type = :job AND r.payload->>'addon' = 'syntext' AND r.payload->>'job' = 'chat')
"""
# syntext.chat is Chat as a plug-in calls it: a question with no conversation
# behind it, so there would be nothing to open.


def _short(words: Optional[str]) -> str:
    words = " ".join(str(words or "").split())
    return words if len(words) <= TITLE_CHARS else words[:TITLE_CHARS].rstrip() + "…"


async def mine(ctx: Context, workspace_id: int, tool: Optional[str] = None, limit: int = 50) -> Dict[str, Any]:
    """The caller's own history here, newest first. `tool` keeps one tool's, or one group's."""
    await ctx.require(READ, workspace_id)
    limit = max(1, min(int(limit), MAX_ITEMS))
    params: Dict[str, Any] = {"u": ctx.user_id, "w": int(workspace_id), "n": limit + 1,
                              "job": jobs.RUN_TYPE, "search": SEARCH_RUN}
    where = ""
    if tool:
        where = "WHERE tool = ANY(:tools)"
        params["tools"] = [tool, _JOB_KEYS.get(tool, tool), *tools.alike(tool)]
    async with ctx.store.agent_run_repo.get_async_session() as session:
        rows = (await session.execute(
            text(f"SELECT * FROM ({_CHATS} UNION ALL {_RUNS}) h {where} ORDER BY at DESC, id LIMIT :n"),
            params)).mappings().all()
        more, rows = len(rows) > limit, rows[:limit]
        names = await _names(session, int(workspace_id), rows)
    offered = {f"{t['addon']}.{t['name']}" for t in await tools.available(ctx, workspace_id)}
    return {"items": [_item(dict(row), names, offered) for row in rows], "more": more}


def _documents(row: Any) -> List[int]:
    """The documents picked in a run's form."""
    spec = tools._tools.get(row["tool"])
    inputs = (row["payload"] or {}).get("inputs") or {}
    return [inputs[k] for k in (spec.documents if spec else {}) if isinstance(inputs.get(k), int)]


async def _names(session, workspace_id: int, rows) -> Dict[tuple, str]:
    """Names of the drafts and documents these runs made or read, in this
    workspace only. One that was deleted is missing, so nothing links to it."""
    files, drafts = set(), set()
    for row in rows:
        for output in (row["result"] or {}).get("outputs") or []:
            (drafts if output.get("kind") == "draft" else files).add(int(output["id"]))
        files.update(_documents(row))
    names: Dict[tuple, str] = {}
    for kind, ids, table, column in (("file", files, "files", "file_name"),
                                     ("draft", drafts, "generated_documents", "title")):
        if ids:
            found = await session.execute(
                text(f"SELECT id, {column} FROM {table} WHERE workspace_id = :w AND id = ANY(:ids)"),
                {"w": workspace_id, "ids": list(ids)})
            names.update({(kind, i): name for i, name in found.all()})
    return names


def _item(row: Dict[str, Any], names: Dict[tuple, str], offered: set) -> Dict[str, Any]:
    result = row["result"] or {}
    inputs = (row["payload"] or {}).get("inputs") or {}
    done = row["status"] == "succeeded"
    outputs = [{"kind": o["kind"], "id": o["id"]} for o in (result.get("outputs") or []) if done
               and (o["kind"], int(o["id"])) in names]
    typed = next((v for v in inputs.values() if isinstance(v, str) and v.strip()), "")
    title = row["words"]
    if row["kind"] == "run":
        # What it made, then what it was about, then what was typed.
        title = (next((names[(o["kind"], int(o["id"]))] for o in outputs), None)
                 or ((result.get("text") or {}).get("title") if done else None)
                 or next((names[("file", d)] for d in _documents(row) if ("file", d) in names), None)
                 or typed)
    spec = tools._tools.get(row["tool"])
    return {
        "kind": row["kind"],
        "id": row["id"],
        "tool": _OWN_SCREENS.get(row["tool"], row["tool"]),
        # False when its plug-in was removed, or it does not run on this device.
        "offered": row["tool"] in offered or row["tool"] in ("chat", "find", "syntext.write"),
        "tool_title": spec.title if spec else None,
        "tool_titles": {lang: w["title"] for lang, w in (spec.translations if spec else {}).items() if w.get("title")},
        "title": _short(title),
        # The request itself, to put back in the box it was typed in.
        "words": (row["words"] if row["kind"] == "search" else inputs.get("request")
                  if row["tool"] == "syntext.write" else None),
        "status": jobs._PLAIN.get(row["status"], row["status"]),
        "outputs": outputs,
        "at": row["at"].isoformat(),
    }


async def remove(ctx: Context, workspace_id: int, kind: str, item_id: str) -> None:
    """Delete one of the caller's own items. Documents and files it made stay."""
    await ctx.require(READ, workspace_id)
    if kind == "chat":
        if not item_id.isdigit() or not await ctx.store.chat_repo.delete_chat_history(ctx.user_id, int(item_id)):
            raise not_found("item")
        return
    try:
        run_id = str(uuid.UUID(item_id))
    except ValueError:
        raise not_found("item")
    if kind not in ("run", "search"):
        raise not_found("item")
    owned = ("id = :id AND user_id = :u AND workspace_id = :w AND run_type = :t")
    params = {"id": run_id, "u": ctx.user_id, "w": int(workspace_id),
              "t": SEARCH_RUN if kind == "search" else jobs.RUN_TYPE}
    async with ctx.store.agent_run_repo.get_async_session() as session:
        gone = (await session.execute(
            # A run still going would keep working with nowhere to report.
            text(f"DELETE FROM agent_runs WHERE {owned} AND status NOT IN ('queued', 'running') RETURNING id"),
            params)).first()
        going = None if gone else (await session.execute(
            text(f"SELECT 1 FROM agent_runs WHERE {owned}"), params)).first()
        await session.commit()
    if going:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Stop it first, then delete it.")
    if not gone:
        raise not_found("item")


async def save_search(store, user_id: int, workspace_id: int, query: str) -> None:
    """Remember a search for the person who typed it. Searching the same words
    again moves it to the top. Never fails the search itself."""
    params = {"u": int(user_id), "w": int(workspace_id), "t": SEARCH_RUN, "q": query,
              "p": json.dumps({"query": query}), "keep": MAX_SEARCHES}
    try:
        async with store.agent_run_repo.get_async_session() as session:
            await session.execute(
                text("DELETE FROM agent_runs WHERE run_type = :t AND user_id = :u AND workspace_id = :w "
                     "AND (payload->>'query' = :q OR id IN (SELECT id FROM agent_runs WHERE run_type = :t "
                     "AND user_id = :u AND workspace_id = :w ORDER BY created_at DESC OFFSET :keep - 1))"), params)
            await session.execute(
                # Finished from the start: the worker only ever takes queued rows.
                text("INSERT INTO agent_runs (run_type, agent_name, status, payload, user_id, workspace_id, "
                     "priority, attempts, max_attempts, finished_at) "
                     "VALUES (:t, 'find', 'succeeded', CAST(:p AS jsonb), :u, :w, 100, 0, 1, now())"), params)
            await session.commit()
    except Exception:
        logger.warning("Could not save a search to history", exc_info=True)
