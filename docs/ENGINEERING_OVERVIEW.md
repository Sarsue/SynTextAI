# SyntextAI: Engineering Overview

The one engineering doc. Short on purpose: what the system is, how an answer is
made, how to run it, and the few decisions worth not relearning. Detail belongs
in commit messages and in comments beside the code. Keep this under 150 lines.

## What it is

A team uploads its documents and asks questions. Every answer is cited to its
page, and each citation is checked against that page before the reader sees
it. For small businesses with document-heavy work. Free to run; there is no
billing in the app (see "No billing, no hosting").

## Stack

FastAPI, async SQLAlchemy, PostgreSQL + pgvector, Alembic. LangGraph and
LangChain agents. React + TypeScript (Vite). Local email+password sign-in: argon2 hashes (core/passwords), server-side sessions in an httpOnly cookie (core/sessions, routes/auth.py); no Firebase. Models on
DeepInfra: gpt-oss-20b/-120b, Qwen3-Embedding-0.6B. Docling reads uploads; openpyxl and csv read spreadsheets. Documents on local disk by default (STORAGE_BACKEND, core/storage_backends.py), S3-compatible optional; the viewer opens one through a short-lived signed link, local ones via /files/raw. Docker Compose, Redis.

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
   tool: one entry for each thing the question asks, with the passages that state
   it, or these documents each need a worker. When a question asks several things,
   code also searches for each on its own and adds its best two passages.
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

**Local models on the home server's GPU** (measured 2026-12-05, GTX 1060 Max-Q
6 GB, driver 580, Ollama 0.40 with its CUDA 12 runner; Pascal is compute 6.1,
which CUDA 13 dropped, so driver 580 is the last). Script ran inside the app
container against an Ollama container on the same network:

- `qwen3-embedding:0.6b`: 29 passages of ~220 words in 3.0 s (9.8 a second), one
  question in 14 ms, 1024 dims. Against DeepInfra's `Qwen/Qwen3-Embedding-0.6B`
  on the same 8 passages: cosine 0.9989 at worst, 0.9992 on average, and the
  same ranking of all 8 for a question. The local copy is a drop-in: no
  re-embedding needed to switch, and none to switch back.
- `qwen3:4b` (Q4): a question with 6,902 tokens of passages took 21 s to read
  (322 tokens a second) and wrote at 12 tokens a second, 56 s for 400 tokens.
  With thinking on, 400 tokens went entirely to thinking and no answer came
  out. Loaded next to the embedder (1.7 GB at 8K context) it ran 13% on the CPU,
  which costs some of that speed; alone it would fit on the card.
- Both loaded: 5.0 of 6 GB, GPU at 80 C under load.

Retrieval check with local query vectors against the benchmark workspaces'
stored cloud vectors (exactly the state after switching): 17/20 and 18/27, the
same questions missed as the cloud baseline run minutes before (Ollama's log
showed 47 embedding requests, 20 + 27, so the run really used it).

**Production embeds locally since 2026-12-05**: `COMPOSE_PROFILES=tunnel,ollama`,
`DO_EMBEDDINGS_URL=http://ollama:11434/v1`, `MODEL_EMBEDDING_ID=qwen3-embedding:0.6b`,
`EMBEDDING_API_KEY=local` in the server's `.env`; the cloud lines are kept
there commented, and `.env.before-local-embeddings` is the file as it was.
Answers still go to DeepInfra. New chunks are labelled with the Ollama model
name; the label is informational only (nothing filters on it).

So: local embeddings are equal to the cloud ones and cost nothing; local answers
are not viable for the multi-agent path, which makes several calls a question
(minutes a question, before any quality comparison). gpt-oss-20b (~13 GB) and
120b do not fit. Answers stay on the cloud provider.

**Speech on the same GPU** (measured 2026-12-10; a throwaway python:3.11
container on the Ollama container's network, never deployed). 40 MInDS-14
phone calls, 10 each in English, French, Spanish and German, 5.8 minutes in
all, with the embedder loaded (1.8 GB):

- faster-whisper `large-v3-turbo` int8 on the GPU: 33 s, 10x real time, 3.3 of
  6 GB with the embedder, loads in 2.7 s. `small`: 21 s (17x), 2.9 GB.
  `large-v3-turbo` on the CPU: 175 s (2x). Language detected right on 40 of 40
  in every setup.
- Word error, en/fr/es/de: turbo 0.44/0.23/0.31/0.09, small 0.49/0.24/0.33/0.14.
  The absolute numbers are inflated: MInDS-14 references are often cut short,
  so words really spoken count as errors. Compare models, not the numbers.
- Piper on the CPU reads an answer of 6 to 7 seconds in 0.3 to 0.6 s; 60 MB a
  voice (en_US-lessac, fr_FR-siwis, es_ES-davefx, de_DE-thorsten, all medium).
  Whisper heard every word and number back, "page 33" included.
- The card reached 89 to 96 C under load, idling at 79 C after. Long files back
  to back need a pause between them.
- Needs `LD_LIBRARY_PATH` set to every `site-packages/nvidia/*/lib`, or
  CTranslate2 cannot find libcublas.so.12.

**Extraction on the same GPU** (measured 2026-12-05; an experiment image,
`syntextai:local` plus torch 2.14.1+cu126, which still ships Pascal kernels,
and EasyOCR/RapidOCR; never deployed). Production Docling options throughout.

- Docling on GPU vs CPU, first 20 pages of three documents: identical Markdown
  for all three; Goodman GSZC7 2.15 to 0.71 s/page, Trane 14.6 to 3.4, IRS 583
  2.1 to 0.51 (3-4x); Docling's models peaked at 1.4 GB of GPU memory, which fits
  beside the embedder (1.6 GB).
- Scans, 10 number- and table-heavy pages rendered to image-only PDFs, clean
  (200 dpi) and poor (150 dpi, tilted, blurred, noisy, JPEG), scored against
  the born-digital text layer (order-free word F1 / share of numbers back):
  Tesseract 0.82/0.73 clean, 0.49/0.36 poor, 3.8 s/page; EasyOCR 0.81/0.71,
  0.49/0.45, 5.0 s; RapidOCR 0.83/0.75, **0.81/0.74 poor**, 1.8 s. Docling on
  the original PDFs, the ceiling, scores the same as RapidOCR's clean scans on 8
  of 10 pages: the numbers it "misses" are page numbers and running headers
  Docling drops on purpose (checked on IRS 334 p41). Tesseract read
  "16,000 ÷ 20,000" as "16,000 + 20,000" (IRS 583 p11).
- The HVAC Q13/14/16 misses are not a vision problem. Goodman GSZC7 p7 (and p6)
  indexed only the heading "## PRODUCT IDENTIFICATION": Docling calls each
  nomenclature diagram a picture and drops every word inside it, and the top
  diagram has no text layer at all. Yet the facts are printed as lists ("C =
  21"", "4 = R-410A", "16 1600 CFM"). RapidOCR on the rendered page, boxes
  grouped into lines: all four checks right, in 4-5 s on the CPU. Indexing that
  text as two chunks on p7 (temporary rows in the dev database, removed after)
  moved the retrieval check from 17/20 to **19/20** at 5 and 20/20 at 25 (Q13
  none to rank 2, Q14 23 to 7, Q16 7 to 1).
- Local vision models on the same page, temperature 0, three runs each:
  qwen2.5vl:3b 0/4 (looped "1200 CFM" rows), minicpm-v 0/4, qwen3-vl:4b no
  answer (all tokens to thinking, even with `think: false`), gemma3:4b 4/4 in
  12 s but wrong elsewhere on the page: R written as A, "29 = 2.1 Tons" for 2½,
  "39 = 2.1 Tons" for 3, half the blower diagram missing. Invented numbers in a
  product that cites sources rule them out; OCR is faster and faithful.
- TableFormer discards the structure of large tables (Trane p15-20, 49x17
  grids) when it hits its 1,024-step decode limit, keeping each table as one
  cell of text. Rebuilt from word positions since 2026-12-17; see Ship.

**Table decoding speed** (2026-12-06, `api/ingestion/tableformer_cache.py`).
TableFormer writes a table's structure one token at a time, and at every step
its decoder re-projected the whole sequence so far and the whole page image
for attention: a table of n tokens cost about n². A page of IRS Pub 17 tax
tables (50x20, discarded at the 1,024-step limit anyway) took 93s of table
work. The decoder now keeps each layer's projections and projects only the
new token. Checked on real pages, old against new, same process otherwise:
36 HVAC tables (3,130 cells) identical; Carrier p40-49 433s to 206s, Goodman
GSZC7 p59-68 111s to 64s, Trane minisplit p19-22 57s to 38s, Trane DC p19-24
6,174s to 535s, Trane DC p13-18 (the 49x17 grids) identical page by page at
about 98s to 45s; Pub 17 zh p91 118s to 65s. Memory: predict keeps
decoded[-1] per token, a view that held each step's whole n x 512 output, so a
table at the 1,024-step limit grew about 2GB (Trane DC p15 alone peaked at
3.1GB and was killed in the 4GB API container). The decoder now returns only
that row: p15-18 peak 2.6-2.7GB before, 1.1-1.35GB after, same output. The
patch installs only over the docling-ibm-models 4.0.5 source it was written
against (digest check, test).

## Where things live

Five modules (2026-12-09), each with one entry point in its `__init__.py`:
**ingestion** `api/ingestion` (`reader_for`, `SUPPORTED_EXTENSIONS`, `place_label`), **language**
`api/language` (`detect_language`, `answer_language_instruction`, `language_note`),
**query** `api/query` (`retrieve`) plus `api/agents`, **operations**
`api/operations` (`report_event`, `stage`), and the **device gateway**, which
has no folder until the desktop app. `api/search/` stays where it is.

Retrieval after the rebuild (2026-12-10, `retrieval_check`, no model): HVAC
19/20, SMB 18/27, multilingual 43/51 found in the top 5, the same as before it
(2026-12-06).

Answers after the rebuild (2026-12-12, `dacd04d`, three passes each): HVAC
right page 16.0 of 20 (16.3 before), SMB 15.7 of 27 (14.3 before); no change
beyond noise. The multilingual answer set has not been rerun since.

- The 12-10/11 runs do not count. The local worker had been up since 12-06, so
  they measured the code from before the rebuild. Check when the worker
  started before trusting a run.
- 12-11 SMB fell to 10 of 27 because the embedding service went silent: search
  waited for it until the question's 30 s were gone. Search now waits 8 s
  (`QUERY_EMBED_WAIT`), then goes by exact words. Time running out with nothing
  read is reported as an unfinished search, not as "couldn't find". Only tests
  prove this; the service answered throughout the 12-12 runs.
- The local app need not restart for a benchmark: copy the two benchmark
  workspaces into a second database (47 MB), migrate it, and run an app, a
  worker and a Redis against it with the repo's `api` mounted.

**Spreadsheets** (`api/ingestion/spreadsheet.py`, 2026-12-09): .xlsx and .csv.
Each row becomes "Row N: Header: value; ..." under its sheet name and columns,
so a row reads alone in a chunk. A sheet is stored as a page, and
`place_label` (`api/ingestion`) names it: a citation says "Sheet 2" for the
second sheet, a CSV's names no place, and the model is told the same. Measured on a 2-sheet leave workbook and a 60-row invoice
CSV, 7 questions, 3 passes: 20 of 21 right and cited, the refusal held every
pass, French worked; the miss was a right but uncited answer.

**Links** (`api/ingestion/links.py`, `POST /api/v1/files/link`, 2026-12-10):
the link button in the message box adds a YouTube video or a web page, with the
same rights, name check and job as an upload. A web page is fetched once, cut
to its main text by trafilatura and stored as `<title>.md` with its source URL
at the top; later edits to the page are not seen. A YouTube video is checked at
once (exists, not live, under `MAX_VIDEO_SECONDS`, 4 hours by default); the
worker then downloads only its M4A audio with yt-dlp and the media reader
transcribes it, so it cites and plays like an upload, and a retry finds the
audio already stored. The server fetches what people paste, so every address a
host resolves to, on each redirect too, must be public; there is no DNS
pinning. Measured: the MIT 6.006 lecture's 42 MB audio stored in 8.7 s;
Wikipedia, MIT OCW and BBC pages read cleanly (Wikipedia refuses a generic
user agent, so the reader names itself). Not yet: playlists, X, Reddit, pages
that need a sign-in or JavaScript.
  YouTube refuses a download now and then (403; on 2026-12-30 the same video came a minute later), so
  the worker waits 10 and 40 seconds and asks again. If it still says no, or asks whether this is a
  person, the file list says so in plain words (`why_failed`); nothing tries to get around it. yt-dlp's
  optional JavaScript helper (deno, 44 MB) was tried and made no difference, so it is not installed.

**Audio and video** (`api/ingestion/media.py`, `speech/`, 2026-12-10): .mp3,
.m4a, .wav, .mp4, .mov, .webm. The speech service is its own container
(faster-whisper `large-v3-turbo` int8), so the main image stays CPU-only;
profile `speech` (CPU) or `speech-gpu` (NVIDIA, network alias `speech`), built
from `speech/` with `CUDA=0` or `1`. It mounts the document volume read-only
and reads a recording by object path: nothing gigabyte-sized crosses HTTP or
sits in the app or worker (uploads are streamed to disk with `save_stream`, the
worker skips the download for a reader with `reads_from_storage`). The reader
asks for 10-minute windows (`SPEECH_WINDOW_S`) and stores each before the next,
so a recording is searchable as it goes and resumes by window. A minute is a
page (page 13 is 12:00 to 13:00); `flags` keep the first word's second, so the
citation says "at 12:04" and links `#t=724`. The raw-file route serves local
files with `FileResponse`, which answers the byte ranges a player seeks with.
The service waits between windows while the GPU is above 90 C, and frees the
model after 15 idle minutes. Upload refuses a recording when the service is
not answering, with how to turn it on. Limits: 2 GB (`MAX_MEDIA_SIZE_MB`), but
Cloudflare's free plan stops any single upload over 100 MB, so syntextai.com
takes 100 MB until uploads are sent in parts.

Measured 2026-12-10 on the dev stack (CPU in Colima, 2-minute windows), two
recordings written for it, with Piper reading scripted facts at known seconds:
a 4:18 English MP3 (3 facts) and a 2:38 French MP4 (2 facts). Language heard
right on both. The fact's minute was in the top 5 for 5 of 5 questions, first
for 4; the miss at first was a fact spoken at 1:59.9, on a minute's edge. A
citation plays from the start of the minute's speech, up to a minute before
the words. Colima's CPU ran at 0.8x real time (the home server's CPU at 2x, its
GPU at 10x, above). Synthetic speech is clean: real meetings with crosstalk
and accents are not measured yet.

`api/search/` search, behind the `SearchIndex` interface (`base.py` is the contract,
`postgres.py` the engine); `api/agents/` the answer graph; `api/services/llm_service.py` every model call
and the cost ledger; `api/ingestion/docling_processor.py` ingestion
(Docling + HybridChunker for PDF, DOCX, Markdown, text); `api/workers/worker.py` the ingest and answer job worker;
`api/routes/` the HTTP API, with `mcp.py` and `oauth.py` for the Claude
connector; `api/evals/` measurement; `frontend/src/` the web app.

## Run it locally

```bash
docker compose -f docker-compose.local.yml --env-file .env.dev up --build -d
```

- **Always pass `--env-file .env.dev`.** Without it Compose reads `.env`, the
  production file, and runs against production settings.
- Drive the UI on **:5173**, not :3000: `window.__syntextDevSignIn(email, password)`.
  `assert-no-dev-harness.mjs` fails any production build that carries it.
- **"Permission denied" on every file under `/app/api`** means Colima's sshfs
  mount died: `colima stop && colima start`.
- Changing a model setting in `.env.dev` means the next `docker compose up`
  recreates the app container. Don't do that mid-benchmark.

Tests run against a real Postgres, in their own database. Their settings are
in `api/pytest.ini`, so no extra flags. Tests that run the real OCR readers
(two-thirds of the time) are left out; add `-m ocr` when changing how documents
or pictures are read:

```bash
docker exec -w /app syntextaiapp-local python -m pytest api/tests -q -p no:cacheprovider
```

## Interface translation

The signed-in app speaks 11 languages: English, Chinese (Simplified), Spanish,
French, Portuguese, German, Italian, Dutch, Korean, Vietnamese, Russian.
`frontend/src/i18n/index.ts` is the whole module. No library.

- **The English text is the key.** `t('Save changes')` looks the string up in
  `i18n/locales/<lang>.json`; a missing entry shows English. `{name}`
  placeholders are filled from the second argument.
- **Plurals:** `tp(count, 'One file', '{count} files')`. The English plural is
  the key; the value is a plain string (zh, ko, vi) or an object keyed by
  `Intl.PluralRules` category (`one`/`other`, plus `few`/`many` for Russian).
- **Tables built at module load** mark labels with `N_('...')` and translate
  them at render with `t(label)`.
- **Which language:** the browser's, unless the person picks one in
  Settings > Language > Interface language (stored per browser in
  localStorage, `syntext.interfaceLanguage`). Each language loads as its own
  chunk before first paint. Dates use the same language.
- **Answer language is separate.** That server setting decides what language
  answers come back in; its option names come from `Intl.DisplayNames`.

To add a string: wrap it in `t()`, add the entry to all ten JSON files, run
`npm run check:i18n`. The check also runs inside `npm run build`, so a
production image will not build with a missing or placeholder-mismatched entry.

All ten files were machine-drafted by Claude on 2026-12-06 and still need a
native speaker's review (`_review` in each file). Still English: `Home.tsx`
(the marketing page), server error `detail` messages, and titles the server
writes, such as "New Chat".

### The docs at /docs

The developer guide was built 2026-12-12 at Osas's request. The same day he asked
for the detail on the home page to move here too, so the home page only has to
say what Syntext is and how to get it. Three pages, from the two files GitHub
shows, with no second copy of any text:

| Address | Page | Source |
| --- | --- | --- |
| `/docs/<language>` | Install and use | sections of `README.md` |
| `/docs/<language>/run` | Run it | sections of `README.md` |
| `/docs/<language>/build` | Build on it | `docs/DEVELOPERS.md`, English in every language |

Every install shows them for its own version, with no internet. Each is a whole
page the server writes (`api/guide.py`, `api/routes/guide.py`, style in
`frontend/public/docs.css`). The words need no script. `/docs` and `/docs/<section>` forward
to the browser's language and the page that has the section.

- **Which README section goes where** is the `PAGES` list in `api/guide.py`, by
  heading. Rename a README heading and a test fails until the list follows. A
  link between the two files is rewritten to the right page; what no page shows
  (how the code works, the license) links to GitHub.
- **The home page links to `#if-your-computer-warns-you`** under the download
  buttons, because Mac and Windows warn about a download that is not signed.
- **Backups for people who downloaded Syntext.** The README only worked for
  people with the source. The backup script is in the image, so they copy it out
  once. Checked 2026-12-12 on a Mac with a fresh, empty install: backup, then
  restore. Not checked on Windows, where it needs a WSL terminal.
- **Light and dark are one setting** for the home page, the app and the docs:
  `frontend/public/theme.js`, loaded first by all of them. It follows the device
  until somebody picks in Settings, and keeps the pick in that browser. Before
  2026-12-13 the app always started light and forgot the pick on reload, while
  the docs followed the device, so the two could clash. It is a file because the
  security policy refuses scripts written inside a page. It puts `dark-mode` on
  the page itself, so sign-in, dialogs and messages go dark too.
- **Why not a page of the app:** it was one for its first hours. The app's
  addresses live after a `#`, which search engines ignore, so the whole site was
  one page to them. Now each language has its own address, names the other ten
  (`hreflang`), and is in `/sitemap.xml`. Every install's copy names
  syntextai.com as the original. Being listed is up to the search engine.
- **The developer guide is not translated** (2026-12-17). People writing
  Python for Syntext read English, and ten translations of 600 lines on every
  edit cost more than they gave. Its address in each language stays, says so in
  that language, and names the English page as the original.
- **Translations** are in `docs/translations/<lang>.json`, keyed by the
  English text, one entry per paragraph, list item or table cell. An edited
  paragraph shows in English until it is translated; the rest stays.
- **After editing README.md or docs/DEVELOPERS.md:** `python -m api.guide` says what is missing,
  `--write --model <a strong model>` fills it in. `test_guide.py` fails until
  then. A translation that changes a command, link or bold mark is refused.
- **The model matters.** gpt-oss-20b kept every command right and still got
  meanings wrong in French ("form" as shape, "passing failure" as a tolerable
  one); a second pass as its own editor did not fix it. Claude Sonnet 5.5 did,
  for about 25 cents a language. Terms are chosen once per language and kept in
  the file (`_terms`), or each batch picks its own word for "job". Menu words
  come from the interface's own translations. Page names are too short to
  translate without context ("Run it" became nonsense in Dutch), so those were
  written by hand.
- **Machine-translated.** Read for meaning in the passages on trust, data loss
  and permissions, but no native speaker has reviewed it. The page says so.
- **The framework's automatic API page is off.** It held `/docs`, and loaded
  its script from a CDN our security policy blocks.

## Accounts: one company per install, invitation only

Decided 2026-12-01, narrowed 2026-12-02: **Syntext is self-hosted only.** No
hosted version, no payments, no control plane, no many-companies deployment. A
company installs it, sets it up once, and invites its people. syntextai.com is
just Osas's own install. The people running an install are not technical, so
everything after `docker compose up` happens in the app: no config flags, no
operator script.

- **One command, then a setup page** (Osas, 2026-12-09: "we can have defaults
  and get them running with docker command"). `./start.sh` creates an empty
  `.env` if there is none, pulls `ghcr.io/sarsue/syntextai` (published by
  `.github/workflows/image.yml` on `master`, built with no secrets), starts
  `docker-compose.selfhost.yml`, waits for `/health` and prints a setup link.
  Every compose setting has a default. `core/install.py` generates
  `INTERNAL_API_SECRET` into `instance_settings` on first start, and a setup
  code while setup is open; app and worker both call `install.apply()` at
  startup. `/setup?code=` (`Setup.tsx`, `routes/setup.py`) creates the company
  and owner (password chosen there, so no forced change) and takes the model
  key, checked with one embedding call before it is saved; the worker reads it
  before its next job when it has none. The code is what keeps a stranger who
  reaches a fresh server first from claiming it, the reason the `.env` route
  below existed. Anything in `.env` still wins; production runs that way.
- **A launcher to download and double-click** (Osas, 2026-12-09: "cant it be
  an exe they run"). `launcher/` is a small Go program (about 5 MB, no
  dependencies) doing what `start.sh` does for people who will not open a
  terminal: check Docker (start Docker Desktop if it is installed but stopped,
  open the download page if it is missing), warn under 6 GB of Docker memory,
  fetch `docker-compose.selfhost.yml` from `master` into `~/Syntext`
  (`SYNTEXT_HOME`), write `.env` on first run, pull, `up -d --no-build`, wait
  for `/health`, run `api.core.install` and open the setup link, or the app
  once set up. Run again, it updates; `Syntext stop` stops. The compose file is
  fetched, not built in, so it always matches the `latest` image and a release
  needs no new launcher. Offline with the images already present it starts
  what it has. On a first run it moves off a busy port 3000 and writes
  `APP_PORT` and `APP_URL`; "busy" means something answers or the port cannot
  be bound on every address, because on macOS a bind to 127.0.0.1 succeeds
  while Colima's or Docker Desktop's forwarder holds `*:3000` (the tests caught
  this on a Mac with Colima). `.github/workflows/launcher.yml` builds it on a
  macOS runner (one universal Mac file via `lipo`, zipped with `ditto` so the
  run permission survives a browser download), Windows and Linux, and
  publishes a release marked latest, so `releases/latest/download/<file>` links
  stay fixed. Runs only when `launcher/` changes. Not signed: macOS and
  Windows warn on first open; signing needs an Apple Developer ID with
  notarization and a Windows code-signing certificate. The image is amd64
  only, so Apple silicon Macs run it under Rosetta.
- **The owner can come from `.env`** (decided 2026-12-02). `OWNER_EMAIL`,
  `OWNER_PASSWORD` and `COMPANY_NAME` are read on the first start
  (`create_owner_from_env` in `routes/auth.py`, called from the app's startup)
  and become the owner account and the company. `instance_settings` (one row,
  id 1) records that setup is done and which organization is home; the claim is
  a conditional UPDATE (`claim_setup`), so several workers starting together
  create the owner once, and a failure gives it back. `OWNER_PASSWORD` is only a
  starting password: the owner is flagged `must_change_password`, login and
  `/auth/me` return the flag, and the app sends them to `/change-password`
  (`ForcePasswordChange` in `App.tsx`) until they choose their own. The server
  enforces it too: `authenticate_user` answers 403 "Choose your own password
  before continuing." to every route, the session principal and the WebSocket,
  so the starting password cannot read anything even through the API. Only
  `/auth/me` and `/auth/password/change` use
  `authenticate_user_pending_password_change`, pinned by a test. Building this
  found that the WebSocket read its cookie itself and skipped the "removed from
  the company" refusal too, so a removed member kept getting live updates;
  `app.py` now refuses both. After the
  first start `.env` is never read for passwords: they live only in the database,
  hashed, and change only in the app.
  invalid values create nothing and log why; `/auth/registration` reports
  `needs_setup` and the sign-in page shows the three lines to add. The migration
  (`20261201_instance_settings`) marks an install that already has organizations
  as set up, with its oldest organization as home.
- **Tried and replaced the same day: a setup page.** First a `/setup` page where
  the first visitor created the company (anyone reaching a fresh public server
  first could claim it), then the same page behind a one-time code printed in
  the server log (the Jenkins/Metabase pattern). Osas did not want anyone
  searching logs, and the installer already edits `.env`, so the owner moved
  there and the page, the `/auth/setup` route and the code were deleted. Trade-
  off accepted: the first password sits in `.env` until removed.
- **Invitation only.** `/auth/register` creates an account only for an address
  with a pending invite, and it no longer creates a company for anyone: it
  accepts the invites, which put the person in with the role and reach the
  inviter chose. An uninvited address is refused before anything is made. The
  refusal is checked before "email taken" and worded for both ("No invitation
  is waiting for this email. If you already have an account, sign in..."), so
  the form cannot be used to learn who has an account. Before setup, register
  answers 409. `OPEN_REGISTRATION` is gone.
- **Tried and dropped the same day:** sign-up open to approved email domains.
  On a one-company install every sign-up joins the company and reads its
  documents, so the only safe open mode needed a domain allowlist, a public-
  domain blocklist and an admin settings page. Osas chose invitation only:
  simpler, and the admin approves every person.
- **Invites without email.** Many installs have no SMTP. Team now shows the
  invite link with a Copy button when the email could not be sent (it used to
  say "Link copied below" and only log the link to the console). Invites are the
  only way in, so this is load-bearing.
- **Fixed in passing:** the sign-in page hid "create your account" exactly when
  an invited person arrived from an invite link, leaving a new invitee no way
  in. And any 422 on the invite form blanked the whole app, because a FastAPI
  validation `detail` is a list of objects and the toast rendered it raw;
  `ToastContext.toSentence` now turns anything into a sentence for every caller.
- **Passwords change only in the app.** `POST /auth/password/change` (current
  plus new; ends every other session and gives this browser a fresh one) backs
  the forced first-sign-in screen and **Settings > Password**. A reset link by
  email still works when SMTP is set up. `api/scripts/admin.py` was deleted
  2026-12-02: no operator commands. A `.env` password reset on restart was built
  and dropped the same day, because it let a file overwrite the database's
  password. Accepted gap: an owner who forgets their password on an install with
  no email has no way back in; a staff member can be removed and invited again.
- **Taking access away = removing the person in Team.** Somebody who belongs to
  no company is refused on their next request (`resolve_session` returns
  `no_company`, 403 in `core/auth.py`) and at login (`belongs_to_a_company`),
  with "You do not have access to Syntext right now. Ask your administrator."
  The hosted-era company pause (`organizations.status`, the suspend/resume
  switch) was removed 2026-12-02 (migration `20261202_drop_org_status`), along
  with `SETUP_TOKEN`: both existed only for a control plane that will not be
  built.

Tests: `test_first_run_setup.py`, `test_auth_local.py` (the `invite` fixture in
conftest invites an address before registering it).

### Language

Added 2026-12-02. Each person chooses their answer language in **Settings >
Language** (`users.answer_language`, migration `20261202_user_answer_language`,
`GET/PUT /api/v1/users/me/language`). Unset, the default, means "the same
language as the question". The server reads it for every question
(`routes/messages.py`) and for Write (`routes/drafts.py`); the client no longer
sends a language, and a `language` field from an older client is ignored. The
prompt sentence comes from `language/answer_language.py`. Settings used to have a
Language menu until the Vite rebuild (`bf5f1cf`) dropped it, after which every
question was sent as "english" and every answer came back in English.

Search is not per person and cannot be: meaning search already works across
languages (the default embedding, Qwen3, is multilingual), and exact-word search
is built over the documents with Postgres `'english'`, so a per-person search
language would mismatch the index and match nothing. Making exact-word search
handle documents in other languages means indexing each document with its own
language's rules: built 2026-12-05, below.

**Document language detection** (2026-12-05). Uploads used to send
`language=english` for every file, whatever it held, and nothing downstream
read it: the route took it, the worker passed it on, the reader ignored it.
That chain is gone. After a document's text is stored, ingest reads the first
20,000 characters of it back (segments, page order, so every reader is covered
the same way) and records the ISO 639-1 code in `files.language`
(`file_repo.detect_and_store_language`, `language/languages.detect_language`).
NULL means too little prose to tell (a scan with no text, a parts sheet), not
English. A failure to detect logs and never fails the document. The upload
response carries `language`. Documents ingested before this have NULL until
`python -m api.scripts.detect_languages` labels them from their stored text.

Detector chosen by measurement on our documents: the 24 benchmark PDFs (HVAC,
small-business, and the multilingual set in eleven languages, 1,343 pages).

| detector | documents right | single pages right | size |
|---|---|---|---|
| py3langid 0.4.0 (BSD-3) | 24/24 | 98.3% | 4.5 MB |
| lingua 2.1.1, low accuracy (Apache-2.0) | 24/24 | 99.5% | 96 MB |
| lingua 2.1.1, high accuracy | 24/24 | 99.5% | 96 MB, 1 GB in memory |

Every single-page miss, for either, was a wiring diagram or parts table with no
sentences. py3langid, because the job is one label per document and it does
that as well at a twentieth the size. If labels ever go per page or per chunk,
lingua is the measured better choice. All 18 processed dev documents (PDF, Word,
Markdown, plain text) came back `en`.

**Keyword search in each document's language** (2026-12-05). Every chunk was
indexed with Postgres's English rules (`chunks.tsv` generated from
`to_tsvector('english', …)`), and every question parsed with them, so a French
page was stemmed as English and a French question about it could not meet it.
Now each chunk carries `ts_config`, the Postgres config for its document's
detected language (`language/languages.postgres_config`: the registry's route, the
same-named built-in for other languages Postgres knows, `simple` for the rest,
`english` while undetected), and `tsv` is generated from it, so setting
`ts_config` reindexes the chunk. Detection at ingest sets it; migration
`20261205_chunk_ts_config` set it for existing chunks from `files.language`;
`api.scripts.detect_languages` sets it for anything ingested before.

The question is not language-detected. Search parses it once with each of the
29 configs and matches every chunk with the parse made by its own rules (`kw`
in `search/postgres.py`), so a Spanish question meets Spanish pages stemmed as
Spanish and English pages stemmed as English. The OR of all the parses is
matched first, which keeps the GIN index in play (checked with EXPLAIN).

Measured on the keyword arm alone, the 44 multilingual questions against the
13 PDFs' page text (scratch table, not the ingested chunks, which were still
queued):

| | answer page in top 10 | in top 100 |
|---|---|---|
| English rules for everything (before) | 17/44 | 33/44 |
| each page in its own language's rules | 27/44 | 36/44 |

Better on 23 questions, worse on 6, same on 15. Most changes are a rank or two: q2 (es) 9 → 20,
q10 (en asking the French guide) 64 → miss, q31 (de) 10 → 39. English-only
workspaces are unchanged by construction: on the small-business workspace the
keyword arm returned identical chunks in identical order for 31/31 questions,
and hybrid search took 62 ms. Not yet measured: the fused result on ingested
chunks (`retrieval_check` on the multilingual workspace), pending its ingest.
Vietnamese and Korean use `simple` (split on spaces; Korean keeps its
particles attached).

**Chinese word splitting** (2026-12-05). Chinese writes no spaces, so `simple`
kept a whole sentence as one token and keyword search never matched inside
Chinese. `public.cjk_pairs(text)` (migration `20261205_cjk_pairs`) rewrites
each run of Han characters as overlapping two-character pairs (社会安全税 →
社会 会安 安全 全税), after rejoining Han characters a line break split (PDF
text breaks words at line ends: 金 / 额). Text without Han characters comes
back unchanged. `chunks.tsv` is generated through it and search passes the
question through it, so both sides split alike. Traditional and Simplified
characters differ, so each matches only its own edition.

Measured on the keyword arm alone, the 9 benchmark questions with Chinese on
either side (seven added for this: Pub 17 in Simplified and Traditional, Pub
519 in Simplified), answer page in the top 10:

| splitting | Chinese questions, top 10 | all 51, top 10 |
|---|---|---|
| none (whole sentence one token) | 1/9 | 29/51 |
| jieba dictionary, MIT, 55 MB | 5/9 | 33/51 |
| two-character pairs | 7/9 | 35/51 |
| pairs plus single characters | 7/9 | 35/51 |

Pairs: no dictionary, no Python at index time, nothing new to install. Single
characters added nothing. Every non-Chinese question ranked identically, and
on the small-business workspace the keyword arm is identical for 31/31
questions after the reindex (hybrid search 36 ms). The two misses are q18, a
Chinese question about an English page (meaning search's job), and q45 (tips,
rank 17). Japanese kanji are paired too, kana left as is; unmeasured. Hangul is
not paired.

**Multilingual from day one** (Osas, 2026-12-05): translation and other
languages are part of the product, not a later add-on. Local: OCR, embedding,
translation, transcription. Cloud: answers and any vision model.

The test set is `api/evals/multilingual_benchmark.yaml`: 27 questions in seven
languages over IRS Pub 15 (English and Spanish, 2026), the CRA GST/HST guide in
French only (so an English question that finds it crossed languages), and IRS
Pub 1 in six languages (does the asker's language rank first?). Every page was
found in the PDF first. Loaded in dev workspace 19588 through the upload API.

OCR of scanned pages by language (measured 2026-12-05, `exp5`: real pages
rendered as clean and poor scans, scored against their own text layer by
character F1 / share of numbers back):

| page | Tesseract eng (prod) | Tesseract + language pack | RapidOCR default (PP-OCRv6) |
|---|---|---|---|
| Spanish, poor | 0.90-0.92 | 0.92-0.93 | **0.97** |
| French p15 table, poor (numbers) | 0.48 | 0.52 | **0.95** |
| Chinese, clean / poor | 0.21 / 0.24 | 0.91 / 0.68 | **1.00 / 0.99** |
| Russian | 0.08 | **0.94-0.95** | 0.11 (no Cyrillic) |
| Vietnamese | 0.68-0.71 | **0.95-0.99** | 0.78-0.90 |
| Korean | 0.12-0.14 | 0.41-0.75 | 0.03 (no Hangul) |

- Tesseract with English only, what production runs, cannot read Chinese,
  Russian or Korean scans at all.
- RapidOCR's default model reads Latin-script languages and Chinese best, but
  has no Cyrillic or Hangul. Its Cyrillic model (PP-OCRv5 mobile, detection
  side 2400 instead of 736) reached 0.96 recall at 1.00 precision on Russian.
  Its Latin model was worse than the default on Vietnamese.
- Tesseract's script detection (OSD, already installed) named the script of
  every scan right, clean and poor: Latin, Korean, Cyrillic. So the engine can
  be chosen per page without asking the uploader.
- Korean is open: every engine stops near half the page. RapidOCR's Korean
  model is 0.99 precise but finds 0.58 of the text; it draws ~45 boxes where
  the page has ~75 lines, merging the two columns' lines into boxes too long to
  read. Not the confidence cut-off (0.0 finds 0.61). Needs columns split
  before OCR.
- Checking the yardstick: the Korean text layer is NFC syllables, no jamo or
  private-use codes, so the low score is the OCR, not the reference.

**Scan OCR chosen per document** (2026-12-05, built from the table above).
Docling's OCR was Tesseract with English only, for every document. Now
`docling_processor._ocr_route` picks a reader per PDF from
`language/languages.ocr_route`, and Docling runs it (`RapidOcrOptions` or
`TesseractCliOcrOptions`, one cached converter for the last route used):

- Text layer present: the document's detected language picks the route, so a
  born-digital Russian manual's figures are read with the Cyrillic model.
- A scan: one page is read with RapidOCR's default model (PP-OCRv6: Latin
  scripts, Chinese, Japanese) and its language detected with a probability
  (`detect_language_scored`). Confident (0.9 or more) picks the route; that is
  how Vietnamese reaches Tesseract's Vietnamese pack. Not confident means a
  script the default cannot read, or too few words to tell (a sign). Then every
  reader reads the widest lines and the one surest of the most line wins
  (`_best_reader`, 2026-12-14; about 9 s, once per document). It picked right on
  14 of 14 pages and 31 of 33 signs. Tesseract's script detection did this job
  before and needs a page of text: it sent an English sign to the Cyrillic
  reader, which added a digit to a phone number, and left signs in six scripts
  with a reader that knows none of them.
- Arabic script goes to Tesseract's `ara`, `fas` and `urd` packs (3 MB). PP-OCR's
  Arabic reader returned every line backwards and dropped the numbers. Turning
  the lines round (python-bidi) got words right to 89% Arabic, 62% Persian, 19%
  Urdu; Tesseract reads 100, 97 and 97%, with the numbers.
- RapidOCR's step for upside-down lines is off outside the default reader. It
  turned good Hindi lines over: 0.07 of a page's characters right with it, 1.00
  without. Every script in the table now reads 0.99 or better on a clean page
  drawn by macOS; poor scans outside the benchmark languages are not measured.
- RapidOCR keeps `use_det` and `use_rec` from one call to the next. Never pass
  them to the shared `_ocr_engine()`.
- Why not OSD first, as planned: on the benchmark pages its confidence ran
  from 1.4 to 36 and it called a clean Dutch page Cyrillic, which would have
  sent it to a reader that cannot read Dutch. The first reading separates
  cleanly: readable pages 0.98-1.00 sure of their language, Russian 0.11-0.15,
  Korean 0.49-0.65.
- Routes: `rapidocr:default` for Latin scripts and Chinese, `rapidocr:cyrillic`,
  `tesseract:vie`, and for languages outside the registry the PP-OCR model for
  their script. The image bakes every route in (`docling-tools models download
  rapidocr --rapidocr-backend-lang ...`, 86MB; `tesseract-ocr-vie`), and
  `test_language_coverage` fails if a route's model is not in the Dockerfile.

Measured through the real reader (`read_document`), 11 pages in 11 languages
rendered as image-only PDFs, clean (200 dpi) and poor (150 dpi, tilted,
blurred, noisy, JPEG), scored against each page's own text layer. The
yardstick was checked first: a born-digital page through the reader scores
0.972 (the reader drops page furniture on purpose).

| page | Tesseract eng, clean / poor | routed, clean / poor | route |
|---|---|---|---|
| English Pub 15 p24 | 0.97 / 0.91 | 0.97 / 0.97 | default |
| Spanish Pub 15 p31 | 0.97 / 0.83 | 0.97 / 0.97 | default |
| French CRA p15 (table) | 0.94 / 0.86 | 0.95 / 0.96 | default |
| Portuguese GDPR p52 | 0.96 / 0.73 | 0.99 / 0.97 | default |
| German GDPR p52 | 0.97 / 0.65 | 0.99 / 0.98 | default |
| Italian GDPR p52 | 0.98 / 0.64 | 0.98 / 0.99 | default |
| Dutch GDPR p52 | 0.99 / 0.43 | 0.99 / 0.95 | default |
| Chinese Pub 17 p3 | 0.21 / 0.21 | 0.96 / 0.97 | default |
| Russian Pub 1 | 0.08 / 0.08 | 0.86 / 0.95 | cyrillic |
| Vietnamese Pub 1 | 0.70 / 0.63 | 0.97 / 0.79 | tesseract vie |
| Korean Pub 1 | 0.11 / 0.13 | 0.68 / 0.56 | korean |
| **average** | **0.72 / 0.56** | **0.94 / 0.91** | |

What it costs, and what got worse:

- Time: a fully scanned page takes 30-45s on the Mac against 10-20s. On a
  born-digital manual, where OCR only reads image regions, RapidOCR was
  faster: Goodman GVXC p85-99 in 318s against 383s.
- Memory: RapidOCR's detection only enlarges images, never shrinks them, so
  that section peaked at 3.64GB in a worker allowed 4GB. Capped at 2000px
  on the long side (`RAPIDOCR_PARAMS`): 3.07GB (Tesseract 2.99GB), the same
  text out, and the scans read as well or better (average clean 0.937).
- Numbers on clean scans: 0.84 of them back with Tesseract, 0.78 routed,
  mostly Russian (0.80 → 0.73) and Korean (0.80 → 0.20, the column problem).
  On poor scans numbers rose 0.52 → 0.74.
- Vietnamese poor: 0.79 inside Docling, where Tesseract's Vietnamese pack read
  0.95 on the whole page in exp5. Still far above 0.63; not investigated.
- Korean stays not ready (0.68 / 0.56): the two-column merge above.
- One reader per document: a PDF that mixes scripts across pages gets the
  reader for its first sampled scanned page's language.

Not yet measured: the HVAC benchmark on a re-ingest with this reader (the
re-ingest running on 2026-12-05 used Tesseract), and the multilingual
benchmark end to end.

**Language coverage by component** (audited 2026-12-05). A language is
supported only when every row covers it. ✓ measured or shipped, ~ claimed by
the package but not measured here, ✗ missing.

The code holds the same facts in `api/language/languages.py`: one entry per
language, each component's route (e.g. `postgres:french`, `rapidocr:cyrillic`)
and the evidence. `SUPPORTED` is English only; `TARGET` is en fr es pt de it nl
zh ru vi. `api/tests/test_language_coverage.py` fails the build when a
`SUPPORTED` language has any component not ready or has no questions in
`multilingual_benchmark.yaml`, when a route names a Postgres config or RapidOCR
language the installed versions lack, or when a ready Tesseract route's
language pack is not in the image. Checked 2026-12-05: adding German to
`SUPPORTED` fails two tests. `python -m api.language.languages` prints the table.
The benchmark asks questions in all ten target languages (44 questions);
Portuguese, German, Italian and Dutch use the GDPR from EUR-Lex, one PDF per
language with identical pagination, and there is deliberately no English GDPR
in the workspace. Update the registry and this table together.

| component (package, licence) | en fr es pt de it nl | vi | zh | ja | ko | ru | ar | hi |
|---|---|---|---|---|---|---|---|---|
| born-digital text (pypdfium2) | ✓ | ✓ | ✓ | ~ | ✓ | ✓ | ~ RTL order | ~ |
| scan OCR, chosen per document (RapidOCR Apache-2.0, Tesseract) | ✓ default, measured | ✓ Tesseract vie, measured | ✓ default, measured | ~ default | ~ korean, clean page 1.00, poor two-column 0.56 | ✓ cyrillic, measured | ~ Tesseract ara, clean page 1.00 | ~ devanagari, clean page 1.00 |
| chunk tokenizer, embeddings (Qwen3-Embedding-0.6B, Apache-2.0, "100+ languages") | ~ | ~ | ~ | ~ | ~ | ~ | ~ | ~ |
| exact-word search (Postgres 16 text search) | ✓ each document indexed in its own language, measured | simple | ✓ two-character pairs, measured | ✓ runs of three, measured | ~ particles stay attached, 67% | ✓ config | ✓ config | ✓ config |
| answers (gpt-oss-120b, MMMLU 14 languages) | ~ es fr pt de it; en, nl not in MMMLU | ~ not in MMMLU | ~ | ~ | ~ | ~ not in MMMLU | ~ | ~ |
| translation | ~ see Translate a document | | | | | | | |
| transcription (Whisper large-v3-turbo, MIT, ~99 languages) | ~ not installed | ~ | ~ | ~ | ~ | ~ | ~ | ~ |
| language detection (py3langid, BSD-3) | ✓ | ✓ | ✓ | ~ | ✓ | ✓ | ~ | ~ |
| interface | en only | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |

- Postgres turns a whole Chinese sentence into one token
  (`to_tsvector('simple', '2026年社会安全税的工资基数是多少')` is one lexeme), so
  exact-word search can never match inside Chinese, Japanese or Thai text;
  Korean splits on spaces but keeps particles ("납세자는"), so "납세자" misses.
- Translation licences: NLLB-200 (the usual "600M offline translator") is
  CC-BY-NC 4.0, non-commercial: not shippable. MADLAD-400-3B-MT is Apache-2.0
  (400+ languages). The cloud answer model can also translate. Unmeasured.
- Whisper turbo is large-v3 with 4 decoder layers instead of 32; per-language
  error rates are published for large-v3 only.

### No billing, no hosting

Automated onboarding and billing (Stripe Checkout, an /activate page, webhooks)
were built inside the app on 2026-11-30 and taken back out the same day
(59f5391). On 2026-12-02 hosting was dropped altogether, so there is no control
plane for them to move to either. The old Stripe work sits on the local
`hosted-control-plane` branch as history only. Do not add payment or hosting
code back into this repo.

## Backup and restore

Added 2026-12-02 (strategy phase 1). `./syntext backup` writes one dated tar.gz:
`database.dump` (pg_dump custom format, one consistent snapshot), `files.tar`
(the `/app/data` volume, local storage only), `settings.env` and a manifest
(schema revision, counts, commit). `./syntext restore <file>` checks the schema
revision exists in the app's IMAGE (not a checkout: production has none), asks
for `RESTORE`, takes a safety backup, stops app and worker, restores the database
as `DROP SCHEMA public CASCADE` + the dump in ONE transaction, replaces the files,
keeps the current `.env` (the backup's goes to `.env.from-backup`), and starts
with migrations. DB access: connection read from the app container's env,
pg_dump/pg_restore run in a throwaway `postgres:<server major>-alpine` on the
app's network, so it works for the bundled database and for a managed one.
Flags `--compose/--app/--worker/--env-file` cover other layouts, such as local dev
(`docker-compose.local.yml`, `syntextaiapp`). Production runs it from the checkout
with the defaults. The script also ships inside the app image (Dockerfile).

**Nightly, automatic.** `./syntext schedule [--keep N] [--hour H]` installs one
marked crontab line (`# syntext nightly backup`; `unschedule` removes it, nothing
else in the crontab is touched) running `backup --keep N` (default 7) with an
explicit PATH, logging to `backups/backup.log`. Production's crontab has it (see
"Production: the home server"), so it backs itself up nightly with no command typed. Keep 7, not 1, on purpose: a mistake made at 11 pm would
otherwise be backed up over the only good copy. Tested: the crontab edit
preserves other jobs and is idempotent (an early version piped `crontab -l` into
`crontab -` and lost another job when the writer truncated first; it now reads the
whole crontab before writing); the exact cron command runs under `env -i`;
rotation leaves the newest N. Options are accepted before or after the command
(`schedule --dry-run` once installed a real job because options were only read
before the command name).

Tested on the local dev install: backup; then a user added and a file deleted and
another added; restore brought back exactly the backup (user gone, file back,
extra file gone, schema same) and `search_parity` returned 153 of 153 identical,
so the database including vectors came back whole. Refuses a newer-schema backup
and cancels cleanly on anything but `RESTORE`. Bug found while testing: the
client containers ran with stdin attached and swallowed the typed `RESTORE`;
stdin is now attached only where data is piped in.

**Updating, automatically.** Added 2026-12-05. `./syntext update` follows a
release branch (`--branch`, default `master`): fetch; nothing unless the branch
moved forward; refuses a rewritten branch or edited tracked files; `backup`;
`git merge --ff-only`; `compose up -d --build` (build while the old version
serves; the migrate service runs first); wait up to 5 min for the app's
healthcheck. Not healthy: `git reset --hard` to the old commit, and if
`alembic_version` changed, rebuild and `restore --yes` the pre-update backup
(old code cannot run a newer schema); otherwise just redeploy the old commit.
The failed commit is written to `.git/syntext-update-failed` and skipped until
the branch moves again (`--retry` overrides), so a bad release costs one
attempt, not one every 5 minutes. `flock` keeps checks from overlapping.
`./syntext autoupdate [off]` installs a marked crontab line (`# syntext
auto-update`) running `--quiet update` every 5 min into `backups/update.log`.
Tested end to end on a miniature install (git remote, Postgres, migrate step,
app with a healthcheck): no-op, good release, bad release that changed the
schema (code and database back, rows written before the update kept), bad
release with the schema unchanged, failed release skipped on the next check,
fixed release after it deploys, tracked-file edit refused; crontab edits
against a stand-in `crontab` keep other jobs.

Bugs found by that test: `update` called `backup` in a subshell, so the database
settings it loaded never reached the schema check (now loaded in `update`).
And `restore` tested `compose config --services | grep -qx migrate`: `grep -q`
exits at the first match, compose fails writing to the closed pipe, pipefail
makes the test false, so every restore took the `compose start` branch, which
restarts existing containers. After a failed update those hold the failed
version, so the rollback re-ran its migration. Now `grep -x ... >/dev/null`, and
`up -d` recreates containers from the current image.

**The double-click launcher does the same** (2026-12-23, `launcher/update.go`).
It used to pull and start whatever was newest with no backup. Now, when the image
changed, it dumps the database to `~/Syntext/backups/syntext-backup-before-update-*`
(newest 3 kept, readable by `./syntext restore`, uploaded files not included
because an update never touches them), starts the new version, and if it does not
answer, or Docker has restarted it five times, puts back the old compose file,
image and, if the schema moved, the database. A version that failed is not tried
again. Checked for real on a Mac: an update whose migration dropped
`organizations` and whose app would not start was undone in under a minute with
the data back. People have it only once they download the launcher again.

## Without Docker

Osas, 2026-12-22: "i want a docker free app". `api/desktop.py` starts what
docker-compose.selfhost.yml starts, as plain programs: PostgreSQL, the schema step,
the worker, the app and speech. It runs on Linux only.

**There was a Windows version**, built and tested in December 2026 (34 of the 36 lines
below, on a clean Windows) and never offered. Removed 2026-12-27, once the server was
Linux only and people use it in a browser. The last commit that has it is `2477eb6`:
`windows/`, `.github/workflows/windows.yml` and the `WINDOWS` branches in
`api/desktop.py`. `api/core/storage_backends.py` still changes file names Windows
cannot store: harmless, and that folder needs a benchmark run to release, so it goes
with the next change there. The Windows and Mac downloads that use Docker
(`launcher/`) are something else and stay.

- **Data** is in `~/.syntext`, apart from the program in `~/.syntext-app`. Updating or
  uninstalling leaves it alone. A `.env` there works as it does with Docker.
- **Everything ends together.** The app and worker each watch the start program and
  end when it does (a pipe from it closes), so a stop, a crash or a forced end leaves
  nothing running. A database left behind is stopped on the next start.
- **An update backs up first** (`backups/`, the last three), like the launcher.
- **Audio and video.** Speech is the same `speech/app.py`, always on, using no memory
  to speak of until a recording is added. Its model (1.6 GB) is downloaded then, into
  the data folder, so an update keeps it and people with only documents never wait.
- **An NVIDIA card** is used for speech, as `speech-gpu` does with Docker. The first
  recording on a PC that has one fetches NVIDIA's libraries (1.2 GB, fixed versions,
  checksums) while the processor starts on it. They are then tried in a program of
  their own, since a card or driver that does not suit them can end the program that
  asks. If that works, the next ten minutes of recording go to the card; if not, or if
  the card fails later, the processor carries on, and Syntext's window says why.
  cuDNN has to be the version inside ctranslate2 (9.10.2.21 in 4.9.4).
- **Backup and restore** (`syntext backup`, `syntext restore`) use the file `./syntext backup` writes, so an install can move from Docker to
  this. `DAILY_BACKUPS=7` in `.env` makes one a day while Syntext runs.
- **Only this computer can open it**, until `SYNTEXT_HOST=0.0.0.0` is in `.env`.

Tried and dropped: `pixeltable-pgserver`, PostgreSQL as a Python package. Its
pgvector is compiled for new processors and died here with "Illegal instruction".
The installer has the official PostgreSQL, and pgvector built for any processor.

**The rule for platforms** (Osas, 2026-12-24): "if we cant support on every platform
then we should support only what can give us complete feature parity". `LIST` in
`desktop/check.py` is everything Syntext does, 39 lines, each with a test on an
installed Syntext. A platform is offered when every line is proven on it, and not
before. A new feature gets its line there first; `test_desktop.py` fails while a line
has no test, or a kind of document is missing from it.

The first version left out audio and video without asking, which is why the list
exists. Making it found: speech, backup and restore, `WATCH_FOLDER`, `APP_PORT`, the
fonts for Hindi and Thai drafts, going back when an update does not start, starting
with the computer, and PostgreSQL 16 where production has 17, whose backups 16 cannot
open. The Cloudflare tunnel and Ollama are other people's programs with their own
installers; Syntext reaches both at localhost.

It also found faults that Docker installs had: PyAV 19 refused every recording (fixed at
18 in `speech/requirements.txt`); a planner that never searched could say nothing was
found (it now searches with the person's own words first); and Write, Translate and
Tidy never worked with a private model that takes no `reasoning_effort`, as most small
ones on Ollama (`llm_service._TAKES_NO_EFFORT`).

- **Going back.** The installer keeps a copy of itself and of the one before. When a new
  version never becomes healthy, the one before is installed again and puts back the
  database from just before the update. Tested by breaking an installed version.
- **Starting with the computer** is `syntext service on`.

### Linux

`linux/build.sh` makes one file, `Syntext-linux.run`: `sh Syntext-linux.run`, no root.
The program goes to `~/.syntext-app`, documents and data to `~/.syntext`; `--service` is
for servers. It needs a 64-bit Intel or AMD computer and a Linux from 2018 or later.
PostgreSQL and pgvector are built from source on an old Linux (`linux/database.sh`), for
any folder and any processor; tesseract is conda-forge's with its libraries beside it;
the fonts are the Docker image's.

On production's own computer (Ubuntu 26.04, GTX 1060), beside the live install and
without Docker: a recording heard on the card, YouTube, and an answer from models
there. It built the installer itself in about 20 minutes.

Tried and dropped: conda-forge's PostgreSQL, which looks for its files where it was
built and not where it is.

### A server on Linux without Docker

Osas, 2026-12-26: keep the Docker image for whoever wants it, and run production
without it, close to the hardware. Four things were missing next to the Docker server:

- **It updates itself.** `syntext autoupdate on` (`api/desktop_updates.py`) looks every
  5 minutes. The installer of each `master` push goes to ghcr.io as
  `syntextai:linux`, beside the Docker image, after it passes the list. About 1.5 GB
  each time, resumed when cut short, and run only if its SHA-256 is the registry's.
  A version that does not start, or does not answer within 10 minutes, is replaced by
  the one before and not tried again (`syntext update --retry` does).
- **The owner's PostgreSQL settings** are in `~/.syntext/database.conf`. Syntext
  writes `syntext.conf` at every start and that file includes theirs, after our memory
  setting and before our address and port, since the last value wins.
- **Valkey**, Redis under its free licence, comes with it: the home page demo has its
  queue there, and it also keeps answers to repeated questions and announces work at
  once.
- **Ollama and the Cloudflare tunnel** as services of the computer:
  `sudo bash scripts/server-setup.sh --without-docker`. The name `app` is added to
  /etc/hosts, so a tunnel that points to `http://app:3000` for Docker needs no change.
  Only one of the two installs may have the tunnel on, or visitors land on either.

### One line on a rented server

Osas, 2026-12-27: the server runs on Linux only, people use it in a browser on any
device, and installing it must be plug and play. So the home page and README say
one thing: `curl -fsSL https://syntextai.com/install.sh | sudo bash`
(`frontend/public/install.sh`, Ubuntu 22.04 or later, Intel or AMD, 8 GB). The Mac
and Windows launcher stays as a way to try Syntext. There is no
other server version.

- **No domain needed.** Let's Encrypt has given certificates for plain IP addresses
  since January 2026, for 6 days each. Caddy asks for the `shortlived` profile and
  renews them. `default_sni` is needed because a browser does not say which IP
  address it wants. A domain can come later: the same line with the name at the end.
- **Its own user, `syntext`,** since cloud servers often sign in as root and Syntext
  should not run as root. `/usr/local/bin/syntext` runs its commands as that user.
- **Only Caddy faces the internet.** Syntext answers 127.0.0.1, so the setup link is
  never sent without HTTPS. `syntext link` shows it again until setup is done.
- **It refuses before changing anything**: too little memory, ARM, ports 80 or 443
  taken, a domain that points elsewhere.
- **Tested** by the `cloud` job in linux.yml with Pebble, Let's Encrypt's own test
  server, in a clean Ubuntu 22.04 and 24.04. GitHub's machines cannot be reached from
  outside, so the real Let's Encrypt is proven only on a real server.
- **`sudo -u syntext env XDG_RUNTIME_DIR=...`, never the setting before `sudo`'s
  command:** where /etc/environment or PAM sets it, sudo hands over that one, and
  `systemctl --user` asks the wrong person's session ("Operation not permitted").
- **A model on the same computer indexes one batch at a time** (`EMBED_CONCURRENCY=1`,
  set by `api/desktop.py`; 2026-12-27). Ollama shares its time between the requests it
  holds, so four batches of 50 all pass the 180 second limit together, and the work is
  thrown away. Measured with the real code and a stand-in model, 200 passages needing
  200 s: four at once gave up after 963 s, one at a time finished in 232 s. It is also
  why a PDF took a slow GitHub machine 25 minutes. The Docker version still sends four.
- **A search model on the same computer is loaded as Syntext starts** (`keep_search_ready`
  in `api/desktop.py`; 2026-12-28). After a full restart of the home server the first
  search waited its 8 seconds (`EMBED_WAIT`) while Ollama read the model from a cold
  disk, then went by exact words alone, saying so only in `app.log`. Asked again every
  12 hours, because Ollama puts an idle model away (after 24 hours on that server).
- **Order of a release:** the line downloads what the `publish` job puts in the
  registry, about an hour after a `master` push.

## Python and package versions

The image runs Python 3.12 (supported to October 2028) since 2026-12-23. On 3.10,
which ended in October 2026, pip silently kept serving old versions: Pillow stayed
at 12.3.0 with 43 published holes, and it opens the images people upload. GitHub's
alerts showed only two, because they read the files in the repo and not what gets
installed. To see everything, run `pip-audit` inside the image and `npm audit` in
frontend/. After the move npm lists nothing and pip-audit lists one: Pillow
CVE-2026-137940, which has no fix yet. It cannot check the CPU build of torch.

Checked on 3.12: all 866 tests, and eight Goodman pages plus one scanned page read
exactly as on 3.10. Three things came up:
- SQLAlchemy is held below 2.1, which changes the default database driver and no
  longer installs greenlet. Any fresh build would have hit it.
- From Python 3.11 a time limit raises TimeoutError, which is an OSError, so a job
  past its limit was tried again. `_retryable` now excludes it.
- Every package also has a Windows build (178, 467 MB), which matters for an app
  without Docker.

## What a document leaves in storage

Everything a document owns is `workspaces/<workspace>/<file id>-*`: the upload,
`figure-p<n>.png` for its diagram pages, `reading.json.gz`, and for a recording
`heard-<second>.json.gz`. `utils.remove_document` is the one way to delete a
document and `move_document` the one way to move one. Until 2026-12-23 both
touched only the upload, so the pictures stayed behind; pictures an old move left
in another workspace are found through `segments.meta_data` and go too.
Documents deleted before then may still have pictures in storage. Deleting the
workspace removes them.

**The reading** (Osas, 2026-12-23) is what Docling made of the document, saved
before chunking: its own structure (headings, lists, tables, and where each sits
on the page) and the chunks cut from it. A run that stopped after reading, such as
an AI outage, goes on from it instead of reading again. Goodman GSZC7, 104 pages:
about 10 minutes to read on a busy dev Mac, 0.7 MB kept beside a 5 MB PDF. It is used only by
the same reader: raise `READER_VERSION` in docling_processor.py when a change
should read documents afresh. `reingest.py` forgets it first. Documents read
before this have none until they are read again.

## When a document fails

A document is retried only for what waiting can fix. `_post_json(raise_unavailable=
True)` turns no connection, a timeout, 429 or a 5xx into `ProviderUnavailable`; the
worker puts the run back with `run_after` 1, 5, 15 and 60 minutes later, counted in
the payload so it does not use up `attempts` (those are for a dead worker). Pages
already stored are skipped. A refused key or an unreadable file fails at once.
Either way a person can press Try again (`POST /files/{id}/retry`), which repeats
the last run's payload. Until 2026-12-23 three quick tries, about 7 seconds, then
failed the document for good.

Questions, uploads and add-on runs each have their own lane and their own count
per person. Counted together, someone with three uploads waiting could not get an
answer until one finished.

## Production: the home server

**Without Docker since 2026-12-27.** The installed Linux version runs as the user
service `syntext`, with data and settings in `~/.syntext`, and updates itself
(`syntext-update.timer`). Ollama and `cloudflared` are system services. Same data,
same tunnel: 106 s down, every table with the same row count. What the move needed:

- `APP_URL=https://syntextai.com` in `.env`. Unset, this version uses
  `http://localhost:3000`, which breaks file links and sign-in cookies.
- `DO_EMBEDDINGS_URL=http://127.0.0.1:11434/v1`: the name `ollama` exists only in Docker.
- Add-ons copied by hand: a Docker backup does not hold them.
- **The dump made without `pgcrypto`** (`pg_dump --exclude-extension=pgcrypto`). Every
  install from before 2026-12-24 has that unused extension, the version without Docker
  does not, and `syntext restore` failed on it. Migration `20261227_drop_pgcrypto`
  removes it, so for anyone else: update the Docker version, back up, then move.
- Both tunnels on during the preparation, safely, because both led to port 3000.

It answers 127.0.0.1 only; the Docker version also answered the home network. Docker,
its volumes and `~/syntext` were removed from the server on 2026-12-28, so there is no
switch back. One last copy of that setup (backup, `.env`, the DigitalOcean backup) is in
`~/before-docker-removal`. The rest of this section describes the Docker setup before that.

Since 2026-12-05 syntextai.com runs on a Dell G3 3779 laptop at home (i7-8750H,
16 GB, GTX 1060 6 GB, 1.8 TB) on Ubuntu Server over Wi-Fi, reached from the Mac
as SSH alias `syntext` (key `~/.ssh/syntext_server`). It runs
`docker-compose.selfhost.yml` from `~/syntext` on `master`, Postgres 17
(`POSTGRES_TAG=pg17`: restored from the managed PG17 database; pg_restore cannot
read a newer server's dump into an older one), `COMPOSE_PROFILES=tunnel` with a
Cloudflare Tunnel (`cloudflared` service) carrying syntextai.com and www to
`http://app:3000`. DNS moved from GoDaddy to Cloudflare (registrar still
GoDaddy); the SendGrid records (`em1454`, `s1/s2._domainkey`) must stay DNS
only, never proxied. Nightly backup at 00:00 (keep 7) and `autoupdate` in the
user's crontab (autoupdate on since 2026-12-05; release 04ec817 was the first
checked by it). Backups are on the same disk as the data: an off-site copy is
still to do. `scripts/server-setup.sh` turns a fresh Ubuntu Server into this
(lid ignored, sleep masked, Wi-Fi asked for, Docker, clone); download it and run
with `sudo bash`, never `curl | sudo bash`, which leaves its questions unable to
read the keyboard. Claude's own shell cannot reach the home network (macOS
local network permission); it drives the server through the Terminal panel.

Production's `.env` has no `APP_URL`; the address comes from the first of
`CORS_ORIGINS` (`api/core/urls.py`). Until 2026-12-10 the compose file defaulted
`APP_URL` to `http://localhost:3000`, which beat that fallback: every signed
file link, the setup link and the Secure flag on sign-in cookies were built for
localhost, and the browser refused to play the first recording (media-src). The
default is now empty.

The app's healthcheck gives a start 3 minutes (`start_period: 180s`) before a
failure counts. At 40 s, a222cf1 (2026-12-09) took a little over 2 minutes to
answer on a busy network, was marked unhealthy, and was rolled back with
nothing wrong in it; `./syntext ... update --retry` then deployed it.

The DigitalOcean droplet and its managed database were retired on 2026-12-05.
Its final backup is on the server as `backups/digitalocean-final-20261205.tar.gz`
(named outside the `syntext-backup-*` pattern, so rotation never removes it).
The "Deploy SynTextAI" GitHub workflow, `deploy.sh` and `docker-compose.yml`
targeted the droplet and were deleted on 2026-12-09.

## A watched folder

Added 2026-12-17 (`api/watch.py`, `api/routes/watch.py`,
`frontend/src/components/WatchPanel.tsx`). Osas, asked whether connectors make
self-hosting hard: "we can just monitor the one drive". OneDrive, Dropbox,
Google Drive for desktop and iCloud all keep an ordinary folder, so watching it
needs no app registered with Microsoft or Google, no sign-in to keep alive and
no public address. It is the first connector, and the one that suits an install
on one computer.

- **Set up:** `WATCH_FOLDER` in `.env`, mounted read-only at `/app/watched` in
  the worker only. An owner or admin picks the workspace in Settings; documents
  are added as that person, through `add_document_bytes`, the same path as an
  upload, and only while they may still upload there.
- **A check a minute** in the worker, one worker at a time (advisory lock).
  Polling, because file events do not cross Docker Desktop's mount reliably.
  New files are added; files changed in the last 30 s wait; hidden and Office
  `~$` files are skipped.
- **A changed file** gets a new document; the old one keeps answering until the
  new one is processed, and stays if the new one fails.
- **A removed file** is removed, except when the folder is missing or empty, or
  more than half of it vanished at once: then nothing is removed and Settings
  says why. A drive that did not mount must not empty a workspace.
- **A document someone deleted in Syntext** stays deleted until its file changes.
- **Same name in two subfolders:** the second is "<subfolder> - <name>", for
  the one name per workspace rule.
- **Kept** in `addon_settings` under "syntext" (no migration): the choice, each
  file's size, time and document, and the last check's report.
- **Checked** 2026-12-17 in a throwaway install: three files added within a
  minute, a changed file re-read and the old version removed once the new one
  was ready, a question answered from the new version, a deleted file removed,
  and an emptied folder left everything in place with the warning shown.
  `test_watch.py` covers each rule.
- **Not done:** a folder on another person's PC sending to a team server (the
  desktop app would watch and upload; it only works while that PC is on), and
  mail or chat, which keep no readable files and need their own connectors.

## Search engine boundary

Added 2026-12-02. All search goes through `store.search_index.search(...)`, a
`SearchIndex` (`api/search/base.py`), so the engine can change: Postgres for the
web image today, SQLite (FTS5 + sqlite-vec) planned for a desktop app from the
same code. The contract: scope is enforced inside the engine, replaced documents
do not answer unless named, failure raises `SearchUnavailable` (never `[]`), and
results carry chunk_id, file_id, segment_id, content, file_name, file_url,
page_number, meta_data, hybrid_score. The Postgres engine is
`AsyncFileRepository.hybrid_search` moved unchanged into `api/search/postgres.py`;
`search_parity.py` showed 153 of 153 searches identical after the move.
`test_search_is_contained.py` fails the build if search SQL appears outside
`api/search/`. Indexing is deliberately not in the interface yet: in Postgres
(and SQLite as the whole database) the index lives in the document tables;
add/remove hooks come with the first engine that keeps its own copy.

Next on this path: the other Postgres-only pieces (the worker's `SKIP LOCKED`
job queue, Redis for live updates and rate limits, migrations), then a SQLite
engine measured with `search_parity.py` against Postgres before any desktop app.
Per-document language for exact-word search belongs inside each engine.

**One retrieve step** (2026-12-09, `api/query/retrieval.py`). Every caller (the
search tool, the search page, the Claude connector, Write, the backup answer
path) calls `retrieve(store, ...)`: embed, hybrid search, optional rerank. If
the embedding call fails, the search runs keyword-only (`query_embedding=None`
empties the vector arm) and logs `retrieve.keyword_only`, instead of failing.
Reranking is on with DeepInfra, off with any other provider unless `RERANK_URL`
names an address, and `RERANK_URL=off` turns it off. `api/query/retrieval.py`
holds the reasoning and the numbers.

## Add-ons

Added 2026-12-11, contract v1 approved by Osas the same day (the plain-words
contract doc is https://claude.ai/artifact/Ez3QxCmPCup3XYKQ7S91Y4; the public
guide is `docs/DEVELOPERS.md`). Syntext is free; Osas Inc sells add-ons
(industry readers, workplace tools, Slack/Teams/WhatsApp connectors) that run on
the customer's own servers. Common file types and speech stay in the free core.
Only Osas Inc's own add-ons ever run on servers we operate.

**Trusted code, not a sandbox.** `api/core/addons.py` imports each package in
`/app/addons` (compose mounts `./addons`, gitignored) and calls `register(app)`
before the SPA catch-all mount. An add-on then has the app's full reach. Version 1
is trusted add-ons only: no marketplace, never described as sandboxed. Isolated
add-ons (own process, declared permissions, sandboxed pages) would be a separate
project, needed only if others ever sell add-ons.

**The label** (step 1, 2026-12-11). `addon.json` beside `__init__.py`: name (the
folder), version, contract, description, optional `requires`. Read before the
import, because importing runs the code; no label, a bad one, or a contract not
in `CONTRACT_VERSIONS` refuses the add-on with a plain log line and none of its
code runs (`test_addons.py` checks six bad labels leave no trace).

**The toolbox** (step 2, first half, 2026-12-12). `api/addon`, imported as
`from api import addon`; an add-on imports nothing else from Syntext. It is
`api.addon` and not `syntext.addon` because `/app/syntext` is the backup script.
Helpers: router (signed-in by default), Context (user, answer language, device,
can/require), documents (in_workspace, get, pages, transcript, original), search
(wraps `retrieve`), models.ask (`gradient_chat`, same usage records), results
(save_draft; save_file through `core.utils.add_document_bytes`, which draft
approval now shares instead of keeping its own copy), settings (`addon_settings`,
migration 20261212_addon_settings), database (own tables, `addon_<name>_` prefix
enforced), static. Every helper checks permission on every call against the
database as it is now; a document the person cannot read is 404, never 403, so
ids elsewhere stay unknown. `test_addon_toolbox.py` drives the sample add-on in
`api/tests/addon_fixtures/toolbox_demo`, fails if it imports anything but the
toolbox, and checks refusals for another workspace, read-only staff, and a
person removed mid-way.

**Device, first piece.** The device module had no code before this. `apiFetch`
now sends `X-Syntext-Device: kind=phone|tablet|desktop; installed=0|1; width=N`
(touch plus the screen's short side decides phone or tablet; a mouse means
desktop). `addon.context.read_device` reads it, falling back to the user agent,
and never raises. Sound capability comes with the speech features.

**Jobs and events** (step 3, 2026-12-12, `api/addon/jobs.py`). `@addon.job`
declares; `addon.jobs.start` checks `needs` and enqueues an `agent_runs` row,
run_type `addon_job`, priority 300, max_attempts 2. No new queue: the worker's
claim, lease renewal and sweeper apply unchanged. The worker imports add-ons at
start (`core.addons.load_for_worker`, label check, no `register`) and runs jobs
through `run_job` in their own lane: `ADDON_CONCURRENCY` (1), its own room in
`MAX_INFLIGHT`, and `fetch_pending_runs` never claims more in a lane (question,
upload, add-on) than the lane runs, because a claimed run waiting on the
semaphore would still hold an in-flight slot another lane could use. Control and progress live in the run's
`result` JSON, written with one atomic `||` merge so a stop from the app and
progress from the worker never overwrite each other. Every attempt first removes
the outputs the last attempt recorded (drafts and files saved through
`addon.results` inside a job), which is what makes a retry, a reclaimed run after
a dead worker, a stop and a timeout all leave one copy or none. Retry only on
502/503/504 or a connection error; refusals (4xx), bugs and timeouts fail at
once with a plain message. Five waiting or running jobs per person.
`GET /api/v1/addon-jobs/{id}` and `POST .../stop` go through the toolbox (404
outside the workspace; stop by the starter or someone with DELETE). Events
(`on_document_ready`, `on_document_deleted`) were here until contract 2 took
them out. `test_addon_jobs.py` covers each
promise, including the worker's lane check. Run for real on a throwaway worker
and database: the worker loaded the add-on, live progress steps 1 to 5, the draft
saved, a second job stopped at step 3.

Heavy video work (lecture clips, video translation) must not run in this
worker: it shares about 4 GB with Docling. It gets its own container when built.

**Ask, Change, Create** (2026-12-29). Osas: nine tools in one list is not abstract
enough. The menu grew by a line with every tool, so it is now what a person wants to do,
and stays three long. Ask holds Chat and Find; Change holds Summarize, Tidy and Translate;
Create holds Write and Make a video. He moved Find out of a group of its own, and Summarize
from Ask to Change, because it starts from one file. A tool or page names its `group`; left
out, one that picks a document is Change and any other is Create, so older plug-ins need no
edit. Change asks for the file first and shows only the tools whose first document field
accepts that type. That is also how Translate a document and Translate a video became one
Translate: two tools on the server, with their own forms and jobs, one title, and file types
that never overlap (`test_tidy.py` holds that). Runs and History follow the title or the
whole group (`tools.alike`). The code under the tools was left as it was: merging the jobs
would have made them harder to fix and changed nothing a person sees. Driven on a throwaway
install: a video, a text file and a spreadsheet each showed the right choices, changing the
file from a video to a text kept Translate open with the other form, Tidy closed when the
file was not a spreadsheet, and a run finished.

**The Tools menu** (step 4, 2026-12-12, `api/addon/tools.py`,
`frontend/src/components/ToolsPanel.tsx`). `@addon.tool` is `@addon.job` plus a
title, a description, a form, `produces` and `devices`. The form is JSON Schema
cut down to what a form can draw (string, enum, number/integer, boolean, and an
integer with `format: "document"` and `accept`); `_check_form` refuses anything
else when the add-on loads, then `additionalProperties: false` is added and the
schema checked with jsonschema (now pinned in requirements; it had only come in
by way of another package). The list filters by the tool's `needs` and the
device header (an unknown device sees everything). Running re-checks `needs`
and device, validates with the same schema, and checks each picked document is
in the workspace and of an accepted type, before `jobs.start`. Recent runs join
agent_runs to users for who ran it. Routes under
`/api/v1/workspaces/{id}/tools`, `/tool-runs` and `/tools/{addon}/{name}/runs`.
The panel sits under Drafts in the left column, so on a phone it is in the
Knowledge tab; with no tools and no runs it renders nothing. Live progress is
the existing `addon_job` socket event, forwarded by UserContext as a window
event. Tested: `test_addon_tools.py` (visibility by role and device, every
refusal message, recent runs, routes, seven forms refused at load). Driven in
the browser on a throwaway install (own database, Redis, app, worker and Vite on
:5174): form refused when empty, a run with live progress to done, the draft
opened from the run, Drafts updated without a reload; on a phone-sized screen
the computer-only tool was hidden and a 30-second run stopped at 6 of 30 left
no draft; the menu and the tool's own title in French. Found while driving: the
document picker asked for 200 files and the files route allows 100, so the
picker was empty. The picker shows the first 100 documents of a workspace.

**Write on the tool system** (step 5 part 1, 2026-12-12, `api/builtin/write.py`).
Osas asked whether Write was "a tool too"; it was, on its own path inside the web
request (routes/drafts.py `generate_draft`): no progress, no stop, a dropped
connection lost the document. It is now the built-in tool `syntext.write`,
`listed=False` (the composer starts it, so it is not also in the Tools menu, and
its runs are filtered out of the menu's recent runs so a free install never grows
a Tools section), run as a job on the worker, written with `api.addon` only
(`test_builtin_tools.py` reads the imports). `generate_draft`, its constants and
helpers are deleted; one way to write a document. Gaps it found, now in the
toolbox for everyone: `addon.conversations.recent`; `models.ask(effort=)`;
`save_draft(request=, sources=)`; `save_draft` now checks the plan's document
limit (`assert_can_create_doc`), which Write always did and the toolbox did not;
and `save_draft` announces `draft_changed` to the workspace through
`notify_client`, because the worker holds no sockets. `api.builtin` is imported by
the app and the worker.

Checked the move did not change what the model is told by building both prompts
from the same passages (old function from git, new one): identical in English and
French, with and without a conversation, except that the old one skipped a
segment number when search returned a blank passage. Titles and headings
identical.

Found while driving it on a throwaway install with the real model: with no
answer language set, "Write the document in the language the request is written
in" sent "A one-page sterilisation checklist for new staff" to Dutch, 3 of 3, on
gpt-oss-20b (temperature low, so it repeats). The prompt was the old one word for
word, so production has the same bug. Other English requests were fine; French,
Spanish and German requests were fine. Moving the sentence next to the request
did not help. Language detection did not either: py3langid's top guess was right
for 9 of 10 short requests but with low confidence ("Write an SOP" came back as
Haitian Creole). What worked: "Write the document in the same language as the
words under WHAT TO WRITE. If those words are English, write in English." Fixed
that request 3 of 3 and kept French, Spanish, German, Chinese, Vietnamese, Dutch
and Russian requests in their own language, 2 of 2 each. The unused
`document_language_instruction` is removed; Write's sentence lives with its
prompt. Then driven in the browser: written from the composer with live steps and
a Stop button, the draft opened in English with its source; a write stopped
part-way left no draft (5 before, 5 after).

**Translate a document** (2026-12-23, `api/builtin/translate.py`). Up to 100 pages
into one of the 11 languages, as a draft with a page number over each part. It
works from the stored page text, which is already Markdown. The checking is code:
every number (with what a comma or point can mean in each language), part code and
unit must be on the translated page, no phrases may be left in the first language,
and no reply may run away. A failed part is tried once more and told what it lost;
what still fails is listed at the top of the draft.

What was measured, into French on Goodman, Carrier and Trane pages:
- The answer model is not good enough. gpt-oss-20b got 34 of 50 trade words right
  and called a check valve a butterfly valve with every number intact. gpt-oss-120b
  36, Mistral Small 3.2 41, Qwen3-Next 80B 45, Qwen3 235B 46 and 47, Qwen3.8 Flash 49.
  So `addon.models.ask(task="translation")` goes to `TRANSLATION_MODEL`. An install
  on another provider or its own models uses its chat model, and will do worse.
- gpt-oss-120b and Mistral handed back one page of table in English with every
  number right, which is why untranslated text is checked.
- Docling pads tables with hundreds of dashes; gpt-oss-20b copied them until it had
  written half a million characters. `compact` strips the padding.
- Parts of 5,000 characters timed out on tables; 2,200, twelve at once, did not.

**The translator is shared, and does pictures** (2026-12-28; Osas: "our tools from what
we are building should be reused by others"). The translating and its checks moved to
`api/addon/translation.py` (`addon.translation.Translator`, one per run: `.text()`,
`.picture()`), so a document, a picture and, next, a recording use the same words and
checks. `addon.documents.pictures` cuts a PDF's diagrams out where Docling marked them
(kept readings, so PDFs added since 2026-12-23). A draft holds pictures by name
(`api/services/draft_files.py`), on screen and in the Word and PDF copies; what a
picture says is its description, which is what search gets once the draft is approved.

`api/addon/picture_words.py` finds the words with the OCR documents are read with, takes
out only the letters, and writes the new ones on empty paper, as big as they were or down
to 62%. No image AI: it could move a wire. Rules in code, each from a real page:
- **Codes stay**: capitals alone up to four letters (HPS, RED). A first version made HPS
  into PSHP while the legend still said HPS, and RED, which is the colour of the wire, ROJO.
- **A wiring diagram keeps its picture**, with a list of its words underneath: a fifth or
  more of its labels are written up the page. On Goodman GSZC7 p108 legend rows ran
  together and moved up a line, putting names beside the wrong codes. So does any
  picture where under 80% of the labels could be done.
- A line with a code, a number or dashes before it is a row, never the rest of the line above.
- A number in a label must be read with 0.93 certainty (other words 0.8), or it stays.
- Not over photos: covering the words would show.

Measured on six pages held back while it was built (Goodman, Trane, Carrier; French and
Spanish): 391 labels done, 10 left and listed. Read back by OCR, one long note was not
recognised and 8 numbers were read differently, among them page footers nobody touched. Not
measured: whether each trade word is right; "Plug Compressor" became a hermetic compressor
in one run. Seven pictures and six pages took about 3 minutes and 2.8 GB on the dev Mac.
A stray mark can stay where a letter touched a line. Word and PowerPoint pictures are not done.

Found the same day, after release: the Chinese font has no numbers or Latin letters, so
"450" was drawn as three empty boxes. `picture_words.Letters` now writes such text with two
fonts, and a test compares every letter with what a font draws for one it lacks.
Tables inside a PDF's text were checked too: nine pages of the same manuals into French,
Spanish and German, 1,037 cells, all in their place, every number the same.

**Deliver what was asked for** (2026-12-30; `api/addon/checks.py`, `models.look`). Osas, on the first
paid film: the tool has to follow its instructions every time, not have one kind of shot repaired. So
there is one loop, `until_right`: make it, check it, make it again told what was wrong, keep the best and
say what is still wrong with it. What counts as wrong belongs to the tool. `models.look` asks a model that
sees (Llama 4 Maverick on DeepInfra, $0.0002 a look; Qwen3-VL 235B found fewer of the same faults, and not
the same ones twice; Qwen3.8 Flash takes no pictures). What was learned on 17 pictures and 16 clips with
known faults:
- Ask it to describe first and judge after, and ask again about each fault by itself.
- It cannot tell a mistake from a detail when asked to. Made to name the kind of each fault, code can throw
  out poses, camera and small details: of 13 kept pictures it flagged 3 and not 7, two of them rightly. The same sorting
  on clips let somebody who had vanished through, so clips do without it.
- Words said in a scene came back as "there is no speech bubble". Such faults are dropped in code, or the
  next picture would have writing in it.
- The next try is told what must be seen, never the mistake: name a second cake and it is drawn.
Fill in a template has its own checks from before this and was left alone.

**Fill in a template** (2026-12-30; `api/builtin/fill_template.py`, `api/services/word_template.py`,
`addon.template`). Osas asked for documents from a template. The person's own .docx comes back
filled in, not a new document that looks like it: only what goes in a blank is written, so fonts,
logo, tables and headers stay. What a blank is, is code: bracketed and braced names, lines, XXXX,
highlighted words, Word's content controls, old form fields, merge fields, tick boxes, empty cells
and rows, "Label:" with nothing after it, a heading with nothing under it; in the page, headers,
footers and text boxes. `test_word_template.py` builds each as Word writes it. A signature, and the
date beside it, is found and never filled.

- **The draft is the form.** Each blank is an entry with its source quoted under it; the ones left
  empty come first. Nothing filled is stored: Word is built from the draft's text when it is
  downloaded, so it always matches the page. Approving puts that .docx in the knowledge base. There
  is no PDF of it, because nothing here turns Word into PDF faithfully.
- **How an answer is trusted.** The quote must be in the passage, every number and every name in the
  answer must be in what was read, a choice must be on the list. Then a second question to the model asks
  only whether each quote proves its answer for this template. One more search for what failed, then
  it is left empty.
- **Measured** on five templates over real documents (service manuals, tax and safety guides, clinic
  policies; one template in French over English documents), 65 blanks with known answers, 21 of them
  not in the documents: 60 right, 4 left empty, 1 true but vague, none made up. One run each, about
  one to two minutes a template. gpt-oss-20b gave 9 wrong, among them "Customer: Goodman" and Carrier's
  ratings in a Goodman report, and could not judge its own proof; gpt-oss-120b was no better and slower.
  So it uses the model that translates (`task="facts"`).
- An example with a blank number in it ("blank": 3) made the model answer about blank 3 whichever was
  asked. The prompts now carry the real numbers, and an answer nobody checked is dropped.
- More than three searches at once and the reranker times out.
- **Not done:** footnotes, pictures to put in, .dotx files, plain-word instructions nothing marks as
  such, templates with program code. A template in the workspace is itself searched by Chat.

**Translate a video** (2026-12-28; `api/builtin/translate_video.py`). Osas: be exhaustive,
the PDF translator shipped without its pictures and tables. So the list of what a video
holds came first: what is said, who says it, music, words on screen, and what could not be
done, which the draft names. The parts are the toolbox's, for other tools too:
`addon.media` (hear, tell speakers apart, speak, look, make), `addon.subtitles`,
`Translator.spoken`. `speech/` gained `/listen` (words with times), `/speakers`, `/voices`
and `/say`. Video is read and written by `api/addon/film.py`, a process of its own, one
frame at a time, so an hour of video never sits in the worker's memory.

- **The voice is Supertonic 3**, in place of Kokoro, which Osas had picked from what was on
  the table: Kokoro has no man in French and no German, Russian, Korean, Dutch or
  Vietnamese. On the home server's processor it speaks five times faster than it is heard,
  in 0.65 GB. Whisper heard the numbers right in all ten languages, man and woman. No Chinese.
- **Who speaks is followed word by word** (CAM++ fingerprints of 1.6 s, grouped). Doing it by
  sentence merged two men in one real conversation, because a sentence can hold a change of
  speaker. On 16 made-up talks between LibriSpeech readers not used for tuning: about 1 word in 100 wrong
  and the right number of people in all 16.
- **Man or woman is the height of the voice**, cut at 170 Hz: on 980 single clips in 14
  languages 94% of women and 89% of men right. Between 150 and 190 the draft asks a person.
  Tried and dropped: a classifier on the fingerprint, worse on every language it had not
  been trained on. Quiet recordings had no pitch at all until the sound was evened out,
  which made every woman in them a man.
- **Time**: a line is translated knowing about how many letters fit, said faster (up to 1.35), then said
  in fewer words, and only then late, which is named. The first version gave a hard limit,
  and the model clipped words ("la formation sécu").
- **Words on screen** are translated once per slide and laid over it as pieces. A piece
  shows only while what it replaces is still underneath, so a hand passing over the slide
  passes over the new words.
- **Not done**: lips, singing, words that move, burned-in captions that change faster than
  twice a second. A number said as a word ("five") is not checked by code, only digits are.
  Only made-up videos have been translated so far, not a customer's.

Found on the live server the next day: into Chinese, the model sent a whole table's labels back in
English, and an unchanged label counted as settled, so nothing was translated and nothing
said so. Unchanged labels are now asked for once more, and when most of a picture still
comes back unchanged its words are named in the draft.

**Password reset links had no page** (2026-12-29, found by Osas). Both kinds of link, an
admin's and the emailed one, pointed at `/#/reset-password/<token>`, which the interface
never had: it opened the home page and the old password stayed. `frontend/src/ResetPassword.tsx`
is that page. A test now compares every link the server makes with the interface's pages.

The sign-in page has "Forgot password?" since the same day. `/auth/registration` says in
`can_email` whether the install has a mail server (`SMTP_*`); without one the page says to ask an
owner or admin, since a message that never comes is worse than none. The mail is sent after
the answer: before, only a real account's request waited for the mail server, which told a
stranger which addresses have accounts.

**Words nobody said** (2026-12-29). A lecture had a passage "You you you", first in results for
questions the recordings do not answer. Recordings are heard ten minutes at a time, and at the end of a
stretch Whisper went on past the sound: "You" at 20:05 of a stretch that ends at 20:00. `inside`
in `speech/app.py` drops what starts after the sound has ended. On that lecture it dropped those three
of 218 lines and nothing else. Whisper's own scores could not have told: its "no speech" score was 0.
Recordings read before this keep the line until they are added again.
- In the app, pages 1 to 100 of Goodman GSZC7 (93 have words) took 3 min 44 s. Every
  number was kept; three pages kept some table headings in English, and are listed.
- Final: 36 manual pages and 18 GDPR articles in 138 s for $0.07, nothing flagged.
  Closeness to the official GDPR text (chrF): French 86.0, Spanish 85.5, German 83.5.
  The model has likely seen that law, so trust the manual pages more. The
  trade-word list was written by us, not by a technician. Other languages are offered, not measured.

**Tidy a spreadsheet** (step 5 part 2, 2026-12-12, `api/builtin/tidy.py`). Open
source, in the Tools menu (desktop and tablet), built with the toolbox only.
Give it a .xlsx or .csv and a purpose in any language; it keeps the columns that
matter, optionally sorts rows into named groups, and saves "<name> tidied.xlsx"
with a Tidied sheet (Row, Check, Group, Why, kept columns; Check rows first; a
first-pass note above) and a Columns sheet (every column, kept or not, why). The
original is never changed. Osas chose open, and his own files for the measure.

Rules in code, not in the prompt (test_tidy.py): a column is dropped only when
the model says drop with a reason; no answer keeps it. Always keep beats all;
always drop beats the model. Card, IBAN and ID-like numbers (9+ digits in most
rows) are dropped unless always keep, and never reach the grouping prompts. A
row the model was unsure of, put outside the named groups, or skipped is Check.
First sheet only (a note says so when there are more); up to 5,000 rows, refused
above rather than half done; batches of 40 rows per model call.

Toolbox additions it needed: `documents.table` (the upload reader's own parsing,
now shared through `ingestion/spreadsheet.py` `_sheet_table` / `read_tables`, so a
tool sees the columns answers see) and `results.save_table` (sheets to .xlsx,
numbers kept as numbers, leading-zero codes kept as text, " (2)" added when the
name is taken).

Measured with a scorer that hides an already-categorised column and compares
(checked first on a hand-made case with a planted miss). Synthetic 120-row
expense file, 5 groups, real model, 5 runs: no needed column dropped in any run;
Check rate 0 to 3%; of rows it was sure about, 5 of about 600 wrong (99%). Card
and phone columns dropped every run. That file is easy (well-known payees), so it
proves the plumbing, not the product: the real measure is Osas's own files.

A real file, 2026-12-12: a year of card statement exported as .xls (about 160
rows, no category column). Syntext cannot read .xls (no xlrd); it was converted
to CSV outside the app for the test. What it found and what was fixed:
- Column names sat below a title, account details and a totals block; the
  reader took the first row. Fixed for tools: read_tables finds the first row
  nearly as wide as the widest near the top (`_header_index`), and Tidy notes the
  rows left out. Reading for search still takes the first row, so in answers
  every value of such a file is labelled with the title's words. Not changed
  here because it changes what answers see; it needs its own before and after.
- Amounts were text like "$16.37", which an accountant cannot add up.
  save_table now saves "$1,234.56" and "-$62.65" as numbers with a money format;
  "1.234,56", leading-zero codes and long digit runs stay text.
- Reasons came back in Spanish for an English purpose, 2 of 2: Write's language
  quirk. Same fix, English after.
Columns, 4 runs: date, description and amount kept every time; empty and
duplicate columns dropped every time; a second date and an all-zero column went
either way. Meets the bar.
Groups (7 named, 2 runs after the fix): Check rate 15% then 4% (noisy). The runs
agreed on 135 of 139 rows both were sure of. Against my own reading of the
merchants (not an accountant's): about 83% of sure rows right, under the 9 in 10
bar. Most misses were small local businesses the model did not know and guessed
from the name, marked sure; one shop alone was 16 rows. The model's "sure" is
not calibrated for businesses it does not know. Grouping does not meet its bar
yet; waiting on Osas to confirm the labels and choose.

**Tool history** (2026-12-12, `api/history.py`, `HistoryView.tsx`). Chat history
became one list for every tool: your own chats, Find searches, documents written,
summaries, tidied sheets and plug-in runs, newest first. A row opens in the tool
that made it. The list can show only the open tool. New follows the open tool
(New chat, New search, New document, New summary, or plain New).

- **Private.** Every query is bound to the caller's user id. Colleagues' runs stay
  under each tool, as before. Someone else's item answers "not found".
- **No history table.** A chat is its conversation; a run is its `agent_runs` row;
  a search is an `agent_runs` row with run_type `search`, finished from the start
  so the worker never takes it. That is why plug-ins get history for free and why
  deleting a person or workspace takes their history along.
- **A search keeps its words, not its results.** Opening it searches again, so it
  cannot show text from a document deleted or closed since. Same words again move
  it to the top instead of adding a row; 200 are kept per person and workspace.
  Searches by API keys and connected assistants are not saved.
- **Deleting a run** removes its result for the whole workspace (it is the same
  row colleagues see). Drafts and files it made stay. A run still going must be
  stopped first.
- **A removed plug-in's runs** stay listed; what they made still opens.

Two old faults went with it. New chat made an empty conversation each time, and
made it without a workspace, so a chat begun that way was missing from the list
after a reload. Now the first question makes the chat, and those older chats are
listed again (in every workspace, since nobody recorded which). And an answer
arriving for a chat that was not loaded made that chat open with the answer alone,
without its question.

Speed, on the local benchmark account with 2,373 chats in one workspace: 0.03 to
0.2 s. Driven in the browser: all five kinds opened again, a chat continued, New,
the filter and delete, on a phone, in dark mode and in Chinese.

## Measure before believing

- `api/evals/run_benchmark.py` asks real questions through the real API and
  scores the cited pages, into git-ignored `api/evals/results/`. Two sets:
  `citation_benchmark.yaml` (small-business PDFs, 27 cited + 4 refusals) and
  `hvac_benchmark.yaml` (service manuals, 20).
  A single run moves by about ±3; compare several. At 143774b (corpora
  re-ingested): HVAC 19, 18, 19 of 20; small-business 16, 13, 14 of 31.
- Multilingual answers, first run (2026-12-06, 51 questions, 16 documents,
  three passes, `multilingual_benchmark.yaml` on the dev corpus): right page
  cited 36-38 of 51 (mean 36.7), full answer 33.3. Asked in the document's
  language 27.0 of 34 right page; asked in another language 9.7 of 17, the
  weak spot. Korean 0 of 2 (one cited the Chinese Pub 17 instead of the Korean
  Pub 1). Real errors seen: Chinese standard deduction read as $17,750 for
  $15,750. The checker had been failing correct answers written the way other
  languages write numbers ("22 %", "100 000"); `normalise` now folds those, and
  re-scoring the 12-06 gate runs changed one verdict (HVAC Q10 "4 350 CFM",
  correct) and nothing else.
- Searching in each document's language (2026-12-08, `language_note` in
  `api/agents/tools.py`): the agents are told each document's detected
  language, search in it as well as the question's, and prefer a document in
  the question's language when it answers. Three passes each, same day, right
  page: asked in another language 8.3 -> 11.7 of 17, same language 27.3 ->
  26.0 of 34, all 35.7 -> 37.7 of 51, full answers 32.0 -> 36.7; SMB 13.0 ->
  14.7, HVAC 15.0 -> 16.0. Without the preference, IRS Pub 1 asked in Spanish,
  Chinese and Korean was cited from another language's copy 3 of 3 times.
  Still lost: Korean Pub 1 (cites Pub 17), French GST threshold (p13).
  Measured on a second API and worker against a copy of the dev database, so
  the benchmark containers kept running.
- Published scores: the home page shows these numbers (`frontend/src/publishedScores.ts`),
  weak spots included, beside the models they were measured with (Osas, 2026-12-30).
  `api/evals/publish_scores.py` writes the answer scores to
  `frontend/src/publishedScores.json`: right page cited, as the mean of the last five
  gate runs, because one pass moves by about 3 and the newest alone would publish luck,
  and of the newest three-pass multilingual run. The public test, templates and
  translation were measured by hand and are typed into `publishedScores.ts`, each from
  its entry in this file. Run the script after `release_gate.py record`, and change
  README.md's table and the models listed there and on the home page with it.
- `api/evals/retrieval_check.py`: cited page in a search's top 5, no model
  (HVAC 19/20, SMB 20/27 when written; on the dev corpus as of 2026-12-02 HVAC
  is 17/20, missing 13, 14 and 16: GSZC7 p7, whose diagram words Docling drops
  as a picture, see "Extraction on the same GPU"); it can still move by 1.
- `api/evals/search_parity.py`: the full ranked list for 153 searches (51
  benchmark questions in three scopes), recorded once with saved embeddings and
  compared chunk by chunk. Use it to prove a change alters nothing, and to
  measure a second engine against Postgres.
- Locally: cache off (on, 20 of 60 answers were replays), `--token-command`,
  `caffeinate -i -s` (sleep froze Colima). `api/scripts/reingest.py` re-reads
  a local file; production is not re-processed (Osas 10-15).
- `api/evals/verifier_check.py` before trusting a verifier change or model swap.
- A failing check may be the check: twice a "regression" was a recreated container.

**Step 8: an add-on's own pages, inside the app** (2026-12-13). `addon.page`
(`api/addon/pages.py`) lists a page beside the tools. The app shows it in a frame
whose address carries the workspace and the language; `theme.js` makes it light or
dark. `/addon.js` (`frontend/public/addon.js`) is the browser helper: run, watch
and stop a tool, list documents, search, call the add-on's own addresses. Contract
1 still, because nothing was taken away.

- **Framing.** Every address answers `X-Frame-Options: DENY`, as before, except a
  declared page's exact file, which answers `SAMEORIGIN`. A test holds it to that.
- **Not a sandbox.** The page runs on Syntext's address as the signed-in person.
  Giving the frame a `sandbox` attribute would look like protection and be none,
  since a page on the same address can remove it.
- **The helper asks for progress** (every 0.5 to 3 seconds) instead of using the
  socket, so it also works when a page is opened at its own address.
- **Considered from an outside review and not done:** renaming tools to actions
  (people see "Tools", and one function already serves the form, a page and a
  script), and forms from Pydantic classes (until someone asks).
- **Checked** in a throwaway install with the starter: run, progress, stop,
  refusals in plain words, theme change while open, French, phone width. A search
  from the helper answered, but with no AI model there, so its results were not
  judged.

**Step 9: one kind of tool** (2026-12-14). `quick=True` (a tool that answered inside
the request, no job) shipped on 2026-12-13 and was taken out the next day, with
`addon.job` (a job declared apart from a tool). Osas: "a tool runs, you can't know if
it's quick or not". It had been built on the guess that a job is too slow for a
lookup, which nobody had timed. The same lookup, 15 times each, in a throwaway
install:

| | Median |
| --- | --- |
| Quick tool | 21 ms |
| The add-on's own address | 18 ms |
| Ordinary tool | 102 ms |
| Ordinary tool through `/addon.js` | 579 ms, because it first looked after 500 ms |

So the fix was the helper, which now first looks after 100 ms. Search-as-you-type
uses the add-on's own address, as before. `addon.job` was the same thing as a tool
with `listed=False`, and nothing used it. Both were in contract 1 for days and no
known add-on used either, so the number stays 1.

Left as it is: add-on tools run one at a time (`ADDON_CONCURRENCY`), so one behind a
12-second run took 11 seconds. Raising it needs a memory measurement, because they
share the worker with document reading.

**Contract 2: smaller, then frozen** (2026-12-17). Asked "can our plug-in design
and documentation be simpler?", and an outside review agreed on what to cut. Each
part was taken out only if no known add-on (the starter, the built-in tools,
syntextai.com's supporters add-on) used it:

- **Permissions are words:** `needs="read"`, `"upload"`, `"delete"`, `"edit"`
  (`addon.context.need`). The constants `addon.READ` and friends still work inside
  Syntext but are no longer exported.
- **Document events** (`on_document_ready`, `on_document_deleted`) are gone, with
  the worker and delete-route calls. Nothing used them, and each was a second way
  to start work beside a tool.
- **Add-on tables** (`addon.database`) are gone. Settings cover what add-ons
  store today; tables come back when one needs them, with migrations thought
  through.
- **`router(public=True)`** is gone. It opened every route on the router to
  anyone. A public address should be one route, named and reviewed, not a flag.
- **Kept:** settings, pages, `HOME_ASSETS` (the supporters add-on's homepage
  section), and the internal job engine, which every tool runs on. There is still
  no public "job" to declare; a tool is the one thing.

`CONTRACT = 2`, and `CONTRACT_VERSIONS = (1, 2)`, because the supporters add-on is
labelled 1 and loads unchanged (checked against the changed code). Agreed with
the review: add-on features are frozen after this. Contract 2 stays small,
documented and tested.

The developer guide was rewritten at the same time, English only, in five parts:
getting started, tools, pages, the toolbox, testing and sharing. It now says what
a run does when it starts, reports progress, is stopped, fails, or meets a
restarted worker. It went from 613 lines to 373.

**The guide's opening, shorter** (2026-12-13). One block to copy, with nothing to
edit: the starter keeps its own name until it works. Renaming comes after. The
table of words is gone; a tool and a page are explained where they are used.
Followed for real with the self-host compose file: copy, restart, run, rename.
That found a trap: on Linux, Docker creates `addons` as root when it is missing, so
the first copy was refused. The guide now says what to run. The download could
create the folder itself before starting Syntext; not done.

**Gate run 2026-12-25** (a8fec7c, the release that brings Windows and Linux without
Docker, on Python 3.12): HVAC cited 17 of 20, right 16; small business cited 17 of 27,
right 17 of 31; retrieval unchanged, 20 of 20 and 21 of 27. Pillow 13.0.0 has an open
advisory with no fixed version (GHSA-rr9w-vmjp-9cg9, ImageMath division). Syntext never
calls ImageMath, so it does not apply; take the fix when there is one.

**Gate run 2026-12-24** (1755049, translation and saved readings, no change to search
or answering): HVAC cited 16 of 20, right 15; small business cited 16 of 27, right 16
of 31; retrieval 20 of 20 and 21 of 27. Two of the small business misses (3 and 12)
were refusals, "I couldn't find enough evidence", with the right page found: the
coordinator passed on one passage from it and the writer said no. The saved gate runs
since 2026-12-10 hold 23 such refusals in 611 answers to questions the documents
cover, so it is old. Not fixed. Look at the writer refusing on a single passage.

**Gate run 2026-12-23** (6920467, no change to search or answering): HVAC cited 16
of 20, right 15; small business cited 18 of 27, right 18 of 31; retrieval 20 of 20
and 21 of 27. Small business was 21 and 20 on 12-20 with the same retrieval, so
three questions is what one pass moves by on its own. DeepInfra answered 429 about
19 times during this run.

### Search against a public benchmark

2026-12-14. Our own sets are small and we wrote them, so search was measured on
ViDoRe V3 (arXiv 2601.08620): 1,908 questions in six languages over 1,110 pages of
European reports, right pages marked by people. `api/evals/vidore.py` runs it on
what the product does: PDFs uploaded through the app, questions through
`retrieve()`.

| HR set | NDCG@10 | right page in first 5 | in first 10 |
|---|---|---|---|
| search as it was | 33.0 | 60.2 | 72.5 |
| meaning alone | 41.1 | | |
| meaning plus word share | 43.8 | 73.8 | 81.9 |
| and the reranker, as shipped | 53.5 | 83.9 | 88.8 |

From the paper, on the same questions but with the benchmark's own page text:
BM25 12.8, Qwen3-Embedding-0.6B 37.7, Qwen3-Embedding-8B 47.6, Jina v4 52.8, and
66.5 for Jina v4 with the zerank-2 reranker. Best page-picture model 62.3.

What was wrong. Search merged two ranked lists, and the word list was as loud as
the meaning list even when the only shared words were common ones. Now a passage's
score is its closeness plus 0.3 times the share of the question's telling words it
has, each word weighed by how rare it is in the documents searched. Anything from
0.2 to 0.6 scores the same.

Found on the way:

- A small workspace on a large install got nothing back from search by meaning. The
  vector index picks the nearest passages of the whole install and then drops the
  ones outside the workspace: 60 passages beside 72,000 returned zero. Up to 10,000
  passages in scope are now compared exactly; above that the index keeps looking.
- Japanese was split like Chinese, in pairs, and hiragana endings match everything.
  Now kanji runs in threes without hiragana. MIRACL, 150 questions by native
  speakers, answer in the first ten by words alone: 20 to 99. Chinese stays in
  pairs (59; threes 51).
- Korean and Thai keep Postgres's own words. Splitting lost in Korean (67 as is,
  pairs 51, threes 65). Thai in fives gave 89 but no better order (NDCG 32.1 to
  32.8), a larger index and 480 ms a search against 1 ms.
- Page pictures: Nemotron 3.5 Embed 1B on page images scored 41.5 alone and lifted
  the old search from 33.0 to 46.6. With a reranker in place it added little (46.8
  to 48.9 on the old search). Not built.
  Tried again 2026-12-17 on top of search as shipped (53.7, right page in first 5
  83.9). Each page embedded three ways (picture; picture with "passage:"; page
  text with picture), blended by rank at weights 0.3 to 1, or only reordering
  what search found. Best: text with picture, reorder only, 54.2 and 83.5. Charts
  46.8 to 49.5, infographics 49.7 to 51.6, tables level, first-5 slightly down.
  Half a point is noise, and the cost is real: a vision embedding of every page
  at upload, a second index, and page pictures the privacy filter cannot mask.
  Dropped. Charts are better served by reading them: table squashing and "see
  Table 3" references cost more pages than pictures would win.
- Better search alone did not move our own answer scores beyond noise. Reading the
  failures showed why: "what accounting method should I use" was refused with the
  right page in hand, in seven of nine passes. The writer was told to decline
  unless "the specific answer" was there, and a question of choice has none. Its
  example of something to decline was registering a trademark, which those
  documents cover. Reworded, the refusals that should happen held 20 of 20.
- A provider that hangs is not a provider that refuses. One planner call could wait
  60 seconds inside a 30 second search, so the fallback model never ran: 15 of 93
  questions were told "I couldn't search your documents just now". The first call
  now gets 8 seconds, and if no model can plan, the question itself is searched
  (`coordinator._plain_search`). None in the 306 of our own questions asked after that.

Answers after all of it, three passes each, right page cited: HVAC 16.7 of 20 (16.0
on 12-12, within noise), small business 17.0 of 27 (15.7, at the edge of noise),
multilingual 42.7 of 51 (37.7 before, beyond the 3 it moves on its own). Refusals 12
of 12. ViDoRe English, 100 questions, one pass, judged by DeepSeek-V3.2: 57 right,
63 cite a right page, tables 17 of 37 (46%), charts 16 of 31 (52%). The paper's 55.7 to 66.0 uses another
judge and all languages, so it is a neighbourhood, not a comparison.

Where the misses are: of 43 wrong or declined, 34 had the right page in the first
five of a search with the question. So the next work is reading, not finding:

- Tables squashed into one cell. Docling returned Romania's statistics page as a
  single cell; cut into passages, the pieces lose "Romania 2019 2020 2021", and the
  writer declines a row of bare numbers with the right page in hand. On 76 of the
  644 pages with a table across our five test workspaces. Fixed 2026-12-17, below.

**Squashed tables, rebuilt from word positions** (2026-12-17,
`_rebuild_discarded_tables` in `api/ingestion/docling_processor.py`). TableFormer
writes a table one step at a time and stops at 1,024 steps, a limit set by the
size of its position table, so a 70-row annex has no structure and Docling keeps
it as one cell. In the 14 ViDoRe HR reports 25 tables were dropped this way: 16
statistical annexes (79x7, the limit) and 9 "no row break" pages. The fix reads
the words and their boxes from the PDF (pypdfium2), groups them into rows and
columns, and replaces the one cell with a real table. The chunker then repeats
its header row in every passage, so "Croatia | 2019 | 2020" travels with the
numbers.

- **Guards, from the pages that went wrong:** a gap counts as a word break at
  0.6 of the table's median letter height (the digit "1" is narrow, so "1 768"
  and "Populatio n" came apart below that); a grid where numbers land on numbers
  in more than 2% of cells is refused (posting_of_workers p39); a grid where
  fewer than half the rows hold two numbers is refused (a grid of coloured
  squares, labour market p76). A refused table stays one cell, as before.
- **Measured** on the 48 HR questions (8 English, 6 languages) whose answer is on
  an annex page, re-reading only that report: search NDCG 56.3 to 64.0, right page
  in the first 10 from 83.3% to 95.8%, in the first 5 flat at 77.1%; 18 questions
  better, 1 worse. Answers to the 8 English ones, one pass, judged by
  DeepSeek-V3.2: 3 right to 6, cited right 3 to 4, none worse. Small sets, but
  both point the same way.
- **Existing documents keep their one cell** until they are read again.
- "Table 3 lists the periods" is chosen without Table 3 on the page before. The
  instructions ask for it twice and it is still left out, so code has to follow it.
  Tried 2026-12-17 and dropped: after choosing passages, look for each "Table N",
  "Figure N", "Annex N" they mention (in 22 words across the languages), in the
  same document, and add the passage whose title line carries it (at most 3,
  5 seconds). It fired 36 times on 100 English ViDoRe HR questions and added the
  table each time, but answers did not improve: right 58 to 56, cited right 61 to
  63, with 12 questions flipping each way, which is the size of run-to-run noise.
  Having the table is not the problem; reading it is.

## Ship

`develop` for all work; a `master` push deploys. The home server picks it up
within 5 minutes (`backups/update.log` on the server says what happened).
Confirm the live bundle changed.

**Release gate** (`api/evals/release_gate.py`, `.githooks/pre-push`; per clone
`git config core.hooksPath .githooks`): a `master` push changing the answer path
needs both sets run once and both retrieval checks, then `record`. One pass
since 2026-12-16 (was three), to spend fewer tokens per release: the floors
sit about 3 below the mean, the swing of one pass, so they still catch a
real drop. One pass cannot show a one-question change; for a deliberate
before-and-after, run `--repeat 3` by hand.

**Tokens spent on testing** (2026-12-16, after a DeepInfra balance ran out
mid-run). Answers are cheap: about $0.0003 each, so a gate run is cents. The
cost is search over ViDoRe: the reranker reads ~13,000 tokens a question, 25M a
full 1,908-question run. Use `vidore.py retrieval --quick` (400 fixed
questions, reranker off) to compare; the full run only for a published number.
A throwaway install for a gate or benchmark run keeps its database and data
volumes between runs: reading the documents again costs another pass of
embeddings and page reads for nothing.
Agentic retrieval shipped unmeasured (10/20 HVAC). Prod env settings are unseen.
Paused 2026-12-09 for the module rebuild, back on 2026-12-12 with both sets
above their floors. It now watches the module folders too.

**Questions that ask two things** (2026-12-19, `_search_parts` in
`api/agents/coordinator.py`). Of the citation set, over three runs, questions with
one source cited it 100 times of 119 and questions with several cited all of them 17
of 70. The run records showed why: told to search for each part, the model put both
in one query ("workers comp insurance need deduct"), read one passage and decided,
and nothing noticed the missing half. If one half was not in the documents it turned
the whole question away. Now its decision lists each part with that part's passages,
each part is also searched on its own, and the writer is given the list of parts.

- **Measured**, three passes before and after (97 of 102 answers after; stopped
  early): everything right 49 of 102 to 57 of 97. On 22 fresh questions made by
  joining ones that pass alone (`two_part_benchmark.yaml`, five languages) 41 of 66
  to 47 of 61. Pages cited moved less, 64 of 102 to 67 of 97. "Canadian GST rate and
  how long do I keep injury records" went from refused 3 of 3 to the half it has,
  3 of 3.
- **Cost:** median 11.9 s to 17.1 s, and $0.0009 to $0.0015 a question.
- **Release check** (one pass): HVAC 16 of 20 cited, small business 21 of 27. The
  saved 18 December answers, scored with today's corrected expectations, also give
  16 and 21, so the published rise from 18 to 21 is the corrections, not this
  change. Fully right was 15 and 22 then, 15 and 20 now, inside the noise of one
  run. Median time 10.7 s to 9.4 s on HVAC, 11.3 s to 13.0 s on small business.
- **Not fixed:** vague halves. "How much cash before I have to report it" still
  finds the $600 fish rule, not Form 8300, and "what if someone is hurt on site"
  never finds the 8-hour rule. And a right answer whose marker comes once, after a
  list, is still marked "could not confirm".
- Three expectations in the citation set were corrected against the PDFs: 5, 19, 28.

## Decisions not to relearn

- **Typst, not PyMuPDF, makes the PDFs** (2026-12-23). PyMuPDF is AGPL, stricter
  than our Apache licence and a problem for closed add-ons and a desktop build.
  Typst is Apache, one wheel for Windows, Mac and Linux. fpdf2 (LGPL), ReportLab
  (no script shaping by default) and WeasyPrint (needs Pango installed) lost on
  that. Fonts matter: Debian's Droid Sans Fallback has no Korean and printed empty
  boxes that still copied as the right text, so the test asks which font drew each
  script. Nothing may bring PyMuPDF back, tests included.

- Search adds two scores, meaning and the share of the question's telling words,
  both 0 to 1 (2026-12-14). It merged ranked lists until then, because a cosine and
  `ts_rank_cd` share no scale. True, and the answer was a better word score, not
  throwing the scores away: see "Search against a public benchmark".
- More passages from the same search makes answers worse (top_k 40 scored below
  25). A search aimed at a different need helps. That is why workers exist.
- Retrieval is the model's (2026-09-28), though a model-chosen search once lost
  to the fixed pipeline (16.2 vs 17.0). gpt-oss-20b never decided; Qwen3-235B
  took 10s a turn; gpt-oss-120b low takes 1-2s. Seen passages return as ids,
  identical searches are not rerun, the last model call is kept for deciding.
- The verifier runs at low effort in batches: same accuracy as medium, 37s to 8s.
- Rejected after measuring: contextual retrieval, a per-document cap on search
  results.
- Reranking was measured as noise twice (last 2026-12-09) and is on since
  2026-12-14. What changed: better candidates from search, its score added to
  search's instead of replacing it, the file name in front of each passage, and
  1,908 questions to measure on instead of 98.
- Ingestion is Docling's, not ours (Osas, 2026-11-23). TableFormer ACCURATE
  (2.7GB peak, 4GB worker) scores HVAC 14-15 of 20, up from FAST's 12; FAST
  scrambled the Trane and Carrier tables (Q5-8). SMB 13-14 of 27, unchanged (no
  tables). The old reader's 19 used hosted vision; the ~4 gap is vector diagrams
  Docling cannot read (Q2 p96, Q13/14/16 p7), only via picture description.
  (2026-12-05: p7's words are printed, inside a region Docling calls a
  picture; page OCR recovers them, local picture description got them wrong.)
- Rejected 10-16: abbreviations in keyword queries (lost on both sets), and
  writing from whole pages (HVAC 18.3 to 15.7, 1.55x the cost and time).
- No "which manual do you mean?" step (2026-10-15): untuned, it asked on 3 of 6
  real conflicts and wrongly on 5 of 18 plain ones. Q11/Q18 accept either brand.
- No GraphRAG for now (Osas, 2026-12-17). Search with meaning, words and the
  reranker stays the foundation. A graph is worth building only as an optional
  way to find evidence for questions that need links across documents ("which
  projects had the same supplier, and what went wrong?") or a view of the whole
  collection ("recurring risks"). It must never be a source of truth: every
  answer still cites original passages and pages. It is not a route to
  multilingual answers; multilingual embeddings already do that. Before any
  graph code: 100 to 200 questions on realistic company documents, labelled
  single-document, cross-document, multi-hop, whole-collection, cross-language
  and not-in-the-documents, measured for correct answers, evidence found,
  citations, correct refusals, indexing cost and wait. Build it only if
  graph-assisted search wins there. Order of work: multilingual search,
  citations, reading tables and spreadsheets, cross-document search, then a
  graph if it earns it.

## Known risks

- Small business is back at its 08-14 baseline (17.0, floor 14) on `develop`. Open: prose read as tables, breadcrumb written twice.
- No database-level row security; every route must scope by workspace.
  `test_every_route_is_scoped.py` guards it.
- Rate limits (30 questions, 10 uploads per minute per IP) are a first guess.
- Agentic answers take 10-40s (fixed pipeline: about 10s).
- gpt-oss-120b refuses calls under load (54 of 173 on 10-15); searching falls
  back to -Turbo (`AGENT_FALLBACK_MODEL`, ~4x); both failing says "try again".
- A paused worker (machine asleep, VM suspended) loses its job leases: wall
  time runs on, and on wake the sweeper fires before the renewals. Seen
  2026-12-05 when the dev Mac slept mid-ingest (pmset wake times matched the
  reclaims to the second) and three running ingests were requeued under the
  worker still executing them. Fixed: the sweeper renews and skips this
  process's own runs (`executing_runs`, `test_lease_sweeper.py`), and the loop
  logs "Worker loop stalled". A second worker would still reclaim a paused
  one's runs; there is one worker today.
- One document is read at a time per worker, so a long one (a 300-page tax
  publication with dozens of big tables) holds everyone else's uploads behind
  it, though never their questions. People with documents waiting take turns.
  Table decoding is now faster (above); there is no per-document time limit, so
  a file that hangs the reader still stops all reading.

**Step 6: behaviour is a setting, not code** (2026-12-12). Tools declare
`settings=` (per workspace) and people save filled-in forms as recipes (no
documents). New list field kind. Privacy filter (`api/privacy.py`) hides card,
bank, ID numbers, emails, phones and admin words before text leaves the install,
and puts them back in answers (the agents' own model calls too, since
2026-12-14; before that their questions and passages went out unfiltered); admins tune and test it in Settings > Privacy.
Measured: all 21 known details caught, none of 21 lookalikes; on 8,888 real
passages it hid something in 2.1% (0.061% of characters, mostly public
helplines); a live model restored 3 of 3 once unmask accepted placeholders
without brackets. Answer benchmarks were not rerun with it on.
Tidy now runs exact rules ("Amount below 0 means remove"), a Removed sheet, and
always-drop columns from settings. AI sorting by business was built and
measured on a real 164-row card statement: 83% and 79% of sure rows right, under
the 9-in-10 bar, so it is off (TIDY_AI_SORTING=1 to measure). The model files
local businesses it does not know, sure, every run. "medium" effort was worse:
whole batches came back empty.

**Step 7: every ability is a tool, and the homepage shows our reading**
(2026-12-12). The input area only adds files and links. Chat, Find, Write,
Summarize, Tidy and add-on tools are listed in the Knowledge Base column and
open in the main area. Chat is also the tool `syntext.chat` (`addon.answers`,
same pipeline), but in the app it keeps its own box and its streaming lane; the
tool is for recipes and other callers, so it is not listed twice.

*Summarize* (`api/builtin/summarize.py`) picks whole sentences by TF-IDF and
keeps their page. No AI model, so it cannot invent anything. Read by eye on 26
real documents in 11 languages: on topic, right page. Weaker on equipment
service manuals, where it picks narrow sentences. Tried and removed: keywords
(form labels and part numbers won every time).

*The homepage demo* (`api/demo.py`, Settings > Homepage demo, OFF by default).
A visitor adds one file or link and sees the same key sentences, and since
2026-12-18 a short summary above them written by the install's chat model (Osas:
picked sentences alone were not a good summary). The reader hands the text it read
to the worker, which asks the model, so the reader still holds no keys. The model is
told the language by name: told "the text's language", it summed up an English page
in German. For recordings and videos it is told never to name a person, because
speech recognition guesses spellings (our first listed video got its speaker's name
wrong). No summary from the model, and the key sentences show alone. Limits are per five
minutes across everyone (3 documents, 5 pages, 1 spreadsheet, 1 recording, 1
video) and 3 per visitor. Files are deleted once read; only public links are
listed, the last 10, and an admin can remove one. The reader is a separate
process with no keys and no database password, stopped the moment a customer
uploads. Measured: the visitor's file went back in line within 6 s, both
customer files finished, then the visitor's finished. It costs about 1.5 GB
while warm and 50 s to start, so it stays up for 10 idle minutes.

What driving it found: an 18 MB service manual took over 7 minutes for 20 pages
and failed on the time limit, so a PDF is now read 3 pages at a time for about a
minute and the page says how far it got. Wikipedia's footnote marks reached
customers' added pages as `<sup>` text; the link reader now drops them.
No bot check: the limits cap the cost whoever is asking.

The link reader now connects to the exact address it checked, which closes the
DNS rebinding gap (a name that answers with a public address, then a private
one). It ignores proxy environment variables as a result.

**Developer guide around tools, pages and plug-ins** (2026-12-12). People read
"plug-in"; the code, folder and logs keep `addon`, because renaming them would
break the contract for nothing. `api/examples/starter` is the plug-in to copy
(one tool, one page, no AI model). It ships in the image so anyone can copy it
out, and `test_starter_plugin.py` runs its own tests.

Following the guide on a fresh install found what reading it did not: the
self-host compose file gave `./addons` to the app but not to the worker, so a
plug-in's tool was listed and never ran. The worker now has the folder too. The
dev server also passes `/addons` through, or a plug-in's page never opens there.
