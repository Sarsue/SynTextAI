"""The inference client.

ASYNC, AND WHY IT MATTERS MORE THAN IT LOOKS

Every function here is awaited, and every caller up the chain is async, because
the worker runs queries concurrently on one event loop.

This module used to use `requests` and `time.sleep` while every one of its
callers was an `async def`. The worker declares
`asyncio.Semaphore(QUERY_CONCURRENCY)` and starts a task per query, so it
believes it is running four at a time; a blocking POST with a 120-second
timeout stops the loop dead, so it ran one, and while it ran nothing else
happened either. Not the websocket manager, not the heartbeat the healthcheck
reads, not the queue poll. The retry backoff slept the loop for another one,
two and four seconds.

That cost grows with the agent loop, which makes several model calls per
answer rather than one.

One shared AsyncClient, so connections are pooled and TLS is negotiated once
rather than per call. Close it on shutdown with `aclose_client()`.
"""
import asyncio
import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, List, Dict, Any, Optional, Protocol
import base64
import httpx
import os
import time
from dotenv import load_dotenv

# Load environment variables
load_dotenv()
MODEL_ACCESS_KEY = os.getenv("MODEL_ACCESS_KEY")
INFERENCE_BASE_URL = os.getenv("INFERENCE_BASE_URL", "https://inference.do-ai.run/v1")
DO_EMBEDDINGS_URL = os.getenv("DO_EMBEDDINGS_URL")
MODEL_EMBEDDING_ID = os.getenv("MODEL_EMBEDDING_ID", "multi-qa-mpnet-base-dot-v1")
# Support separate API keys for embeddings (optional - falls back to MODEL_ACCESS_KEY)
EMBEDDING_API_KEY = os.getenv("EMBEDDING_API_KEY") or MODEL_ACCESS_KEY


def use_model_access_key(key: str) -> None:
    """Use a key entered on the setup page (core/install.py).

    Only fills what the environment left empty: MODEL_ACCESS_KEY in .env still
    wins, and EMBEDDING_API_KEY keeps its own value when set. Module globals,
    read at call time by every request here and by agents/chat_models.py."""
    global MODEL_ACCESS_KEY, EMBEDDING_API_KEY
    if not key:
        return
    if not os.getenv("MODEL_ACCESS_KEY"):
        MODEL_ACCESS_KEY = key
    if not os.getenv("EMBEDDING_API_KEY") and not os.getenv("MODEL_ACCESS_KEY"):
        EMBEDDING_API_KEY = key

logger = logging.getLogger(__name__)

# Active models
CHAT_MODEL = os.getenv("MODEL_CHAT_ID", "openai/gpt-oss-20b")

# What translates documents (api/builtin/translate.py). Measured 2026-12-23 on
# eight HVAC manual pages into French, trade words right of 50: gpt-oss-20b 34
# ("check valve" came out as a butterfly valve), gpt-oss-120b 36, Mistral Small
# 3.2 41, Qwen3-Next 80B 45, Qwen3 235B 46 and 47, Qwen3.8 Flash 49, the pages
# done in 31 seconds against the 235B's 71. Only DeepInfra is known to have it,
# so any other provider, and an install's own models, translate with the chat
# model. TRANSLATION_MODEL overrides either.
TRANSLATION_MODEL = (os.getenv("TRANSLATION_MODEL") or "").strip() or (
    "Qwen/Qwen3.8-Flash" if "deepinfra.com" in INFERENCE_BASE_URL else CHAT_MODEL)

# How much of its token budget the chat model may spend thinking before it
# answers. "low" | "medium" | "high"; empty sends nothing and takes the
# provider's default.
#
# WHY THIS IS SET RATHER THAN LEFT ALONE
#
# gpt-oss-20b is a reasoning model, and its reasoning comes out of the SAME
# budget as the answer. Measured 2026-08-13 on DeepInfra, one short question at
# max_tokens=400: 1,394 characters of `reasoning_content`, finish_reason=length,
# and `content: ""`. A perfectly successful HTTP 200 carrying no answer.
#
# Not a new failure — `_post_json`'s accept() exists because this happened
# occasionally before — but it is intermittent, which is worse than constant: it
# surfaces as an answer that is sometimes simply blank.
#
# Same question with reasoning_effort=low: 1.4s rather than 3.7-5.4s, 138
# characters of thinking rather than 800-1,100, and an answer of the same
# quality. Bounding the thinking bounds the failure.
#
# MEASURED 2026-08-14, three independent benchmark invocations each. "low" was
# set first, on latency alone, and never checked against accuracy. It cost four
# citations:
#
#     effort   answers /20        citations /20
#     low      11 11 11 11 13     13 13 13 13 15
#     medium   14 14 14           17 17 17
#     high     14 11 11           17 12 12
#
# Medium is the only setting stable across every run. High is not merely equal,
# it is ERRATIC: more thinking makes the model wander off a factual lookup, which
# is worth knowing before anyone treats this as a more-is-better dial.
#
# Costs about 3.7s per answer against 1.4s at low. Worth it for four citations in
# a tool that reads torque values off service manuals, and still far better than
# the 24 seconds to first token this endpoint replaced.
#
# Retrieval delivers the correct page for 16 of 20 questions, measured against
# the database with no model involved. At 17 cited, generation is now converting
# essentially all of it, so the remaining gap is retrieval's, not this setting's.
CHAT_REASONING_EFFORT = os.getenv("CHAT_REASONING_EFFORT", "medium").strip().lower()

# Max tokens allowed for combined context in answer_composer
try:
    MAX_TOKENS_CONTEXT = int(os.getenv("MAX_TOKENS_CONTEXT", "120000"))
except ValueError:
    MAX_TOKENS_CONTEXT = 120000


# One client for the process. Created lazily rather than at import, because a
# client bound to the wrong event loop is worse than no pooling at all, and at
# import time there may not be a loop yet.
_client: Optional[httpx.AsyncClient] = None
_client_lock = asyncio.Lock()

# Generous, because inference is slow and an agent loop makes several calls per
# answer. The pool is what stops those calls renegotiating TLS every time.
_LIMITS = httpx.Limits(max_connections=32, max_keepalive_connections=16)


async def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        async with _client_lock:
            if _client is None or _client.is_closed:
                _client = httpx.AsyncClient(
                    limits=_LIMITS,
                    timeout=httpx.Timeout(connect=10.0, read=180.0, write=30.0, pool=10.0),
                )
    return _client


async def aclose_client() -> None:
    """Call from the app's shutdown hook so sockets are not left dangling."""
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


# What the inference provider charged, per model, for whatever is running now.
#
# DeepInfra returns `usage.estimated_cost` on every response, chat and
# embeddings alike, and until 2026-09-23 it was thrown away, so the only cost
# figures anybody had were estimates made from token counts and a price list.
# A ledger is opened around one unit of work (a question, an ingest) with
# `cost_ledger()`, and every response that comes back while it is open is added
# to it, including ones a caller rejects and retries, because those were paid
# for too.
#
# A ContextVar rather than a parameter, because the calls happen five layers
# down in code that has no reason to know about billing, and because asyncio
# copies the context into every task it starts: the parallel document workers
# LangGraph launches all see the same ledger object and add to it.
_ledger: ContextVar[Optional[Dict[str, Dict[str, Any]]]] = ContextVar("inference_ledger", default=None)


@contextmanager
def cost_ledger():
    ledger: Dict[str, Dict[str, Any]] = {}
    token = _ledger.set(ledger)
    try:
        yield ledger
    finally:
        _ledger.reset(token)


def _record_usage(payload: Dict[str, Any], body: Dict[str, Any]) -> None:
    if isinstance(body, dict) and (body.get("usage") or payload.get("model")):
        record_usage(str(payload.get("model") or "unknown"), body.get("usage") or {})


def record_usage(model: str, usage: Dict[str, Any]) -> None:
    """Add one response's usage to the open ledger, if there is one.

    Public because the agents' LangChain models report through here too
    (api/agents/chat_models.py), so a question's cost is one ledger whichever
    client made the call.
    """
    ledger = _ledger.get()
    if ledger is None or not isinstance(usage, dict):
        return
    row = ledger.setdefault(model or "unknown", {
        "calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
    })
    row["calls"] += 1
    row["input_tokens"] += int(usage.get("prompt_tokens") or 0)
    row["output_tokens"] += int(usage.get("completion_tokens") or 0)
    row["cost_usd"] += float(usage.get("estimated_cost") or 0.0)


def cost_summary(ledger: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """The ledger as it is stored on a run: a total and the per-model rows."""
    by_model = {
        m: {**r, "cost_usd": round(r["cost_usd"], 6)} for m, r in sorted(ledger.items())
    }
    return {
        "cost_usd": round(sum(r["cost_usd"] for r in ledger.values()), 6),
        "by_model": by_model,
    }


class ProviderUnavailable(RuntimeError):
    """The AI service could not be reached, was busy, or was down.

    Apart from every other failure because it is not about the document or the
    question: the same request is likely to work later. The worker puts a
    document back in the queue on this (workers/worker.py) instead of failing it.
    """


def _is_passing(err: Exception | None) -> bool:
    """True for a failure that waiting can fix. A refused key or a bad request is not."""
    if isinstance(err, httpx.HTTPStatusError):
        return err.response.status_code in (408, 425, 429) or err.response.status_code >= 500
    return isinstance(err, httpx.TransportError)


# Models that answered 400 to reasoning_effort, as most small private ones do on
# Ollama ("does not support thinking"). Asked once, then never again. Until
# 2026-12-24 every tool that sets its own effort (Write, Translate, Tidy) failed on
# them each time.
_TAKES_NO_EFFORT: set = set()


async def _post_json(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    attempts: int = 3,
    accept: Optional[Callable[[Dict[str, Any]], bool]] = None,
    raise_unavailable: bool = False,
) -> Optional[Dict[str, Any]]:
    """POST with exponential backoff, yielding the loop between attempts.

    Gives None when every attempt failed. With raise_unavailable, a failure
    that waiting can fix raises ProviderUnavailable instead.

    The backoff used to be time.sleep, which stops every other query on this
    worker as well as the one being retried.

    `accept` decides whether a 200 is actually a useful answer. It exists
    because this endpoint returns HTTP 200 with an empty content field often
    enough to matter: the reasoning model sometimes spends its whole budget
    thinking. Without it, retrying only on transport errors made a flaky call
    look like a deterministic failure, and the chunk contextualiser lost 46% of
    its work to responses that a second attempt would have satisfied.
    """
    client = await get_client()
    delay = 1.0
    last_err: Exception | None = None
    for _ in range(attempts):
        try:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code == 400 and "reasoning_effort" in payload:
                payload = {k: v for k, v in payload.items() if k != "reasoning_effort"}
                resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code == 200:
                    _TAKES_NO_EFFORT.add(payload["model"])
            resp.raise_for_status()
            body = resp.json()
            _record_usage(payload, body)
            if accept is None or accept(body):
                return body
            last_err = ValueError("response rejected by caller's accept()")
        except Exception as e:
            last_err = e
        await asyncio.sleep(delay)
        delay *= 2
    logger.error(f"Inference request to {url} failed after {attempts} attempts: {last_err}")
    if raise_unavailable and _is_passing(last_err):
        raise ProviderUnavailable(f"The AI service did not answer: {type(last_err).__name__}")
    return None


def _has_content(body: Dict[str, Any]) -> bool:
    """True when a chat response carries usable text, not just a shell."""
    choices = body.get("choices") or []
    if not choices:
        return False
    first = choices[0]
    content = (first.get("message") or {}).get("content") or first.get("text")
    if isinstance(content, list):
        content = "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return bool(content and str(content).strip())


# Sampling temperature. Never set until 2026-08-05, so every call in the
# product ran at the endpoint's default, which samples.
#
# That is the right default for writing prose and the wrong one for this. The
# benchmark showed it: four runs of identical code scored between 12 and 18 of
# 22 on citations, with fifteen of twenty-two questions changing verdict
# between runs. A customer asking the same question twice was getting
# materially different pages back, and no change smaller than six citations
# could be measured at all.
#
# It compounds in the agent loop, where every turn is a fresh sampling
# decision about which tool to call and with what query, so the paths diverge
# early and never reconverge.
#
# Not zero. Zero is greedy decoding, which on a reasoning model can lock it
# into a degenerate loop, and this endpoint gives no seed to make runs
# genuinely reproducible anyway. Low enough to be near-deterministic in
# practice, and overridable for anything that ever wants variety.
# ZERO, because every answer this product gives is read off a document.
#
# 0.1 is a small amount of sampling, and it was enough to make the same question
# over the same corpus score 6, 7 and 8 out of 20 on three consecutive runs
# (measured 2026-08-13). Two questions flipped between passing and failing with
# nothing changed but the dice.
#
# That is not benchmark noise to be averaged away, it is the product being
# non-deterministic about facts. A vision model was disqualified yesterday for
# returning 78 where the page reads 80; sampling in the answering path is the
# same failure with a friendlier name. If a technician asks the same question
# twice they should get the same torque value.
TEMPERATURE = float(os.getenv("MODEL_TEMPERATURE", "0"))


# The configured chat model reasons before it answers, and that reasoning is
# spent from the same budget as the reply. Ask for too few tokens and the whole
# allowance goes on thinking, leaving content empty: measured 2026-07-30, 120
# returned nothing however tersely the prompt was written, 400 was reliable.
#
# The floor lives here rather than in each caller because a caller that has not
# read this comment picks a number that looks generous for one sentence and
# gets silence. That is exactly what happened to the chunk contextualiser,
# which asked for 200, and had 308 of 316 chunks come back empty.
MIN_COMPLETION_TOKENS = 500


async def gradient_chat(
    prompt: str,
    max_tokens: int = 800,
    reasoning_effort: Optional[str] = None,
    model: Optional[str] = None,
) -> str:
    """Generate text using OpenAI-compatible chat completions over HTTP.

    Personal details are hidden before the prompt is sent and put back in the
    reply, as the install's privacy settings say (api/privacy.py).
    """
    from api import privacy

    masker = await privacy.for_chat()
    reply = await _chat_once(masker.prompt(prompt) if masker else prompt, max_tokens, reasoning_effort, model)
    if masker is None:
        return reply
    await privacy.count(masker.counts)
    return masker.unmask(reply)


async def _chat_once(
    prompt: str,
    max_tokens: int = 800,
    reasoning_effort: Optional[str] = None,
    model: Optional[str] = None,
) -> str:
    """One chat completion, as sent. Callers go through gradient_chat."""
    if not MODEL_ACCESS_KEY:
        logger.error("MODEL_ACCESS_KEY not configured for chat")
        return ""

    url = f"{INFERENCE_BASE_URL.rstrip('/')}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {MODEL_ACCESS_KEY}",
    }
    data = {
        # Each agent may run on its own model (see api/agents/models.py), so
        # a stronger model can be tried on one role without moving the rest.
        "model": model or CHAT_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max(int(max_tokens), MIN_COMPLETION_TOKENS),
        "temperature": TEMPERATURE,
    }
    # Callers may ask for less thinking than the answer path uses. Reasoning
    # comes out of the SAME budget as the output, so a helper that only needs to
    # emit a comma-separated list can spend its whole allowance thinking and
    # return nothing at all. Measured 2026-08-15: raising the answer path to
    # medium silently broke query expansion, which began returning "" and then
    # [] — retrieval quietly lost an arm with no error anywhere.
    effort = reasoning_effort if reasoning_effort is not None else CHAT_REASONING_EFFORT
    if effort and data["model"] not in _TAKES_NO_EFFORT:
        data["reasoning_effort"] = effort

    body = await _post_json(url, headers, data, accept=_has_content)
    if not body:
        return ""

    choices = body.get("choices") or []
    first = choices[0] if choices else {}

    # OpenAI-style chat
    content = (first.get("message") or {}).get("content")
    # Some servers return text on the choice itself
    if content is None:
        content = first.get("text")
    # Some servers return an array of content parts
    if isinstance(content, list):
        content = "".join([str(p.get("text", "")) for p in content if isinstance(p, dict)])

    if content is None:
        logger.warning(
            "LLM returned no content. keys=%s choice_keys=%s",
            list(body.keys()),
            list(first.keys()) if isinstance(first, dict) else type(first),
        )
        return ""
    return str(content).strip()


class TextSink(Protocol):
    """Where streamed answer text goes. See api/agents/progress.py."""

    def text(self, piece: str) -> None: ...

    def reset(self) -> None: ...


async def stream_chat(
    prompt: str,
    sink: "TextSink",
    max_tokens: int = 800,
    reasoning_effort: Optional[str] = None,
    model: Optional[str] = None,
) -> str:
    """gradient_chat, with the answer handed to `sink` as it is written.

    The privacy filter hides details before sending and restores them in what
    the reader sees, even when a placeholder arrives split across two pieces.
    """
    from api import privacy

    masker = await privacy.for_chat()
    if masker is None:
        return await _stream_once(prompt, sink, max_tokens, reasoning_effort, model)
    wrapped = privacy.UnmaskingSink(sink, masker)
    text = await _stream_once(masker.prompt(prompt), wrapped, max_tokens, reasoning_effort, model)
    wrapped.flush()
    await privacy.count(masker.counts)
    return masker.unmask(text)


async def _stream_once(
    prompt: str,
    sink: "TextSink",
    max_tokens: int = 800,
    reasoning_effort: Optional[str] = None,
    model: Optional[str] = None,
) -> str:
    """One streamed completion, as sent. Callers go through stream_chat.

    Returns the whole text, exactly as gradient_chat would, so callers treat
    the result the same way; the sink is only for showing it early.

    Only `content` is streamed. A reasoning model also streams its thinking,
    as `reasoning_content`, and none of that is the answer.

    Falls back to the plain call when the stream fails or ends with no answer,
    the same empty-reply failure `_has_content` retries for. If some text had
    already been shown, the sink is told to reset first, so the reader never
    keeps half of a failed attempt.
    """
    if not MODEL_ACCESS_KEY:
        logger.error("MODEL_ACCESS_KEY not configured for chat")
        return ""
    url = f"{INFERENCE_BASE_URL.rstrip('/')}/chat/completions"
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {MODEL_ACCESS_KEY}"}
    data: Dict[str, Any] = {
        "model": model or CHAT_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max(int(max_tokens), MIN_COMPLETION_TOKENS),
        "temperature": TEMPERATURE,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    effort = reasoning_effort if reasoning_effort is not None else CHAT_REASONING_EFFORT
    if effort and data["model"] not in _TAKES_NO_EFFORT:
        data["reasoning_effort"] = effort

    parts: List[str] = []
    try:
        client = await get_client()
        async with client.stream("POST", url, headers=headers, json=data) as response:
            if response.status_code != 200:
                await response.aread()
                raise ValueError(f"stream refused: {response.status_code}")
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                payload = line[6:].strip()
                if payload == "[DONE]":
                    break
                try:
                    event = json.loads(payload)
                except ValueError:
                    continue
                if event.get("usage"):
                    _record_usage(data, event)
                choice = (event.get("choices") or [{}])[0]
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    parts.append(piece)
                    sink.text(piece)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.warning("Streamed answer failed (%s); asking again without streaming", type(e).__name__)

    text = "".join(parts).strip()
    if text:
        return text
    if parts:
        sink.reset()
    # _chat_once, not gradient_chat: the prompt is already filtered.
    return await _chat_once(prompt, max_tokens=max_tokens, reasoning_effort=reasoning_effort, model=model)


def token_count(content: str, model: str = None) -> int:
    return max(1, int(len(content.split()) * 1.5))

async def generate_explanation(text_chunk: str, language: str = "English", comprehension_level: str = "Beginner", max_context_tokens: int = None, model: Optional[str] = None, sink: Optional["TextSink"] = None) -> str:
    """Generates an explanation/answer for a prompt via the real LLM (gradient_chat).

    Previously routed through a DSPy predictor that was never actually
    configured (the "configuration" step was a no-op `pass`), so this always
    fell through to a canned placeholder string with no [Segment N] citations
    in it. Since query_pipeline's citation check requires at least one valid
    citation whenever context was retrieved, that meant every real chat query
    was refused with "I couldn't find enough evidence..." regardless of what
    was actually in the documents. `language`/`comprehension_level` are kept
    as parameters for call-site compatibility; the main caller (query_pipeline)
    already bakes both directly into the prompt text.

    The budget is in tokens and is enforced in tokens. It used to be named
    max_context_length and applied as `text_chunk[:max_context_length]`, a
    character slice against a number every caller passed in tokens. Callers
    handing it MAX_TOKENS_CONTEXT got a window roughly four times smaller than
    they asked for, and every caller that passed nothing got the 2000-character
    default: a prompt cut off inside its own instructions, long before any
    document text. Defaults to MAX_TOKENS_CONTEXT so leaving it out is safe.
    """
    if not text_chunk:
        logging.warning("generate_explanation called with empty text_chunk.")
        return ""

    budget = MAX_TOKENS_CONTEXT if max_context_tokens is None else int(max_context_tokens)
    if token_count(text_chunk) > budget:
        # token_count approximates 1.5 tokens per whitespace word, so convert
        # back through the same ratio rather than inventing a second one.
        logging.warning(
            "Prompt of ~%d tokens exceeds the %d-token budget; truncating.",
            token_count(text_chunk), budget,
        )
        words = text_chunk.split()
        truncated_chunk = " ".join(words[: max(1, int(budget / 1.5))])
    else:
        truncated_chunk = text_chunk

    try:
        if sink is not None:
            response = await stream_chat(truncated_chunk, sink, max_tokens=1500, model=model)
        else:
            response = await gradient_chat(truncated_chunk, max_tokens=1500, model=model)
        if response:
            return response
        logging.warning(f"LLM returned empty response for chunk: {truncated_chunk[:50]}...")
        return ""
    except Exception as e:
        logging.error(f"Error generating explanation: {e}", exc_info=True)
        return ""

# --- Key concept extraction ---






# --- Deduplication ---


# --- Reference validation ---

# --- Standardize ---



# --- HTTP-based Embeddings API ---
def _embedding_request(payload_input: Any) -> tuple[str, Dict[str, str], Dict[str, Any]]:
    if not DO_EMBEDDINGS_URL or not EMBEDDING_API_KEY:
        logger.error("DO_EMBEDDINGS_URL or EMBEDDING_API_KEY not configured")
        raise ValueError("Embedding API not configured")
    return (
        f"{DO_EMBEDDINGS_URL.rstrip('/')}/embeddings",
        {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {EMBEDDING_API_KEY}",
        },
        {"model": MODEL_EMBEDDING_ID, "input": payload_input},
    )


async def get_text_embedding(text: str) -> List[float]:
    """Generate embedding using HTTP API."""
    if not text or not text.strip():
        logger.warning("Empty text provided for embedding")
        return []

    from api import privacy

    hiding = await privacy.for_indexing()
    if hiding is not None:
        counts: Dict[str, int] = {}
        text = privacy.mask_plain(text, hiding, counts)
        await privacy.count(counts)
    url, headers, data = _embedding_request(text)
    body = await _post_json(url, headers, data)
    if not body:
        raise ValueError("Embedding generation failed")

    embedding = (body.get("data") or [{}])[0].get("embedding")
    if not embedding:
        raise ValueError("No embedding in API response")
    return embedding


# Batches in flight at once during ingestion. Bounded rather than unbounded:
# a 1000-page PDF is 20 batches, and firing all of them at the embedding
# endpoint at once is how a large upload takes the endpoint down for everybody
# else on the worker.
EMBED_CONCURRENCY = int(os.getenv("EMBED_CONCURRENCY", "4"))


async def get_text_embeddings_in_batches(
    inputs: List[str], batch_size: int = 32
) -> List[List[float]]:
    """Generate embeddings in batches, several batches at a time.

    Batches used to run one after another with a 0.1s sleep between them, so a
    1000-page document paid that latency serially. They now run
    EMBED_CONCURRENCY at a time and results are reassembled in input order,
    which callers rely on: the nth embedding must belong to the nth chunk, or
    every citation in that document points at the wrong page.
    """
    if not inputs:
        return []

    from api import privacy

    # The text stored and searched by exact words is the original; only what
    # goes to the embedding service is filtered.
    hiding = await privacy.for_indexing()
    if hiding is not None:
        counts: Dict[str, int] = {}
        inputs = [privacy.mask_plain(t, hiding, counts) for t in inputs]
        await privacy.count(counts)
    batches = [inputs[i:i + batch_size] for i in range(0, len(inputs), batch_size)]
    semaphore = asyncio.Semaphore(EMBED_CONCURRENCY)

    async def run(batch: List[str]) -> List[List[float]]:
        async with semaphore:
            url, headers, data = _embedding_request(batch)
            body = await _post_json(url, headers, data, raise_unavailable=True)
            if not body:
                raise ValueError("Batch embedding failed")
            got = [item.get("embedding") for item in body.get("data", [])]
            if len(got) != len(batch):
                raise ValueError(f"Expected {len(batch)} embeddings, got {len(got)}")
            return got

    # gather preserves ordering of its arguments regardless of completion order.
    results = await asyncio.gather(*(run(b) for b in batches))
    all_embeddings = [emb for batch_result in results for emb in batch_result]

    if len(all_embeddings) != len(inputs):
        raise ValueError(
            f"Embedding count mismatch: expected {len(inputs)}, got {len(all_embeddings)}"
        )

    expected_dim = len(all_embeddings[0]) if all_embeddings else 0
    for i, emb in enumerate(all_embeddings):
        if not emb:
            raise ValueError(f"Empty embedding at index {i}")
        if len(emb) != expected_dim:
            raise ValueError(
                f"Embedding dimension mismatch at index {i}: {len(emb)} != {expected_dim}"
            )

    logger.debug(f"Generated {len(all_embeddings)} embeddings with dimension {expected_dim}")
    return all_embeddings





