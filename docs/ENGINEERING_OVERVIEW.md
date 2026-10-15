# SyntextAI: Engineering Overview

The one engineering doc. Short on purpose: what the system is, how an answer is
made, how to run it, and the few decisions worth not relearning. Detail belongs
in commit messages and in comments beside the code. Keep this under 150 lines.

## What it is

A team uploads its documents and asks questions. Every answer is cited to its
page, and each citation is checked against that page before the reader sees
it. Small businesses with document-heavy work; taking payments since 2026-08-03.

## Stack

FastAPI, async SQLAlchemy, PostgreSQL + pgvector, Alembic. LangGraph and
LangChain agents. React + TypeScript (Vite), Firebase Auth, Stripe. Models on
DeepInfra (OpenAI-compatible): gpt-oss-20b and -120b, Qwen3-Embedding-0.6B.
Google Cloud Storage. A DigitalOcean droplet: nginx, Docker Compose, Redis.

## How an answer is made

`api/agents/answer_agent.py`, one LangGraph graph. Retrieval is agentic: the
model writes every search and judges what comes back (decided 2026-09-28).

```
research ─┬─► answer ──────────────────────────────┬─► verify ─► render
          └─► document_worker × N ─► write ─────────┘
```

1. **research**: the **coordinator** (`coordinator.py`) is a LangChain
   `create_agent` tool loop over `tools.py`: `list_documents`, `search`,
   `search_document`, `read_page`, all scoped to the asker's workspaces in SQL.
   It searches until it has the answer, then decides through a `ToolStrategy`
   tool: these passages answer it, or these documents each need a worker.
   Runs on gpt-oss-120b at low effort (`COORDINATOR_MODEL`). Limits: 5 tool calls,
   30s. Cut off, it answers from everything it read.
2. One set of passages: **answer** composes from exactly those. Several
   documents: a **document worker** (`document_worker.py`) per document, the
   same kind of agent confined to its one file, then the **writer**
   (`writer.py`) combines them and keeps every citation marker.
3. Model calls for the agents go through `ChatOpenAI` (`chat_models.py`) and
   into the same cost ledger. DeepInfra ignores "a tool call is required" for
   gpt-oss, so middleware re-asks a turn that comes back with no tool call.
4. **verify**: the **verifier** (`verifier.py`) checks each cited claim against
   the page it cites, in parallel batches of 6. A wrong page is moved to the
   right one; a claim nothing supports is marked "could not confirm".
5. **render** (`services/answer_composer.py`): markers become page links, links
   the model invented are stripped.

While it runs, the reader sees the current step with a clock and the text as
it is written (`agents/progress.py`, `StreamingAnswer.tsx`). Streamed text is
unchecked, so nothing in it is clickable and citations are plain numbers; the
final checked message replaces it. After, one collapsed line under the answer
("Checked 13 claims · 8.1s") opens into the steps: `agents/trace.py`.

## Models and cost

Each agent's model is its own setting (`api/agents/models.py`, falling back to
`MODEL_CHAT_ID`), set in production through the `ENV_FILE_CONTENT` secret.
Searching (`COORDINATOR_MODEL`, `WORKER_SEARCH_MODEL`) is gpt-oss-120b at low
effort; writing and checking are gpt-oss-20b.

Every question and every upload records what the provider actually charged,
per model, on its run (`agent_runs.result.cost`). gpt-oss-20b: about $0.90
per 1,000 questions. Sonnet 5 on every agent measured better (22/27 citations
against 15-16/27) but costs about 50 times more, so it is not used.

## Where things live

`api/agents/` the answer graph; `api/services/llm_service.py` every model call
and the cost ledger; `api/processors/` ingestion (PDF with vision for figure
pages, DOCX, text); `api/workers/worker.py` the ingest and answer job worker;
`api/routes/` the HTTP API, with `mcp.py` and `oauth.py` for the Claude
connector; `api/evals/` measurement; `frontend/src/` the web app.

## Run it locally

```bash
docker compose -f docker-compose.local.yml --env-file .env.dev up --build -d
```

- **Always pass `--env-file .env.dev`.** Without it Compose reads `.env`, the
  production file, and builds the frontend with the live Stripe key.
- Drive the UI on **:5173**, not :3000: `window.__syntextDevSignIn(customToken)`.
  `assert-no-dev-harness.mjs` fails any production build that carries it.
- **"Permission denied" on every file under `/app/api`** means Colima's sshfs
  mount died: `colima stop && colima start`.
- Changing a model setting in `.env.dev` means the next `docker compose up`
  recreates the app container. Don't do that mid-benchmark.

Tests run against a real Postgres, in their own database:

```bash
docker exec -w /app syntextaiapp-local python -m pytest api/tests -q -p no:cacheprovider --rootdir /app -o asyncio_mode=auto -o asyncio_default_test_loop_scope=session -o asyncio_default_fixture_loop_scope=session
```

## Measure before believing

- `api/evals/run_benchmark.py` asks real questions through the real API and
  scores the cited pages, into git-ignored `api/evals/results/`. Two sets:
  `citation_benchmark.yaml` (small-business PDFs, 27 cited + 4 refusals) and
  `hvac_benchmark.yaml` (service manuals, 20).
  A single run moves by about ±3; compare several. At 331b9d4, three passes:
  HVAC 14, 14, 13 of 20; small-business 17, 17, 18 of 31.
- `api/evals/verifier_check.py` checks the verifier's verdicts on answers
  already known. Run it before trusting any verifier change or model swap.
- A failing check may be the check. Twice a benchmark "regression" was the app
  container being recreated mid-run and every later question erroring.

## Ship

`develop` for all work. `master` deploys to production on push. Pushing starts
two GitHub runs: "Deploy SynTextAI" and a Dependabot scan that finishes first.
Wait for the deploy run, then confirm the live bundle changed.

**Release gate** (`api/evals/release_gate.py`, `.githooks/pre-push`; once per
clone: `git config core.hooksPath .githooks`). A `master` push that changes the
answer path needs a passing benchmark for that exact code: commit, run both
sets `--repeat 3`, `release_gate.py record` the results. Agentic retrieval
shipped unmeasured (10/20 HVAC). It cannot see model settings in the prod env.

## Decisions not to relearn

- Search ranks are fused, never scores: a cosine and a keyword rank share no scale.
- More passages from the same search makes answers worse (top_k 40 scored below
  25). A search aimed at a different need helps. That is why workers exist.
- Retrieval is the model's (2026-09-28), though a model-chosen search once lost
  to the fixed pipeline (16.2 vs 17.0). gpt-oss-20b repeated searches and never
  decided; Qwen3-235B judged well at 10s a turn; gpt-oss-120b at low effort
  takes 1-2s and decides. Seen passages come back as ids, identical searches
  are not rerun, model calls exceed tool calls so the last turn can decide.
- The verifier runs at low effort in batches: same accuracy as medium, 37s to 8s.
- Rejected after measuring: cross-encoder reranking, contextual retrieval, a
  per-document cap on search results.
- No "which manual do you mean?" step (2026-10-15). On questions it was not
  tuned on it asked on 3 of 6 real conflicts (E5, EF, P1 differ by brand) and
  wrongly on 5 of 18 plain ones. R-410A charging charts agree across brands.

## Known risks

- No database-level row security; every route must scope by workspace.
  `test_every_route_is_scoped.py` guards it.
- Rate limits (30 questions, 10 uploads per minute per IP) are a first guess.
- `nltk` has an open advisory with no fix; the affected code is never called.
- Agentic answers take 10-40s (fixed pipeline: about 10s); each search round
  is a model call.
- DeepInfra's gpt-oss-120b refuses calls under load (54 of 173 on 2026-10-15).
  Searching falls back to gpt-oss-120b-Turbo (`AGENT_FALLBACK_MODEL`, ~4x the
  price); if both fail the reader is told to try again, never "not found".
