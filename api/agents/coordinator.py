"""The coordinator: an agent that searches until it has found the answer's
passages, then decides who writes the answer.

    search ─► read ─► judge ─► search again ... ─► decide
                                                    ├─ these passages answer it
                                                    └─ these documents each need a worker

The model controls retrieval: it writes every query, reads what comes back,
judges whether it answers, and searches again, inside one document or across
all of them, until it does. Code only supplies the tools (tools.py), keeps them
inside what the reader may see, and sets the limits below.

Built from LangChain's parts, not ours: create_agent is the tool loop,
ToolStrategy is the decision at the end (the model finishes by calling a tool
whose arguments are the Findings below), and the call-limit middleware is the
hard stop. This is the "agentic RAG" pattern in LangChain's docs, with the
retrieve-then-delegate step of their deep-agent RAG example.

Decided with Osas 2026-09-28: the model, not code, controls retrieval and
judges what it retrieved. The fixed pipeline this replaced (one search of 25,
a ranking of documents by score, a model choosing among the top six) is in
git history; its known weakness was that a document the first search missed
could never be chosen.

WHAT IT NEVER DOES

It never fails a question. A decision it cannot read, a limit reached or the
deadline passed all fall back to every passage it had found, which the
answer step then selects from.
"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from api.agents import chat_models
from api.agents.models import COORDINATOR_EFFORT, COORDINATOR_MODEL
from api.agents.progress import NO_PROGRESS, Progress
from api.agents.tools import Scope, found_passages, research_tools, searches_made
from api.language import language_note

logger = logging.getLogger(__name__)

# Most workers one question may start.
MAX_DOCUMENTS = 4

# Most passages the answer is written from when the model chose them.
MAX_PASSAGES = 12

# Tool calls per question: several rounds of searching and reading.
# Was 8; lowered for speed (2026-09-28). Searches made in one turn run
# together, so a budget of 5 is not five rounds unless the model wants it.
MAX_TOOL_CALLS = int(os.getenv("RESEARCH_MAX_TOOL_CALLS", "5"))
# Model calls, always more than tool calls. With the two equal, a model that
# made one tool call a turn spent its last turn searching and had none left to
# decide, which is what the first real runs did (2026-09-28): eight searches,
# no decision, and an answer written from everything instead of its choice.
MAX_MODEL_CALLS = MAX_TOOL_CALLS + 2

# Wall clock for the whole search. The provider's latency has a long tail;
# past this, the answer is written from what was found.
DEADLINE = float(os.getenv("RESEARCH_DEADLINE", "30"))
# A question that asks several things: the most parts it is split into, the
# passages a search for each one alone adds, and how long that may take.
MAX_PARTS = 4
PASSAGES_PER_PART = 2
PART_SEARCH_WAIT = 8.0
# And for the one search without a model that follows if it comes to nothing.
PLAIN_SEARCH_WAIT = 10.0


class Delegation(BaseModel):
    document_id: int = Field(description="The document_id to send a worker to.")
    find: str = Field(description="What to find in that document, in a few words.")


class Part(BaseModel):
    asks: str = Field(
        description=("One thing the question asks, written so it stands alone, in the "
                     "question's language."),
    )
    passage_ids: List[str] = Field(
        default_factory=list,
        description=("Ids of every passage this part of the answer needs, most important "
                     "first, for example [\"c812\", \"c813\", \"p77\"]. Include each one "
                     "that states some of it, and the neighbouring passage when a table, "
                     "list or rule continues into it. Leave out only passages that do "
                     "not help. Empty when no passage you read states it."),
    )


class Findings(BaseModel):
    """Your decision, once you have searched enough."""

    parts: List[Part] = Field(
        default_factory=list,
        description=("One entry for each separate thing the question asks. Most questions "
                     "ask one thing and have one entry."),
    )
    delegate: List[Delegation] = Field(
        default_factory=list,
        description=("Only when the answer needs several documents, each read in "
                     "depth: one entry per document. Otherwise empty."),
    )


# "Every passage the answer needs, not only the best one": it chose a single
# passage for 9 of 12 benchmark questions, and "how long do I keep tax records"
# lost its "3 years" because the table was in the passage it left out. With
# this wording, same 12, one run each: expected page cited 12/12 (was 10/12),
# expected facts 8/12 to 9/12 (2026-09-28).
SYSTEM_PROMPT = f"""You find the passages in the user's documents that answer their question. You do not write the answer: another step writes it from the passages you choose.

How to work:
- Search with your own queries. Phrase them the way the document would say it, not as a question.
- First see how many separate things the question asks. "Do I need insurance and can I deduct it" asks two. Each gets its own search: one search for two things finds only the louder one.
- Be fast: make all the searches you already know you need in ONE turn, as several tool calls at once: one for each thing asked, and for each document when it is about several.
- Judge what comes back. A passage counts only if it actually states what the question asks. When nothing answers, search again with different words, search inside the most likely document with search_document, or read_page when a passage is cut off or a table continues.
- Use list_documents when the question names a document or you need to know what exists.
- Every passage you have read stays available by its id, so never repeat a search. A search that finds nothing new means: search for something different, or decide.
- Stop as soon as every part has the passages it needs. A part with none gets another search, in other words, before you decide. You have at most {MAX_TOOL_CALLS} tool calls; after that you must decide.

Then give your decision:
- parts: one entry for each separate thing the question asks, each with passage_ids, every passage that part needs, most important first. Not only the best one: the writer sees nothing else, so a fact, number, table row or condition you leave out is missing from the answer. When a passage introduces a table or list that continues in another passage, include both. Leave out passages that do not help.
- delegate: only when the question needs several documents each read in depth: it compares documents, combines facts that live in different documents, or several documents each give their own answer to it. One entry per document with what to find there, at most {MAX_DOCUMENTS}. When you delegate, parts may be empty.
- If the documents do not answer the question, return empty lists."""


@dataclass
class Assignment:
    file_id: int
    file_name: str
    focus: str
    # ISO 639-1 of the document, so its worker searches in that language.
    document_language: Optional[str] = None


@dataclass
class Plan:
    # The passages the answer is written from, in the model's order.
    passages: List[Dict[str, Any]] = field(default_factory=list)
    # One per document worker. Empty on the single path.
    assignments: List[Assignment] = field(default_factory=list)
    # answer | delegate | gathered | nothing | deadline | error | plain_search
    reason: str = "answer"
    # The queries the model chose, for the run record.
    searches: List[str] = field(default_factory=list)
    tool_calls: int = 0
    # What the question asks, one entry each, when it asks more than one thing.
    parts: List[str] = field(default_factory=list)
    # Everything any search returned, by passage id.
    found: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    @property
    def is_multi(self) -> bool:
        return bool(self.assignments)


def _question(message: str, history: str) -> str:
    if not history:
        return message
    return f"Conversation so far:\n{history}\n\nQuestion: {message}"


def _tool_calls(messages: List[Any]) -> int:
    return sum(len(getattr(m, "tool_calls", None) or []) for m in messages)


def _agent(scope: Scope, progress: Progress, docs: List[Dict[str, Any]]):
    from langchain.agents import create_agent
    from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
    from langchain.agents.structured_output import ToolStrategy

    model, fallback = chat_models.agent_model(COORDINATOR_MODEL, COORDINATOR_EFFORT)
    return create_agent(
        model,
        research_tools(scope, progress),
        system_prompt=SYSTEM_PROMPT + language_note(docs),
        response_format=ToolStrategy(Findings),
        middleware=[
            # Past the tool limit further searches are refused and the model
            # is told so, which leaves it the turn it needs to decide.
            ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS, exit_behavior="continue"),
            ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS, exit_behavior="end"),
            chat_models.require_tool_call("Findings", MAX_TOOL_CALLS),
            *fallback,
        ],
        name="coordinator",
    )


async def plan(scope: Scope, message: str, history: str = "", progress: Progress = NO_PROGRESS) -> Plan:
    progress.stage("searching")
    try:
        # Read once: the languages go into the instructions, and the same list
        # names and labels any document handed to a worker.
        docs = await scope.documents()
        state, timed_out = await chat_models.run_agent(
            _agent(scope, progress, docs),
            {"messages": [{"role": "user", "content": _question(message, history)}]},
            DEADLINE,
        )
    except Exception as e:
        # Recorded as an outage, so the reader is told to try again. Until
        # 2026-10-15 this fell through to the answer step with no passages,
        # which wrote "I couldn't find relevant information in your documents":
        # 5 of 20 HVAC benchmark questions, every one a DeepInfra 429 "Model
        # busy" on the coordinator's model, told the reader the manuals did not
        # say something they do.
        logger.warning({"event": "coordinator.failed", "error": str(e)[:300]})
        return await _plain_search(scope, message, "error", type(e).__name__)

    messages = state.get("messages") or []
    found = found_passages(messages)
    decision: Optional[Findings] = state.get("structured_response")
    result = Plan(searches=searches_made(messages), tool_calls=_tool_calls(messages), found=found)

    if decision is None:
        # Cut off, or never decided: answer from everything it read.
        result.passages = list(found.values())
        if timed_out and not found:
            # It ran out of time before anything came back, so nobody knows
            # what the documents say. Until 2026-12-12 the reader was told they
            # had nothing relevant.
            return await _plain_search(scope, message, "deadline", "deadline")
        result.reason = "deadline" if timed_out else ("gathered" if found else "nothing")
    else:
        asked = [p for p in decision.parts if p.asks.strip()][:MAX_PARTS]
        # When nothing it read answers any part, that judgement stands.
        if len(asked) > 1 and any(i in found for p in asked for i in p.passage_ids):
            result.parts = [p.asks.strip() for p in asked]
            result.searches += await _search_parts(scope, asked, found)
        chosen = [found[i] for i in _in_turn([p.passage_ids for p in decision.parts]) if i in found][:MAX_PASSAGES]
        assignments = await _assignments(scope, decision.delegate, found, docs)
        if len(assignments) >= 2 or (assignments and not chosen):
            result.assignments = assignments
            result.reason = "delegate"
        elif chosen:
            result.passages = chosen
            result.reason = "answer"
        else:
            # It read and judged that nothing answers. That judgement is the
            # model's to make, so it stands, and the reader is told the
            # documents do not say.
            result.reason = "nothing"

    if result.reason == "nothing" and not result.searches:
        # It cannot judge what it never looked at. A small model run privately
        # (llama3.2:3b, 2026-12-24) listed the documents, did not search, and the
        # reader was told they had nothing relevant. They did.
        searched = await _plain_search(scope, message, "nothing", None)
        if searched.passages:
            return searched

    logger.info({"event": "coordinator.plan", "reason": result.reason,
                 "searches": len(result.searches), "tool_calls": result.tool_calls,
                 "parts": max(1, len(result.parts)),
                 "found": len(found), "passages": len(result.passages),
                 "documents": len(result.assignments)})
    return result


def _in_turn(lists: List[List[str]]) -> List[str]:
    """The first id of each part, then the second of each, so the limit on
    passages never drops a whole part."""
    return list(dict.fromkeys(i for row in zip_longest(*lists) for i in row if i is not None))


async def _search_parts(scope: Scope, parts: List[Part], found: Dict[str, Dict[str, Any]]) -> List[str]:
    """Search for each part of a question on its own, and give it what that finds.

    The model is asked to do this and often does not: it put "do I need workers
    comp and can I deduct it" in one search, read one passage about deducting,
    and decided. Questions with several sources cited them all 17 times of 70
    (2026-12-19) against 100 of 119 for one source. Costs an embedding and a
    rerank per part, at the same time, and no model call.
    """
    async def one(part: Part) -> List[Dict[str, Any]]:
        try:
            return await asyncio.wait_for(scope.search(part.asks), PART_SEARCH_WAIT)
        except Exception as e:
            # The model's own choice still stands.
            logger.warning({"event": "coordinator.part_search_failed", "error": type(e).__name__})
            return []

    for part, rows in zip(parts, await asyncio.gather(*(one(p) for p in parts))):
        for row in rows[:PASSAGES_PER_PART]:
            found.setdefault(row["pid"], row)
            if row["pid"] not in part.passage_ids:
                part.passage_ids.append(row["pid"])
    return [p.asks for p in parts]


async def _plain_search(scope: Scope, message: str, reason: str, failure: Optional[str]) -> Plan:
    """One search with the person's own words, when no model planned one.

    Search needs no chat model, so the planner being down is no reason to turn
    a question away. Only when this finds nothing either is it an outage.
    """
    found: List[Dict[str, Any]] = []
    if not scope.search_failed:
        try:
            found = await asyncio.wait_for(scope.search(message), PLAIN_SEARCH_WAIT)
        except Exception as e:
            logger.warning({"event": "coordinator.plain_search_failed", "error": type(e).__name__})
    if not found:
        if failure:
            scope.failures.append(failure)
        return Plan(reason=reason)
    logger.info({"event": "coordinator.plain_search", "after": reason, "found": len(found)})
    return Plan(searches=[message], found={p["pid"]: p for p in found}, passages=found, reason="plain_search")


async def _assignments(scope: Scope, delegate: List[Delegation],
                       found: Dict[str, Dict[str, Any]],
                       docs: List[Dict[str, Any]]) -> List[Assignment]:
    names = {p.get("file_id"): p.get("file_name") for p in found.values()}
    # Named from list_documents rather than found in a search. Only a document
    # the reader may see is in docs.
    for doc in docs:
        names.setdefault(doc["id"], doc.get("file_name"))
    languages = {doc["id"]: doc.get("language") for doc in docs}
    out: List[Assignment] = []
    for d in delegate:
        if any(a.file_id == d.document_id for a in out):
            continue
        name = names.get(d.document_id)
        if name is None:
            continue
        out.append(Assignment(d.document_id, name, d.find, languages.get(d.document_id)))
        if len(out) >= MAX_DOCUMENTS:
            break
    return out
