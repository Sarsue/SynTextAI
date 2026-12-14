"""The chat model the agents think with: LangChain's ChatOpenAI.

The agents that decide things (the researcher and the document workers) call
tools, and tool calling, structured output, retries and the agent loop are
LangChain's, not ours. DeepInfra speaks the OpenAI protocol, so ChatOpenAI is
pointed at the same endpoint and key as llm_service.

Checked 2026-09-28 with one real call: gpt-oss-20b on DeepInfra called a
search tool, read the result, then called the finishing tool with the right
passage id, and every response carried `usage.estimated_cost`.

Two things are carried over from llm_service because they were measured there:
temperature 0 (the same question must find the same pages) and a token budget
that leaves room for the model's reasoning, which on gpt-oss comes out of the
same allowance as the reply.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import LLMResult

from api.services import llm_service

# Enough for a tool call or a list of passage ids plus the thinking before it.
AGENT_MAX_TOKENS = 2000

# One model call. The whole search has its own deadline (coordinator.py).
CALL_TIMEOUT = 60.0

# A call to a model that has a fallback. Must be well inside the search's 30
# seconds, or the fallback never runs: with 60 here, a provider that hung
# rather than refused used up the whole search on one call, and 15 of 93
# benchmark questions on 2026-12-14 were told "I couldn't search your
# documents". Measured that day: median 1.3s, slowest of 25 2.9s.
FIRST_CALL_TIMEOUT = 8.0

# Retries per model call, done by the OpenAI client: 429s and 5xx, with
# exponential backoff from 0.5s capped at 8s. Was 2, about 1.5s of waiting.
# On 2026-10-15 DeepInfra answered gpt-oss-120b with 429 "Model busy" on 7 of
# 25 benchmark questions and two retries were not enough for any of them.
# Five is about 15s at worst, inside the coordinator's 30s deadline.
MAX_RETRIES = 5

# A model with a fallback does not retry: the other deployment is a call away,
# and then has the full MAX_RETRIES.
RETRIES_BEFORE_FALLBACK = 0


class _Cost(AsyncCallbackHandler):
    """Adds what the provider charged to the question's cost ledger.

    Async, so it runs in the agent's own task and sees the ledger the
    question opened (a ContextVar in llm_service).
    """

    def __init__(self, model: str):
        self.model = model

    async def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        usage = (response.llm_output or {}).get("token_usage") or {}
        llm_service.record_usage(self.model, dict(usage))


logger = logging.getLogger(__name__)


def require_tool_call(decision_tool: str, budget: int, attempts: int = 2):
    """Middleware: a turn with no tool call is asked again, not taken as the end.

    create_agent ends its loop on the first turn without a tool call, and
    asks the provider to prevent that (tool_choice "any", because a
    ToolStrategy decision is required). DeepInfra ignores it for gpt-oss.
    Checked 2026-09-28: told to call a tool, it replied "Hello! How can I help
    you today?". On the first real runs this, not the question, decided most
    outcomes: the researcher's last turn came back empty (no tool call, no
    text, its whole budget spent thinking, the failure llm_service has always
    retried for) and the loop ended with no decision, so the answer was
    written from everything it had read rather than from its choice.

    So the missing turn is asked for again, with a reminder that the only way
    to finish is the decision tool.

    And once `budget` tool calls have been made, the search tools are taken
    away, leaving only the decision. LangChain's ToolCallLimitMiddleware
    refuses calls past its limit but leaves the tools on offer, and in the app
    on 2026-09-28 gpt-oss-120b kept asking for refused searches until it ran
    out of turns, then ended with no decision.
    """
    from langchain.agents.middleware import AgentMiddleware, ModelResponse
    from langchain_core.messages import AIMessage, HumanMessage

    reminder = HumanMessage(
        f"Reply only by calling a tool. If you have searched enough, call {decision_tool} "
        "with your decision now."
    )

    def _turn(response: Any) -> Optional[AIMessage]:
        if isinstance(response, AIMessage):
            return response
        if isinstance(response, ModelResponse):
            return next((m for m in reversed(response.result) if isinstance(m, AIMessage)), None)
        return None

    class RequireToolCall(AgentMiddleware):
        async def awrap_model_call(self, request, handler):
            used = sum(len(getattr(m, "tool_calls", None) or []) for m in request.messages
                       if isinstance(m, AIMessage))
            if used >= budget:
                request = request.override(tools=[])
            response = await handler(request)
            for attempt in range(attempts):
                turn = _turn(response)
                if turn is None or turn.tool_calls:
                    return response
                logger.info({"event": "agent.turn_without_tool_call", "attempt": attempt + 1,
                             "had_text": bool(turn.content)})
                response = await handler(request.override(messages=[*request.messages, reminder]))
            return response

    return RequireToolCall()


async def run_agent(agent: Any, inputs: Dict[str, Any], deadline: float) -> Tuple[Dict[str, Any], bool]:
    """Run a create_agent graph, and keep what it had found if time runs out.

    Streams the graph's state rather than awaiting the final one, so a search
    cut off by the deadline still hands back every passage it had read.
    Returns (last state, whether the deadline stopped it).
    """
    last: Dict[str, Any] = {}

    async def go() -> None:
        nonlocal last
        async for state in agent.astream(inputs, stream_mode="values"):
            last = state

    try:
        await asyncio.wait_for(go(), timeout=deadline)
        return last, False
    except asyncio.TimeoutError:
        logger.warning({"event": "agent.deadline", "agent": getattr(agent, "name", None), "seconds": deadline})
        return last, True


def _reasons(model: str) -> bool:
    return "gpt-oss" in model or "thinking" in model.lower()


def agent_model(model: str, effort: Optional[str] = None) -> Tuple[BaseChatModel, List[Any]]:
    """A searching agent's model, and the middleware that falls back from it.

    The middleware goes LAST in create_agent's list, so it wraps the model call
    itself and the re-ask in require_tool_call gets the fallback too. It falls
    back on any failed call, not only a 429: a timeout or a 5xx on the busy
    deployment is the same outage to the reader.
    """
    from api.agents.models import AGENT_FALLBACK_MODEL

    if not AGENT_FALLBACK_MODEL or AGENT_FALLBACK_MODEL == model:
        return chat_model(model, effort), []
    from langchain.agents.middleware import ModelFallbackMiddleware

    return (
        chat_model(model, effort, retries=RETRIES_BEFORE_FALLBACK, timeout=FIRST_CALL_TIMEOUT),
        [ModelFallbackMiddleware(chat_model(AGENT_FALLBACK_MODEL, effort))],
    )


def _each_text(value: Any, change) -> Any:
    """The same value with `change` applied to every string inside it."""
    if isinstance(value, str):
        return change(value)
    if isinstance(value, list):
        return [_each_text(v, change) for v in value]
    if isinstance(value, dict):
        return {k: _each_text(v, change) for k, v in value.items()}
    return value


def _change_message(message: Any, change) -> Any:
    """A copy of a message with its text and its tool calls' arguments changed."""
    new: Dict[str, Any] = {"content": _each_text(message.content, change)}
    if getattr(message, "tool_calls", None):
        new["tool_calls"] = [{**c, "args": _each_text(c["args"], change)} for c in message.tool_calls]
    return message.model_copy(update=new)


def _private_chat_openai():
    """ChatOpenAI behind the privacy filter (api/privacy.py).

    The agents call the provider themselves, so the filter in llm_service never
    saw what they send: the question, the conversation and every passage a
    search found. Until 2026-12-14 those went out with their card numbers and
    phone numbers in them. Hidden here in what is sent, and put back in what
    comes back, tool arguments included, so a search for a hidden email address
    still searches for the real one.
    """
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langchain_openai import ChatOpenAI

    from api import privacy

    class PrivateChatOpenAI(ChatOpenAI):
        async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
            masker = await privacy.for_chat()
            if masker is None:
                return await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
            hidden = [_change_message(m, masker.mask) for m in messages]
            if masker.by_placeholder and isinstance(hidden[-1].content, str):
                hidden[-1] = hidden[-1].model_copy(update={"content": hidden[-1].content + masker.NOTE})
            result = await super()._agenerate(hidden, stop=stop, run_manager=run_manager, **kwargs)
            await privacy.count(masker.counts)
            return ChatResult(llm_output=result.llm_output, generations=[
                ChatGeneration(message=_change_message(g.message, masker.unmask),
                               generation_info=g.generation_info)
                for g in result.generations])

        def _generate(self, *args, **kwargs):
            raise NotImplementedError("Agents call the model asynchronously; only that path is filtered.")

    return PrivateChatOpenAI


def chat_model(model: str, effort: Optional[str] = None, max_tokens: int = AGENT_MAX_TOKENS,
               retries: int = MAX_RETRIES, timeout: float = CALL_TIMEOUT) -> BaseChatModel:
    return _private_chat_openai()(
        model=model,
        # Streaming would go around the filter, and nothing here shows it.
        disable_streaming=True,
        base_url=llm_service.INFERENCE_BASE_URL,
        api_key=llm_service.MODEL_ACCESS_KEY or "unset",
        temperature=llm_service.TEMPERATURE,
        # Only reasoning models take this; an instruct model (the coordinator's
        # Qwen) has no thinking to bound.
        reasoning_effort=(effort or None) if _reasons(model) else None,
        max_tokens=max(max_tokens, llm_service.MIN_COMPLETION_TOKENS),
        timeout=timeout,
        max_retries=retries,
        callbacks=[_Cost(model)],
    )
