"""The coordinator, the document workers and the writer, with every model scripted.

What is tested is the wiring: that the model's own searches are what gets
retrieved, that its choice of passages is what the answer is written from,
that nothing it names can reach outside the reader's documents, and that
citations survive being combined. Whether the model searches WELL is not a
unit test's question.

The agent model is a ScriptedModel: it returns one scripted turn per call,
tool calls included, so the real create_agent loop, ToolStrategy and the
call-limit middleware all run exactly as they do in production.
"""
from typing import Any, Callable, Dict, List
import asyncio
import itertools

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult, LLMResult

from api.agents import answer_agent, chat_models, coordinator, writer
from api.agents.document_worker import WorkerResult
from api.services import llm_service
from api.services.answer_composer import Draft, AnswerComposer


def _chunk(chunk_id, file_id, name, page, content):
    return {"chunk_id": chunk_id, "file_id": file_id, "file_name": name, "page_number": page,
            "content": content, "segment_id": file_id * 1000 + page,
            "file_url": f"https://documents.syntext.internal/{name}", "meta_data": {}}


HANDBOOK = [_chunk(1, 1, "handbook.pdf", 3, "Vacation accrues at 1.25 days per month.")]
POLICY = [_chunk(2, 2, "policy.pdf", 7, "Refund requests must be made in writing.")]


class FakeRepo:
    def __init__(self):
        self.calls: List[Any] = []

    async def search(self, *, file_id=None, query=None, **kw):
        self.calls.append((file_id, query))
        if file_id == 1:
            return HANDBOOK
        if file_id == 2:
            return POLICY
        if file_id is not None:
            return []
        return HANDBOOK + POLICY

    async def get_files_for_user(self, user_id, **kw):
        return {"items": [{"id": 1, "file_name": "handbook.pdf"}, {"id": 2, "file_name": "policy.pdf"}]}

    async def read_page_for(self, *, file_id, page_number, **kw):
        if file_id == 1 and page_number == 3:
            return {"segment_id": 1003, "file_id": 1, "page_number": 3, "file_name": "handbook.pdf",
                    "file_url": "https://documents.syntext.internal/handbook.pdf", "meta_data": {},
                    "content": "Vacation accrues at 1.25 days per month, up to 15 days a year."}
        return None


class FakeStore:
    def __init__(self):
        self.file_repo = FakeRepo()
        # The same fake answers search too: search_index.search is the one
        # search the app calls now.
        self.search_index = self.file_repo

        class W:
            async def accessible_workspace_ids(self, user_id):
                return [1]

        self.workspace_repo = W()


class FakeComposer(AnswerComposer):
    """Composes from whatever it is given, citing segment 1."""

    def __init__(self):
        self.seen = []

    async def compose(self, query, history, chunks, language, level, model=None, sink=None):
        self.seen.append([c["file_id"] for c in chunks])
        if not chunks:
            return Draft.final("nothing")
        _, targets = self._format_context_and_sources(chunks)
        text = f"{chunks[0]['content']} [Segment 1]"
        if sink is not None:
            sink.text(text)
        return Draft("answer", text, chunks, targets)


_ids = itertools.count()


def turn(*calls):
    """One model turn: tool calls as (name, args) pairs."""
    return AIMessage(content="", tool_calls=[
        {"name": n, "args": a, "id": f"call{next(_ids)}", "type": "tool_call"} for n, a in calls
    ])


class ScriptedModel(BaseChatModel):
    """Plays back one turn per call. `script(role, n)` gives turn n."""

    script: Any = None

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        system = next((m.content for m in messages if isinstance(m, SystemMessage)), "")
        role = "worker" if "ONE document" in system else "coordinator"
        if role == "worker":
            role = "worker:" + system.split('"')[1]
        n = sum(isinstance(m, AIMessage) for m in messages)
        return ChatResult(generations=[ChatGeneration(message=self.script(role, n))])


@pytest.fixture
def agents(monkeypatch):
    """Scripts per role: agents["coordinator"] = [turn, turn, ...]."""
    scripts: Dict[str, List[AIMessage]] = {}

    def play(role, n):
        turns = scripts.get(role) or scripts.get(role.split(":")[0]) or []
        return turns[min(n, len(turns) - 1)] if turns else AIMessage(content="")

    monkeypatch.setattr(chat_models, "chat_model", lambda *a, **k: ScriptedModel(script=play))

    async def fake_embed(text):
        return [0.0]

    monkeypatch.setattr("api.query.retrieval.get_text_embedding", fake_embed)
    return scripts


@pytest.fixture
def stub_models(monkeypatch):
    """The single calls: the writer and the verifier."""
    replies = {}

    async def fake_chat(prompt, **kw):
        for key, reply in replies.items():
            if key in prompt:
                return reply
        return ""

    async def fake_stream(prompt, sink, **kw):
        text = await fake_chat(prompt, **kw)
        if text:
            sink.text(text)
        return text

    monkeypatch.setattr(llm_service, "gradient_chat", fake_chat)
    monkeypatch.setattr(llm_service, "stream_chat", fake_stream)
    return replies


async def _ask(store, composer, **kw):
    agent = answer_agent.AnswerAgent(store=store, composer=composer)
    return await agent.run(user_id=1, message="vacation and refunds?", language="English",
                           comprehension_level="beginner", workspace_id=1, **kw)


async def test_the_answer_is_written_from_the_passages_the_model_chose(agents, stub_models):
    agents["coordinator"] = [
        turn(("search", {"query": "vacation accrual"})),
        turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["c1"]}]})),
    ]
    stub_models["checking whether each claim"] = "1: SUPPORTED"
    store, composer = FakeStore(), FakeComposer()
    out = await _ask(store, composer)

    assert out["plan"] == "answer" and out["mode"] == "single" and out["workers"] == []
    # The model's query is the one that was searched.
    assert store.file_repo.calls == [(None, "vacation accrual")]
    assert out["searches"] == ["vacation accrual"]
    # The search returned both documents; the model judged only one answers.
    assert composer.seen == [[1]]
    assert out["verification"]["supported"] == 1


async def test_each_thing_a_question_asks_is_searched_on_its_own(agents, stub_models):
    """One search for two things finds the louder one. The model left the second
    part empty here; its own search fills it, and the writer is told both."""
    agents["coordinator"] = [
        turn(("search_document", {"document_id": 1, "query": "vacation refunds"})),
        turn(("Findings", {"parts": [{"asks": "vacation days", "passage_ids": ["c1"]},
                                     {"asks": "refund rules", "passage_ids": []}]})),
    ]
    store, composer = FakeStore(), FakeComposer()
    questions = []
    compose = composer.compose

    async def spy(query, *a, **kw):
        questions.append(query)
        return await compose(query, *a, **kw)
    composer.compose = spy
    out = await _ask(store, composer)
    assert set(store.file_repo.calls) == {(1, "vacation refunds"), (None, "vacation days"), (None, "refund rules")}
    assert set(composer.seen[0]) == {1, 2}
    assert "(1) vacation days (2) refund rules" in questions[0]
    assert out["searches"] == ["vacation refunds", "vacation days", "refund rules"]


async def test_parts_nothing_answers_are_not_searched_again(agents, stub_models):
    agents["coordinator"] = [
        turn(("search", {"query": "parking"})),
        turn(("Findings", {"parts": [{"asks": "parking", "passage_ids": []}, {"asks": "gym", "passage_ids": []}]})),
    ]
    store = FakeStore()
    out = await _ask(store, FakeComposer())
    assert out["plan"] == "nothing" and len(store.file_repo.calls) == 1


def test_the_passage_limit_never_drops_a_whole_part():
    assert coordinator._in_turn([["a", "b", "c"], ["d"], ["a", "e"]]) == ["a", "d", "b", "e", "c"]


async def test_it_searches_again_when_the_first_search_does_not_answer(agents, stub_models):
    agents["coordinator"] = [
        turn(("search", {"query": "time off"})),
        turn(("search_document", {"document_id": 2, "query": "refund in writing"})),
        turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["c2"]}]})),
    ]
    store, composer = FakeStore(), FakeComposer()
    out = await _ask(store, composer)
    assert store.file_repo.calls == [(None, "time off"), (2, "refund in writing")]
    assert out["searches"] == ["time off", "refund in writing"]
    assert composer.seen == [[2]]


async def test_ids_the_model_never_read_are_ignored(agents, stub_models):
    agents["coordinator"] = [
        turn(("search", {"query": "vacation"})),
        turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["c999", "c1", "c1"]}]})),
    ]
    composer = FakeComposer()
    await _ask(FakeStore(), composer)
    assert composer.seen == [[1]]


async def test_a_whole_page_can_be_read_and_cited(agents, stub_models):
    agents["coordinator"] = [
        turn(("search", {"query": "vacation"})),
        turn(("read_page", {"document_id": 1, "page_number": 3})),
        turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["p1003"]}]})),
    ]
    stub_models["checking whether each claim"] = "1: SUPPORTED"
    out = await _ask(FakeStore(), FakeComposer())
    assert "up to 15 days" in out["response"]
    assert "handbook.pdf#page=3" in out["response"]


async def test_when_the_model_judges_nothing_answers_that_stands(agents, stub_models):
    agents["coordinator"] = [
        turn(("search", {"query": "parking"})),
        turn(("Findings", {"parts": []})),
    ]
    composer = FakeComposer()
    out = await _ask(FakeStore(), composer)
    assert out["plan"] == "nothing"
    assert composer.seen == [[]]


async def test_a_model_that_never_decides_is_stopped_and_answered_from_what_it_read(agents, stub_models):
    agents["coordinator"] = [turn(("search", {"query": "vacation"}))]  # forever
    store, composer = FakeStore(), FakeComposer()
    out = await _ask(store, composer)
    assert out["plan"] == "gathered"
    # The tool limit held: no more searches ran than it allows.
    assert len(store.file_repo.calls) <= coordinator.MAX_TOOL_CALLS
    assert composer.seen and sorted(composer.seen[0]) == [1, 2]


async def test_two_documents_get_a_worker_each_and_one_combined_answer(agents, stub_models):
    agents["coordinator"] = [
        turn(("search", {"query": "vacation refunds"})),
        turn(("Findings", {"delegate": [{"document_id": 1, "find": "vacation accrual"},
                                        {"document_id": 2, "find": "refund rules"}]})),
    ]
    agents["worker:handbook.pdf"] = [
        turn(("search_document", {"document_id": 1, "query": "accrual rate"})),
        turn(("Passages", {"passage_ids": ["c1"]})),
    ]
    agents["worker:policy.pdf"] = [
        # Asks for another document; its tools stay inside its own.
        turn(("search_document", {"document_id": 1, "query": "refunds"})),
        turn(("Passages", {"passage_ids": ["c2"]})),
    ]
    stub_models["Write ONE answer"] = (
        "Vacation accrues monthly [Segment 1]. Refunds must be in writing [Segment 2]."
    )
    stub_models["checking whether each claim"] = "1: SUPPORTED\n2: SUPPORTED"
    store, composer = FakeStore(), FakeComposer()
    out = await _ask(store, composer)

    assert out["plan"] == "delegate" and out["mode"] == "multi"
    assert sorted(w["file_id"] for w in out["workers"]) == [1, 2]
    assert sorted(c for c in store.file_repo.calls if c[0]) == [(1, "accrual rate"), (2, "refunds")]
    assert sorted(composer.seen) == [[1], [2]]
    assert "policy.pdf#page=7" in out["response"]
    assert "handbook.pdf#page=3" in out["response"]
    assert out["verification"]["supported"] == 2
    assert set(out["searches"]) == {"vacation refunds", "accrual rate", "refunds"}


async def test_a_document_outside_the_readers_scope_gets_no_worker(agents, stub_models):
    agents["coordinator"] = [
        turn(("search", {"query": "vacation"})),
        turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["c1"]}],
                           "delegate": [{"document_id": 7, "find": "secrets"}]})),
    ]
    composer = FakeComposer()
    out = await _ask(FakeStore(), composer)
    assert out["workers"] == [] and composer.seen == [[1]]


async def test_a_question_about_one_file_searches_only_that_file(agents, stub_models):
    agents["coordinator"] = [
        turn(("search", {"query": "anything"})),
        turn(("search_document", {"document_id": 2, "query": "other file"})),
        turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["c1"]}]})),
    ]
    store = FakeStore()
    await _ask(store, FakeComposer(), file_id=1)
    assert [c[0] for c in store.file_repo.calls] == [1, 1]


async def test_agent_calls_are_added_to_the_cost_ledger():
    cost = chat_models._Cost("openai/gpt-oss-20b")
    with llm_service.cost_ledger() as ledger:
        await cost.on_llm_end(LLMResult(generations=[], llm_output={"token_usage": {
            "prompt_tokens": 161, "completion_tokens": 40, "estimated_cost": 1.043e-05}}))
    row = ledger["openai/gpt-oss-20b"]
    assert row["calls"] == 1 and row["input_tokens"] == 161 and row["cost_usd"] == 1.043e-05


# --- the writer ---------------------------------------------------------------

def test_markers_are_renumbered_into_one_list():
    a = WorkerResult(1, "a.pdf", "", Draft("answer", "X [Segment 1]. Y [Segment 2].", HANDBOOK * 2))
    b = WorkerResult(2, "b.pdf", "", Draft("answer", "Z [Segment 1, 2].", POLICY * 2))
    segments, shifted = writer.merge([a, b])
    assert len(segments) == 4
    assert shifted[1][1] == "Z [Segment 3, 4]."


async def test_a_writer_that_drops_every_citation_is_not_used(monkeypatch):
    async def uncited(prompt, **kw):
        return "A smooth answer with no markers at all."

    monkeypatch.setattr(writer.llm_service, "gradient_chat", uncited)
    a = WorkerResult(1, "a.pdf", "", Draft("answer", "X [Segment 1].", HANDBOOK))
    b = WorkerResult(2, "b.pdf", "", Draft("answer", "Z [Segment 1].", POLICY))
    draft = await writer.write("q", [a, b])
    assert "**a.pdf**" in draft.text and "Z [Segment 2]." in draft.text


async def test_gpt_oss_full_width_markers_are_kept_as_citations(monkeypatch):
    """2026-10-15: "【Segment 1】" matched nothing, so a combined answer written
    that way was thrown away for having no citations."""
    async def lenticular(prompt, **kw):
        return "Both cover it 【Segment 1】 and 【Segment 2, timestamp 3:45】."

    monkeypatch.setattr(writer.llm_service, "gradient_chat", lenticular)
    a = WorkerResult(1, "a.pdf", "", Draft("answer", "X [Segment 1].", HANDBOOK))
    b = WorkerResult(2, "b.pdf", "", Draft("answer", "Z [Segment 1].", POLICY))
    draft = await writer.write("q", [a, b])
    assert draft.text == "Both cover it [Segment 1] and [Segment 2, timestamp 3:45]."


def test_folding_leaves_other_full_width_brackets_alone():
    from api.services.answer_composer import fold_markers
    assert fold_markers("【Note】 see 【Segment 3】") == "【Note】 see [Segment 3]"


async def test_documents_that_do_not_answer_are_left_out(monkeypatch):
    calls = []

    async def never(prompt, **kw):
        calls.append(prompt)
        return ""

    monkeypatch.setattr(writer.llm_service, "gradient_chat", never)
    a = WorkerResult(1, "a.pdf", "", Draft.final("INSUFFICIENT"))
    b = WorkerResult(2, "b.pdf", "", Draft("answer", "Z [Segment 1].", POLICY))
    draft = await writer.write("q", [a, b])
    # One document answered, so there was nothing to combine and no call.
    assert draft.text == "Z [Segment 1]." and calls == []


# --- the guards around the model ------------------------------------------------

async def test_a_turn_with_no_tool_call_is_asked_again(monkeypatch, stub_models):
    """DeepInfra ignores "a tool call is required" for gpt-oss, and create_agent
    ends on the first turn without one. The middleware asks again instead."""

    def play(role, n, messages):
        if "Reply only by calling a tool" in str(messages[-1].content):
            return turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["c1"]}]}))
        if n == 0:
            return turn(("search", {"query": "vacation"}))
        return AIMessage(content="")  # thought, and said nothing

    class Replaying(ScriptedModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            n = sum(isinstance(m, AIMessage) for m in messages)
            return ChatResult(generations=[ChatGeneration(message=play("coordinator", n, messages))])

    monkeypatch.setattr(chat_models, "chat_model", lambda *a, **k: Replaying())

    async def fake_embed(text):
        return [0.0]

    monkeypatch.setattr("api.query.retrieval.get_text_embedding", fake_embed)
    composer = FakeComposer()
    out = await _ask(FakeStore(), composer)
    assert out["plan"] == "answer" and composer.seen == [[1]]


async def test_an_identical_search_is_not_run_twice(agents, stub_models):
    agents["coordinator"] = [
        turn(("search", {"query": "Vacation  accrual"})),
        turn(("search", {"query": "vacation accrual"})),
        turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["c1"]}]})),
    ]
    store = FakeStore()
    await _ask(store, FakeComposer())
    assert store.file_repo.calls == [(None, "Vacation  accrual")]


def test_a_passage_already_read_comes_back_as_its_id():
    from api.agents.tools import _listing
    seen: set = set()
    first = _listing(HANDBOOK + POLICY, "none", seen)
    again = _listing(HANDBOOK, "none", seen)
    assert "Vacation accrues" in first and "Refund requests" in first
    assert "Vacation accrues" not in again and "[c1]" in again and "Nothing new" in again


async def test_when_the_search_budget_is_spent_only_the_decision_is_left(monkeypatch, stub_models):
    """A model that keeps asking for searches past the limit is left with
    nothing to call but the decision."""
    offered = []

    class Greedy(ScriptedModel):
        tools: Any = None

        def bind_tools(self, tools, **kwargs):
            return Greedy(tools=[getattr(t, "name", None) or t.get("function", {}).get("name") for t in tools])

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            offered.append(self.tools)
            if self.tools == ["Findings"]:
                return ChatResult(generations=[ChatGeneration(message=turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["c1"]}]})))])
            q = f"q{sum(isinstance(m, AIMessage) for m in messages)}"
            return ChatResult(generations=[ChatGeneration(message=turn(("search", {"query": q})))])

    monkeypatch.setattr(chat_models, "chat_model", lambda *a, **k: Greedy())

    async def fake_embed(text):
        return [0.0]

    monkeypatch.setattr("api.query.retrieval.get_text_embedding", fake_embed)
    store, composer = FakeStore(), FakeComposer()
    out = await _ask(store, composer)
    assert out["plan"] == "answer" and composer.seen == [[1]]
    assert len(store.file_repo.calls) == coordinator.MAX_TOOL_CALLS
    assert offered[-1] == ["Findings"]


# --- a search that could not run is not a search that found nothing -----------

async def test_a_failed_search_is_reported_as_an_outage_not_as_not_found(agents, stub_models):
    """Until 2026-09-29 a database error came back as an empty list, and the
    customer was told their documents did not cover the question."""
    from api.agents.answer_agent import SEARCH_UNAVAILABLE
    from api.search import SearchUnavailable

    agents["coordinator"] = [
        turn(("search", {"query": "vacation"})),
        turn(("Findings", {"parts": []})),
    ]
    store, composer = FakeStore(), FakeComposer()

    async def broken(**kw):
        raise SearchUnavailable("connection reset")

    store.search_index.search = broken
    out = await _ask(store, composer)
    assert out["response"] == SEARCH_UNAVAILABLE
    assert composer.seen == []  # never asked to write "not in your documents"


class Busy(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "busy"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise RuntimeError("Error code: 429 - Model busy, retry later")


async def test_with_no_model_to_plan_the_search_the_question_itself_is_searched(monkeypatch, stub_models):
    """2026-12-14: 15 of 93 benchmark questions were turned away because the
    planner's provider hung, though search needs no chat model."""
    monkeypatch.setattr(chat_models, "chat_model", lambda *a, **k: Busy())
    store, composer = FakeStore(), FakeComposer()
    out = await _ask(store, composer)
    assert out["plan"] == "plain_search"
    assert len(composer.seen) == 1 and composer.seen[0]


async def test_a_planner_that_never_searched_cannot_say_there_is_nothing(agents, stub_models):
    """2026-12-24: a small private model listed the documents, searched for
    nothing, and the reader was told their documents had nothing relevant."""
    agents["coordinator"] = [turn(("list_documents", {})), turn(("Findings", {"parts": []}))]
    store, composer = FakeStore(), FakeComposer()
    out = await _ask(store, composer)
    assert out["plan"] == "plain_search"
    assert len(composer.seen) == 1 and composer.seen[0]


async def test_a_planner_that_fails_and_a_search_that_finds_nothing_is_an_outage(monkeypatch, stub_models):
    """Not "your documents don't cover this": 2026-10-15, 5 of 20 HVAC questions."""
    from api.agents.answer_agent import SEARCH_UNAVAILABLE

    monkeypatch.setattr(chat_models, "chat_model", lambda *a, **k: Busy())
    store, composer = FakeStore(), FakeComposer()

    async def nothing(**kw):
        return []

    store.search_index.search = nothing
    out = await _ask(store, composer)
    assert out["response"] == SEARCH_UNAVAILABLE
    assert composer.seen == []


def test_a_model_with_a_fallback_gives_up_in_time_for_it_to_run():
    from api.agents.document_worker import DEADLINE as WORKER_DEADLINE

    once = chat_models.FIRST_CALL_TIMEOUT * (chat_models.RETRIES_BEFORE_FALLBACK + 1)
    assert once < min(coordinator.DEADLINE, WORKER_DEADLINE) / 2


async def test_running_out_of_time_with_nothing_read_is_not_reported_as_not_found(monkeypatch, agents, stub_models):
    """2026-12-11: 7 of 31 benchmark questions ran out their 30 seconds inside
    the first search and were answered "I couldn't find relevant information"."""
    from api.agents.answer_agent import SEARCH_UNAVAILABLE

    agents["coordinator"] = [turn(("search", {"query": "vacation"})), turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["c1"]}]}))]
    monkeypatch.setattr(coordinator, "DEADLINE", 0.3)
    monkeypatch.setattr(coordinator, "PLAIN_SEARCH_WAIT", 0.3)
    store, composer = FakeStore(), FakeComposer()

    async def slow(**kw):
        await asyncio.sleep(5)

    store.search_index.search = slow
    out = await _ask(store, composer)
    assert out["response"] == SEARCH_UNAVAILABLE
    assert composer.seen == [] and out["plan"] == "deadline"


async def test_a_silent_embedding_service_leaves_a_search_by_words(monkeypatch):
    from api.query import retrieval

    async def silent(_text):
        await asyncio.sleep(5)

    seen = []

    class Store:
        class search_index:
            @staticmethod
            async def search(**kw):
                seen.append(kw["query_embedding"])
                return HANDBOOK

    monkeypatch.setattr(retrieval, "get_text_embedding", silent)
    monkeypatch.setattr(retrieval, "EMBED_WAIT", 0.05)
    assert await retrieval.retrieve(Store, query="vacation", user_id=1, top_k=5) == HANDBOOK
    assert seen == [None]


async def test_a_busy_model_hands_its_turn_to_the_fallback(monkeypatch, agents, stub_models):
    """The coordinator's model refuses every call; the fallback model takes
    each turn and the reader gets an answer, not an outage."""
    from api.agents.models import AGENT_FALLBACK_MODEL, COORDINATOR_MODEL

    class Busy(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "busy"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            raise RuntimeError("Error code: 429 - Model busy, retry later")

    scripted = chat_models.chat_model  # the agents fixture's ScriptedModel factory
    built = []

    def by_name(model, *a, **k):
        built.append(model)
        return Busy() if model == COORDINATOR_MODEL else scripted(model, *a, **k)

    monkeypatch.setattr(chat_models, "chat_model", by_name)
    agents["coordinator"] = [
        turn(("search", {"query": "vacation"})),
        turn(("Findings", {"parts": [{"asks": "q", "passage_ids": ["c1"]}]})),
    ]
    store, composer = FakeStore(), FakeComposer()
    out = await _ask(store, composer)
    assert AGENT_FALLBACK_MODEL in built
    assert out["plan"] == "answer"
    assert composer.seen == [[1]]


async def test_a_failure_inside_a_worker_reaches_the_answer_step():
    from dataclasses import replace
    from api.agents.tools import Scope
    from api.search import SearchUnavailable

    class Broken:
        async def search(self, **kw):
            raise SearchUnavailable("down")

    class S:
        search_index = Broken()

    parent = Scope(store=S(), user_id=1, workspace_id=1)
    worker = replace(parent, file_id=7)

    async def fake_embed(text):
        return [0.0]

    import api.query.retrieval as tools
    real = tools.get_text_embedding
    tools.get_text_embedding = fake_embed
    try:
        with pytest.raises(SearchUnavailable):
            await worker.search("anything")
    finally:
        tools.get_text_embedding = real
    assert parent.search_failed
