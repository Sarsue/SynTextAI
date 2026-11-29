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
LangChain agents. React + TypeScript (Vite). Local email+password sign-in: argon2 hashes (core/passwords), server-side sessions in an httpOnly cookie (core/sessions, routes/auth.py); no Firebase. Models on
DeepInfra: gpt-oss-20b/-120b, Qwen3-Embedding-0.6B. Docling reads uploads. Documents on local disk by default (STORAGE_BACKEND, core/storage_backends.py), S3-compatible optional; the viewer opens one through a short-lived signed link, local ones via /files/raw. Docker Compose, Redis.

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

While it runs the reader sees the step, a clock and the unchecked text, with
nothing clickable (`agents/progress.py`, `StreamingAnswer.tsx`); the checked
message replaces it, with "Checked 13 claims · 8.1s" opening the steps (`trace.py`).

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
and the cost ledger; `api/processors/docling_processor.py` ingestion
(Docling + HybridChunker for PDF, DOCX, Markdown, text); `api/workers/worker.py` the ingest and answer job worker;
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

## Accounts and the access switch

One codebase serves both the free self-hosters and the paid hosted service at
syntextai.com. The difference is configuration, not a fork, and there is no
payment code in the app at all (collecting money happens in Stripe, outside it).

Two levers, added 2026-11-29:

- **Organization status** (`organizations.status`, "active" or "suspended",
  default active). Suspended blocks sign-in for everyone in the org, checked live
  on every request in `resolve_session` (one correlated EXISTS, no extra round
  trip) and enforced in `core/auth.py` (`authenticate_user` and
  `_resolve_session_principal`) and at the login door (`routes/auth.py`). The
  block is 403 "This account is paused", distinct from 401 signed-out, and the
  login helper surfaces it on the sign-in screen with no frontend change. Data is
  untouched, so resume restores the customer exactly where they were. This is the
  revoke lever for a customer who stops paying.
- **OPEN_REGISTRATION** (env, default "true"). On is the self-hosted posture:
  anyone signs up. "false" is invite-only for the hosted service: `/register`
  refuses an address with no pending invite (`workspace_repo.has_pending_invite`),
  so nobody signs themselves up for a paid instance, while invited colleagues
  still get in.

The operator runs `api/scripts/admin.py` (create-customer, suspend, resume,
list) by hand, for example `docker compose exec`. create-customer reuses the
real signup flow, so a customer made there is indistinguishable from one who
signed up. Tests: `test_org_suspension.py`.

### Automated onboarding (hosted, optional)

Self-serve signup and payment for syntextai.com, added 2026-11-30. It is the
"optional module gated on Stripe keys" described above, now built. Off unless
STRIPE_SECRET is set, so a self-hosted install never sees it.

The flow, points at the access switch, carries no billing model:

- A **Subscribe** button on the homepage (shown only when `/api/v1/billing/config`
  reports enabled) opens a Stripe **Checkout** session (`core/billing.py`,
  `routes/billing.py` POST /checkout) and sends the browser to Stripe's own page.
  No card touches the app.
- Stripe redirects back to **/activate** (frontend `Activate.tsx`), which calls
  GET /billing/provision with the Checkout session id. The server verifies the
  session with Stripe, creates (idempotently) the org and owner account, records
  the Stripe customer/subscription id on the org (migration
  20261130_org_stripe_ids), marks it active, and returns a one-time token. The
  page sets the password through the existing /auth/password/reset and signs in.
- POST /billing/webhook verifies Stripe's signature and follows the subscription:
  `checkout.session.completed` provisions (backup for the activate page);
  `customer.subscription.updated/deleted` suspends or resumes the org via the
  same status switch, using the subscription's own status as authoritative
  (active/trialing = resume, anything else = suspend). It never 500s on a handled
  event, so Stripe does not retry-storm.

Reused from the removed billing code (git `7f8d274^:api/routes/subscriptions.py`):
the webhook signature-verification and never-fail discipline, and the tolerant
field reader (`billing.read`, because Stripe objects break `.get`). NOT reused:
the subscriptions/card_details tables, per-seat plans, and 3D Secure card
collection. Checkout handles SCA itself, so none of that is needed.

Env: STRIPE_SECRET, STRIPE_PRICE_ID (falls back to the old STRIPE_PRICE_ID_STARTER),
STRIPE_WEBHOOK_SECRET (falls back to the old STRIPE_ENDPOINT_SECRET). The `stripe`
package is back in requirements but imported lazily, so a self-host build that
never configures it need not install it. Tests: `test_billing.py` (9), with only
the Stripe boundary mocked so provisioning, the token, and the switch run for
real. Verified live against the dev test keys that /checkout creates a real
`cs_test_...` session; the full card-payment and webhook callback need Stripe
test keys plus the Stripe CLI to forward webhooks to localhost.

Why not bring back billing: the old Stripe/subscription code was removed in the
pivot and is not coming back. The hosted model is "we add you, you pay us by
invoice, we suspend you if you stop", which needs an access switch, not a meter.
Self-serve in-app checkout, if ever wanted, is an optional module gated on Stripe
keys in the same repo, off by default, not a second codebase.

## Measure before believing

- `api/evals/run_benchmark.py` asks real questions through the real API and
  scores the cited pages, into git-ignored `api/evals/results/`. Two sets:
  `citation_benchmark.yaml` (small-business PDFs, 27 cited + 4 refusals) and
  `hvac_benchmark.yaml` (service manuals, 20).
  A single run moves by about ±3; compare several. At 143774b (corpora
  re-ingested): HVAC 19, 18, 19 of 20; small-business 16, 13, 14 of 31.
- `api/evals/retrieval_check.py`: cited page in a search's top 5, no model
  (HVAC 19/20, SMB 20/27); it can still move by 1.
- Locally: cache off (on, 20 of 60 answers were replays), `--token-command`,
  `caffeinate -i -s` (sleep froze Colima). `api/scripts/reingest.py` re-reads
  a local file; production is not re-processed (Osas 10-15).
- `api/evals/verifier_check.py` before trusting a verifier change or model swap.
- A failing check may be the check: twice a "regression" was a recreated container.

## Ship

`develop` for all work; a `master` push deploys. Wait for the "Deploy SynTextAI"
run (a Dependabot scan finishes first), then confirm the live bundle changed.

**Release gate** (`api/evals/release_gate.py`, `.githooks/pre-push`; per clone
`git config core.hooksPath .githooks`): a `master` push changing the answer path
needs both sets `--repeat 3` and both retrieval checks, then `record`.
Agentic retrieval shipped unmeasured (10/20 HVAC). Prod env settings are unseen.

## Decisions not to relearn

- Search ranks are fused, never scores: a cosine and a keyword rank share no scale.
- More passages from the same search makes answers worse (top_k 40 scored below
  25). A search aimed at a different need helps. That is why workers exist.
- Retrieval is the model's (2026-09-28), though a model-chosen search once lost
  to the fixed pipeline (16.2 vs 17.0). gpt-oss-20b never decided; Qwen3-235B
  took 10s a turn; gpt-oss-120b low takes 1-2s. Seen passages return as ids,
  identical searches are not rerun, the last model call is kept for deciding.
- The verifier runs at low effort in batches: same accuracy as medium, 37s to 8s.
- Rejected after measuring: cross-encoder reranking, contextual retrieval, a
  per-document cap on search results.
- Ingestion is Docling's, not ours (Osas, 2026-11-23). TableFormer ACCURATE
  (2.7GB peak, 4GB worker) scores HVAC 14-15 of 20, up from FAST's 12; FAST
  scrambled the Trane and Carrier tables (Q5-8). SMB 13-14 of 27, unchanged (no
  tables). The old reader's 19 used hosted vision; the ~4 gap is vector diagrams
  Docling cannot read (Q2 p96, Q13/14/16 p7), only via picture description.
- Rejected 10-16: abbreviations in keyword queries (lost on both sets), and
  writing from whole pages (HVAC 18.3 to 15.7, 1.55x the cost and time).
- No "which manual do you mean?" step (2026-10-15): untuned, it asked on 3 of 6
  real conflicts and wrongly on 5 of 18 plain ones. Q11/Q18 accept either brand.

## Known risks

- Small business is below its 08-14 baseline (14.3 vs 17.0, floor 14). Open: prose read as tables, breadcrumb written twice.
- No database-level row security; every route must scope by workspace.
  `test_every_route_is_scoped.py` guards it.
- Rate limits (30 questions, 10 uploads per minute per IP) are a first guess.
- Agentic answers take 10-40s (fixed pipeline: about 10s).
- gpt-oss-120b refuses calls under load (54 of 173 on 10-15); searching falls
  back to -Turbo (`AGENT_FALLBACK_MODEL`, ~4x); both failing says "try again".
