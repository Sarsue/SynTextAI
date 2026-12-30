# Syntext

Chat with your company's documents. Create new ones. Change the ones you have. All
on your own server.

- **Chat.** Ask a question and get an answer with the page it came from.
- **Create.** Write a new document from the ones you have, or fill in your own Word
  template.
- **Change.** Translate a document or a video, summarize a long file, tidy a
  spreadsheet.

Syntext is free, open source software (Apache-2.0) that a company runs on its own
infrastructure with the AI models it chooses.
[How well it does each one, and the models it uses](#how-well-it-answers).

The application, accounts, document database, uploaded files and chat history run
on your infrastructure. If you use an outside AI provider, the text of each
document is sent to it once to be indexed, and each question with the passages
that answer it; run the models yourself and nothing leaves. There is no sign-up with us, no per-seat price, and nothing is
sent to us.

## Get started

Install it on one Linux server. Use it on every device.

1. **Get a Linux server.** Rent one from a cloud provider, or use your own. It
   needs Ubuntu 22.04 or later, an Intel or AMD processor, 8 GB of memory and
   30 GB of disk space, and nothing else running on it. If your provider has a
   firewall, allow incoming traffic on ports 80 and 443.
2. **Paste one line** into the server's terminal. Most providers have a Console
   button that opens it in your browser.

   ```bash
   curl -fsSL https://syntextai.com/install.sh | sudo bash
   ```

   It installs Syntext, gives it a secure web address, and shows you a private
   link.
3. **Finish in your browser.** Open that link. Name your company, create your
   account, and paste a key from your AI provider, by default
   [DeepInfra](https://deepinfra.com). Then invite your team.
4. **Use it anywhere.** Everyone opens the address in a browser on Mac, Windows,
   Linux, iPhone or Android, and can [pin it](#pinning-it) like an app.

Your server keeps the documents, but the AI does not have to run there. With an
outside AI provider, your documents' text and your questions go to that
provider. With your own models, nothing leaves. See
[Two ways to run it](#two-ways-to-run-it).

After that the server looks after itself: Syntext starts with it, installs each new
release, and backs up every day, keeping the last 7. Copy those backups to another
computer too.

### Use your own domain

Syntext first opens at your server's number, such as `https://203.0.113.5`. To use
a name instead, add an A record for it that points to your server, then paste the
line again with the name at the end:

```bash
curl -fsSL https://syntextai.com/install.sh | sudo bash -s -- syntext.yourcompany.com
```

### On the server

| Command | What it does |
| --- | --- |
| `sudo syntext link` | Shows the address, or the private setup link until setup is done |
| `sudo syntext restart` | Restarts Syntext, for example after changing its settings |
| `sudo syntext backup` | Makes a backup now |
| `sudo syntext update` | Installs a new release now, if there is one |

Settings are in `/home/syntext/.syntext/.env`, and backups in
`/home/syntext/.syntext/backups`.

### Try it on your own computer

To look around before renting a server, run Syntext on a Mac or a Windows PC. For
a team, use a Linux server: it stays on, and it is the one we support.

Install [Docker Desktop](https://docs.docker.com/get-started/get-docker/) first. It
is free for personal use and for companies with fewer than 250 people and under
US$10 million a year in revenue. Then download Syntext and double-click it:
[Mac](https://github.com/Sarsue/SynTextAI/releases/latest/download/Syntext-mac.zip) ·
[Windows](https://github.com/Sarsue/SynTextAI/releases/latest/download/Syntext.exe).
It opens in your browser. Run the download again any time to update.

### If your computer warns you

Mac and Windows warn you the first time you open the download, because it is not
signed yet. To open it:

- **Mac:** System Settings, Privacy & Security, Open Anyway.
- **Windows:** More info, then Run anyway.

### Pinning it

- **iPhone and iPad (Safari):** Share, then Add to Home Screen.
- **Android (Chrome):** the ⋮ menu, then Install app.
- **Windows, Mac and Linux (Chrome or Edge):** the install icon in the address
  bar. **Safari on Mac:** File, then Add to Dock.

Want to read or change the code? See
[For developers: run from source](#for-developers-run-from-source). To extend
Syntext for your own work, with your own tools and pages, see
[Building on Syntext](docs/DEVELOPERS.md). It starts with a plug-in you can copy.
Your own install shows these instructions and that guide at `/docs`, in 11
languages.

## What it does

- **Chat, create, change.** Chat with your documents or find a passage. Create a
  document from the ones you have. Change a file: pick it, and see what works on
  that type. Every tool, yours included, is under one of the three.
- **Cited answers.** Ask across all your documents; every answer links to the
  page it quotes. If the documents do not cover the question, it says so instead
  of guessing.
- **Reads real documents.** PDF, Word (DOCX), PowerPoint (PPTX), saved web pages,
  emails (EML), Markdown and text files, including scanned pages (OCR) and the
  tables inside them, using
  [Docling](https://github.com/docling-project/docling). A slide keeps its
  number, its charts' figures and its speaker notes.
- **Photos, screenshots and scans.** PNG, JPEG, WebP and TIFF pictures of text are
  read like a scanned page. Latin, Cyrillic, Greek, Arabic, Persian, Urdu, Hindi,
  Thai, Chinese, Japanese and Korean writing, with the reader picked for you.
- **Spreadsheets.** Excel (.xlsx) and CSV, row by row with their headers; a
  citation names the sheet.
- **Audio and video.** MP3, M4A, WAV, MP4, MOV and WebM, transcribed by
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper) on your own
  machine. A citation says the time, "at 12:04", and plays from there. Optional:
  see [Audio and video](#audio-and-video).
- **Links.** Paste a YouTube video or a web page. A video is transcribed like a
  recording; a page is kept as text with its source.
- **Hybrid search.** Finds passages by meaning and by exact words, including
  identifiers such as error codes, part numbers and figures. A reranking model
  then reads the best 40 against the question and puts the answer first.
- **Tools.** Write turns your documents into a new one, such as an SOP, as a
  draft to check. Tidy a spreadsheet keeps the columns that matter for what you
  need and applies your own rules, such as "Amount below 0 means remove".
  Translate a document turns up to 100 pages into any of the 11 languages, as a
  draft to check, and says which pages lost a number. It keeps headings, lists
  and tables, and a PDF's diagrams with their words translated, not the page's
  design. Save a filled-in tool as a recipe and run it
  again next month. Plug-ins add their own tools to the same list.
- **Fill in a template.** Give it your own Word template and say what it is for.
  It finds the blanks, fills them from your documents, and shows the words each
  answer came from. What your documents do not say stays empty and highlighted,
  and nobody's signature is filled in. You correct it on the page, then download
  your own template, with its layout kept.
- **Translate a video.** Subtitles, a man's or a woman's voice for each speaker,
  and the words on slides and tables, in any of the 11 languages (Chinese has no
  voice yet, so it gets subtitles). You correct a line in the draft and make the
  video again. It runs on your own machine except the translating.
- **Privacy filter.** Before text goes to an AI service outside your install,
  card, bank and ID numbers, emails, phone numbers and your own words are
  hidden, then put back in the answer. Admins tune it in Settings > Privacy,
  with a box to test it.
- **Answers across documents.** A coordinator plans the search, a worker reads
  each relevant document, a writer composes the answer, and a verifier checks
  that each cited page says what the answer claims.
- **Write.** Drafts a checklist, procedure or summary from your own documents.
  Anything the documents do not support is marked `TO BE COMPLETED` rather than
  invented. Download as Word or PDF.
- **Replaced documents.** Mark an old policy as replaced by a new one and it stops
  answering questions.
- **Your team, by invitation.** One company per install. The owner invites people
  from Settings and chooses each person's role and which workspaces they see.
- **Your language.** Each person chooses the language answers come back in, or
  leaves it to match the language of the question. The menus come in English,
  Chinese, Spanish, French, Portuguese, German, Italian, Dutch, Korean,
  Vietnamese and Russian.
- **Works with your AI assistant.** An MCP connector lets Claude and other
  assistants search your documents, never with more access than the person who
  connected them.

## How it works

### The pieces

`docker compose` runs five containers. `app`, `worker` and `migrate` share one
image built from this repository; `postgres` and `redis` use their official
images:

| Container | What it does |
| --- | --- |
| `postgres` | PostgreSQL 16 with pgvector. Stores accounts, workspaces, document text, the search index and chat history. |
| `redis` | Carries notifications between the worker and the app: document status and answer progress. |
| `migrate` | Runs once on start: brings the database schema up to date, then exits. The app waits for it. |
| `app` | The API (FastAPI) and the web interface (React, built into the image), on port 3000. |
| `worker` | Reads uploaded documents and runs answers in the background. Given 4 GB of memory, because reading a large PDF peaks near 3 GB. |

Uploaded files are stored on local disk in a Docker volume, or in any
S3-compatible store. The only outside service is the language model you point it
at, which can be one you run yourself.

### Reading a document

1. A file is uploaded to a workspace and queued as a job.
2. The worker reads it with Docling: text, headings, tables and OCR for scanned
   pages, page by page.
3. The text is split into passages, each embedded (turned into a vector of
   numbers that captures its meaning) by your embedding model.
4. Passages, vectors and a full-text index are stored in Postgres. The document
   shows as Ready.

### Answering a question

1. The question goes to the worker as a job.
2. A coordinator model decides which documents to search and what to look for.
3. Search runs in Postgres, scoped to the workspaces the person may see. It takes
   the passages closest to the question in meaning (pgvector) and the ones that
   share its words (full-text search, with each document's own language rules).
4. Each passage is scored by closeness in meaning, plus how many of the question's
   telling words it has. A word counts for more the rarer it is in your documents,
   and a rare code such as `E4` or `251` counts most. A reranking model reads the
   best 40 against the question, and its score is added.
5. A worker per document reads the best passages; a writer composes the answer
   with citations; a verifier checks each cited page.
6. The answer streams to the browser with links to the pages it cites.

### The code

| Path | What lives there |
| --- | --- |
| `api/search/` | Search, behind the `SearchIndex` interface. `base.py` is the contract every engine keeps; `postgres.py` is the engine. |
| `api/agents/` | The answer graph: coordinator, document workers, writer, verifier. |
| `api/ingestion/` | Document reading (`docling_processor.py`). |
| `api/workers/worker.py` | The background job worker for reading documents and answering. |
| `api/routes/` | The HTTP API, including `mcp.py` and `oauth.py` for the assistant connector. |
| `api/services/llm_service.py` | Every model call. |
| `api/evals/` | Measurement: answer benchmarks, retrieval checks, search parity. |
| `frontend/src/` | The web app. |

`docs/ENGINEERING_OVERVIEW.md` is the one-page map of how it fits together and
why: decisions, measurements, and what was tried and dropped.

## How well it answers

Measured in December 2026 with [the default models](#the-models-it-uses). The
numbers for finding a page and for answering come from scripts in `api/evals/`, so you
can check them or run them on your own documents.

### Finding the right page

[ViDoRe V3](https://arxiv.org/abs/2601.08620) is a public test made by other people:
real European reports full of tables and charts, and questions in six languages. We
ran all 1,908 questions of its HR set. NDCG@10 scores the first ten pages found, 100
being perfect.

| System | NDCG@10 |
| --- | --- |
| Word search (BM25) | 12.8 |
| Qwen3-Embedding-0.6B, the model Syntext uses, alone | 37.7 |
| Qwen3-Embedding-8B | 47.6 |
| Jina v4, text | 52.8 |
| **Syntext** | **53.5** |
| ColEmbed-3B-v2, reads pages as pictures | 62.3 |
| Jina v4 with the zerank-2 reranker | 66.5 |

Syntext has a right page in the first five results for 84% of the questions: 89% in
English, 82% to 84% in French, German, Italian, Portuguese and Spanish. The other
scores are from the paper. They were given the benchmark's own page text; Syntext
read the PDFs itself.

### Answering

An answer counts only when it cites the page that holds the answer. The first three
sets are ours. A model does not answer the same way twice, so one run moves by about
3 either way.

| Questions about | Right page cited | Runs |
| --- | --- | --- |
| HVAC service manuals | 15.8 of 20 | five, 25 to 30 December: 17, 14, 16, 16, 16 |
| Small-business guides (IRS, OSHA, ADA, SBA) | 19.2 of 27 | five, 25 to 30 December: 17, 21, 18, 18, 22 |
| Official documents, questions in 11 languages | 42.7 of 51 | three, 14 December: 41, 43, 44 |

The small-business set also asks four things its documents do not cover. All four
were declined, in all five runs.

On ViDoRe we asked 100 of the English questions and had another model compare each
answer with the reference answer. 57 were right and 63 cited a right page. Questions
about tables (17 of 37 right) and charts (16 of 31) are the hardest. Most misses
had the right page in the first five results, so reading the page is the weak part
now, not finding it.

A typical answer took 10 to 15 seconds.

### Creating and changing documents

These tests are smaller, ours, and checked by hand.

| What it did | Result | Tested on |
| --- | --- | --- |
| Filled in a Word template | 60 of 65 blanks right | Five templates, one run each. Four blanks were left empty, one answer was vague, and none was made up. |
| Translated trade words | 49 of 50 right | Service manuals, into French. The word list is ours, not a technician's. |
| Translated tables | 1,037 of 1,037 cells in place, every number the same | Nine pages of service manuals, into French, Spanish and German |

Writing a document from scratch and translating a video have no score yet.

### The models it uses

These are the defaults with DeepInfra, and what the scores were measured with. Other
models will score differently.

| Job | Model | Where it runs |
| --- | --- | --- |
| Searching by meaning | Qwen3-Embedding-0.6B | Your AI provider |
| Putting the best passages first | Qwen3-Reranker-4B | Your AI provider |
| Planning and searching | gpt-oss-120b | Your AI provider |
| Writing and checking answers | gpt-oss-20b | Your AI provider |
| Translating, and filling in templates | Qwen3.8 Flash | Your AI provider |
| Reading pages and scans | Docling, RapidOCR, Tesseract | Your server |
| Listening to recordings | Whisper large-v3-turbo | Your server |
| Speaking in translated videos | Supertonic 3 | Your server |

The ones at your AI provider can run on your own hardware instead. See
[Two ways to run it](#two-ways-to-run-it).

### Run it yourself

```bash
python -m api.evals.vidore fetch --set hr --data ./vidore-hr
```

Upload the PDFs it saves to a workspace, then run `api.evals.vidore retrieval` and
`api.evals.vidore answers` on that workspace. `api/evals/run_benchmark.py` asks your
own questions: copy one of the `.yaml` files beside it and list your questions and
the pages that answer them.

## Two ways to run it

| | Your server, outside AI | Fully private |
| --- | --- | --- |
| Runs on your infrastructure | Syntext, the database, the files, chats | Everything, including the AI models |
| AI models | An outside provider (OpenAI, DeepInfra and others) | Your own model server (vLLM, Ollama, LM Studio) |
| What leaves your network | The text of each document once, to be indexed, and each question with the passages that answer it, to the providers you chose | Nothing |
| GPU | Not needed | Depends on the models you choose |
| Cost to run | One modest server plus pay-per-use AI | A server sized for your models |

Both use the same Syntext. You can start with an outside provider and move to your
own models later in `.env`. Moving the answering model is a settings change;
moving the embedding model also means re-uploading your documents, because stored
vectors belong to the model that made them.

## Requirements

**Minimum**, for a light installation using an outside AI provider:

- A Linux server with Ubuntu 22.04 or later and an Intel or AMD processor.
- 8 GB of memory, 2 CPU cores and 30 GB of free disk space.
- An OpenAI-compatible endpoint for answers and one for embeddings, from a
  provider or from a model server you run.
- No GPU.

**Recommended**, for a team using it every day:

- 16 GB of memory or more, and 4 CPU cores or more.
- 50 GB of free disk space for the application, plus room for your documents,
  which grows with what you upload.

**Running your own AI models** needs more, on top of the above: memory, GPU memory
and storage depend on the models you choose, their size and quantization, the
context length and how many people use it at once. Syntext itself, its database,
search and document reading never need a GPU.

**Document reading is the heavy part.** Docling extracts text, tables and scanned
pages on your server instead of sending them to an outside service. Reading our
HVAC test set (five service manuals, 433 pages, dense tables) peaked at about 3 GB
of memory, which is why the worker is given 4 GB. Larger or heavily scanned
documents can need more. The worker reads two documents at a time and files of
8 MB or more one at a time, so memory stays bounded when many files arrive
together.

## Deploy

### For developers: run from source

For people who want to read, change or build on the code. Everyone else, see
[Get started](#get-started).

```bash
git clone https://github.com/Sarsue/SynTextAI.git syntext
cd syntext
./start.sh
```

That is the whole install. `start.sh` starts Syntext with Docker Compose, waits
until it answers, and prints a setup link. The first start downloads the image
(a few GB) and takes a few minutes. No settings file is needed: every setting
has a default, and the internal secret is generated on first start.

Open the link to finish setup: name your company, create your account, and
paste your AI model key (by default, a [DeepInfra](https://deepinfra.com) key,
the setup our published scores measure). Only someone with the link can set
Syntext up, so keep it to yourself. Then invite your team from
**Settings > Team**. Nobody can sign themselves up. If email is not set up, Team
shows each invite link for you to copy and send.

To use another provider or your own models, or to change any default, create
a `.env` next to `docker-compose.selfhost.yml` (see **Configuration** and
`env.example`) and run `./start.sh` again. A `.env` can also create the owner
instead of the setup page: `OWNER_EMAIL`, `OWNER_PASSWORD` (a starting password
you must change at first sign-in) and `COMPANY_NAME`.

To build the image from your checkout instead of downloading it:
`./start.sh --build`.

To follow along while it starts:

```bash
docker compose -f docker-compose.selfhost.yml logs -f app
```

### Reach it from anywhere

A server set up with the one line in [Get started](#get-started) already has a
secure address. This is for an install that runs in Docker.

Behind a public domain, put a reverse proxy (Caddy, nginx, Traefik) in front for
HTTPS and point it at port 3000. Set `APP_URL` to the `https://` address so
sign-in cookies are marked secure.

Or use a Cloudflare Tunnel, which needs no open ports and no public IP, so a
machine behind a home or office router works. Create a tunnel in Cloudflare
(Zero Trust, Networks, Tunnels, choose Docker), then add to `.env`:

```
COMPOSE_PROFILES=tunnel
CLOUDFLARE_TUNNEL_TOKEN=the long token after --token in the command Cloudflare shows
```

Run `docker compose -f docker-compose.selfhost.yml up -d`, then in the tunnel's
public hostnames point your domain at `http://app:3000`.

### Audio and video

Recordings are transcribed by a speech service that runs next to Syntext, off
by default. Add one of these to `COMPOSE_PROFILES` in `.env` and start again:

```
COMPOSE_PROFILES=speech        # on the CPU: an hour of audio takes about 30 minutes
COMPOSE_PROFILES=speech-gpu    # on an NVIDIA GPU: an hour takes about 6 minutes
```

Combine profiles with commas (`tunnel,speech-gpu`). The service is built from
`speech/` the first time, from a checkout (`./start.sh --build`), and downloads
the Whisper model (`large-v3-turbo`, about 1.6 GB) on first use. On a GPU it
takes about 1.5 GB of the card's memory. A recording can be up to 2 GB
(`MAX_MEDIA_SIZE_MB`). Behind Cloudflare's free plan, no upload over 100 MB gets
through.

The same service speaks for Translate a video, on the processor, with the
[Supertonic 3](https://huggingface.co/Supertone/supertonic-3) voices (about 400 MB
on first use). Their licence allows work use, asks you to say that a machine made
the voice, and forbids passing it off as a real person. Syntext shows that note at
the start of each video.

### A watched folder

Syntext can keep a workspace in step with a folder on the computer it runs on,
such as your OneDrive, Dropbox or Google Drive folder. Name the folder in `.env`
and start again:

```
WATCH_FOLDER=/Users/you/OneDrive - Your Company
```

Then, as an owner or admin, open **Settings > Watched folder** and choose the
workspace. Every minute, Syntext adds new files, reads changed files again, and
removes documents whose files were deleted. The old version keeps answering
until the new one is ready. Syntext only reads the folder and never changes it.

- If the folder goes missing or empty, or most of it vanishes at once, nothing
  is removed, and Settings says why.
- A file that is only in the cloud cannot be read. Make the folder available
  on this computer (in OneDrive, "Always keep on this device").
- Files are added as the person who chose the workspace, so the folder's
  documents are visible to everyone in that workspace.
- On a team server, the folder must be on the server. Mail and chat apps keep
  no readable files, so they need their own connectors.

## Configuration

Nothing is required: `docker-compose.selfhost.yml` has a default for every
setting, and the setup page takes the company, the owner and the model key. To
change a default, put it in a `.env` next to the compose file (`env.example`
lists them all) and run `./start.sh` again.

If you downloaded Syntext, both files are in the `Syntext` folder in your home
folder. Change `.env` there, then run Syntext again instead of `./start.sh`.

**Settings you are most likely to change**

| Variable | What it is |
| --- | --- |
| `APP_URL` | The address people reach Syntext at. Default `http://localhost:3000`. Set the `https://` address behind a domain, so sign-in cookies are marked secure. |
| `APP_PORT` | The port on this machine. Default `3000`. |
| `INFERENCE_BASE_URL`, `MODEL_ACCESS_KEY`, `MODEL_CHAT_ID` | Your OpenAI-compatible model endpoint, its key, and the model that answers. Default DeepInfra and `openai/gpt-oss-20b`; a key in `.env` replaces the one from the setup page. |
| `DO_EMBEDDINGS_URL`, `MODEL_EMBEDDING_ID` | The embedding endpoint and model. Default `Qwen/Qwen3-Embedding-0.6B` (multilingual, 1024 dimensions). |
| `RERANK_URL` | The reranking model. On by default with DeepInfra (`Qwen/Qwen3-Reranker-4B`), off with any other provider unless you give an address. `off` turns it off. |
| `DATABASE_PASSWORD` | The bundled database's password. The database is only reachable inside Docker; change it if you like. |
| `INTERNAL_API_SECRET` | Signs internal links and document URLs. Generated on first start if unset. |
| `CORS_ORIGINS` | Only when another site calls Syntext's API from a browser. |

**Optional**

- **Email** (`SMTP_*`): sends invite and password-reset emails. Without it, invite
  links are shown for you to copy, and nothing else depends on email.
- **Object storage** (`STORAGE_BACKEND=s3` plus `S3_*`): use an S3-compatible
  store (MinIO, Garage, Amazon S3) instead of local disk.
- **A separate embedding provider** (`EMBEDDING_API_KEY`): defaults to
  `MODEL_ACCESS_KEY`.

## Roles and security

- **Owner:** everything. **Admin:** everything except ownership; uploads and
  deletes documents, invites and removes people. **Staff:** reads and asks.
- Access can be limited per person to chosen workspaces.
- Accounts are by invitation only. Removing a person in Team ends their access on
  their next request, including the live-updates connection.
- Passwords are hashed with argon2. Sign-in uses an httpOnly session cookie.
  Failed sign-ins and password-reset requests answer the same way whether or not
  the account exists, and all of them are rate limited.
- The starting owner password from `.env` must be replaced before anything else
  works.
- Search enforces workspace access inside the search engine, and a test fails the
  build if any route reaches documents without a workspace check.
- The web app sends no analytics. The only data that leaves the server is what
  goes to the model endpoints you configure: questions and passages to the chat
  model, passages to the embedding model. Run both yourself and nothing leaves.
  Email (if configured) goes through your SMTP server, and files go to your S3
  bucket if you chose S3. Nothing is sent to us.

## Backup and restore

On a Linux server set up with the one line, `sudo syntext backup` makes a backup and
`sudo syntext restore <file>` puts one back. The rest of this section is for an
install that runs in Docker.

If you downloaded Syntext, first get the backup script, once. Open a terminal in
the `Syntext` folder in your home folder, with Syntext running (on Windows, use a
WSL terminal):

```bash
docker compose -f docker-compose.selfhost.yml cp app:/app/syntext .
```

One command backs up everything that makes up your install, in one dated file:

```bash
./syntext backup
```

It writes `backups/syntext-backup-<date>.tar.gz` containing:

- **the database**: accounts, workspaces, who can see what, document text, the
  search index and chats, exported consistently while people keep working;
- **the uploaded files** (with disk storage; with S3, back up the bucket with your
  provider's versioning or snapshots);
- **your settings** (`.env`), which include secrets, so keep backups somewhere
  safe and off the server.

To put an install back, on the same server or a new one with Syntext installed:

```bash
./syntext restore backups/syntext-backup-<date>.tar.gz
```

It shows what the backup contains and asks you to type `RESTORE`. Before changing
anything it takes a safety backup of the current state, so a restore can itself be
undone. It then stops Syntext, restores the database in one transaction (if that
fails, the database is left as it was), restores the files, and starts Syntext
again. Your current `.env` is kept; the backup's settings are saved beside it as
`.env.from-backup` for you to compare. It refuses a backup made by a newer version
of Syntext than the one installed: update first, then restore.

### Nightly backups, automatically

Turn on a backup every night at midnight, once:

```bash
./syntext schedule
```

From then on the server backs itself up every night into `backups/`, keeping the
newest 7 and deleting older ones, with a log in `backups/backup.log`. Seven rather
than one: with a single overwritten copy, a mistake made late in the day is backed
up at midnight and the good copy is gone before anyone notices. Choose a different
count or time with `./syntext schedule --keep 14 --hour 2`; turn it off with
`./syntext unschedule`. It adds one marked line to the server's crontab and leaves
everything else there alone.

Backups on the same server do not survive the server itself failing. Copy them
somewhere else too (another machine, or object storage), or ask us to set that up.

Nothing else on the server needs installing: the script runs the database tools
in throwaway Docker containers.

## Updating

A Linux server set up with the one line updates itself. If you downloaded Syntext
for Mac or Windows, run it again. If you run it from source, run
`git pull && ./start.sh`. Either way it downloads the newest image and restarts;
the migration step updates the database first.

For a server that should keep itself up to date, building from source:

```bash
./syntext update
```

That checks for a newer release on `master` and, if there is one, takes a
backup, pulls it, rebuilds while the running version keeps serving, and waits
for the app to report healthy. The migration step brings the database up to date
before the new version serves. If the new version does not turn healthy, it
goes back to the previous code by itself, and if the new version had already
changed the database, it restores the backup it took first. A release that was
rolled back is not tried again until a newer one appears (`--retry` forces it).
It will not update over files you edited on the server.

To update automatically, checking every 5 minutes:

```bash
./syntext autoupdate
```

Each update is logged in `backups/update.log`. Stop with `./syntext autoupdate
off`. The server pulls from GitHub, so it needs no open port and no deploy key.
To follow another branch, pass `--branch <name>` and check that branch out first.

## Limitations

- **One company per install.** Syntext is not built to host many companies on one
  server.
- **Pictures are read for their words only.** Words printed inside a diagram, a
  chart or a photo are read. What the lines, bars or objects show is not, so a
  question answered only by the shape of a wiring diagram is missed, and a photo
  with no words in it is refused.
- **Answers are not always right.** [How well it answers](#how-well-it-answers) has
  the numbers. Check the cited page before acting on an answer that matters.
- **Photographed signs in Persian and Urdu are read less well** than a full page of
  text, and a single word in Russian capitals can be mistaken for Latin letters.
- **Exact-word search is weak in Thai.** Thai writes no spaces between words, so
  a word is matched only where spaces happen to set it apart. Search by meaning
  still works. Chinese and Japanese are split into words first, and other
  languages use their own word rules.
- **Changing the embedding model means embedding every document again.** Nothing
  is uploaded twice: `python -m api.scripts.reembed_chunks --all` does it from the
  stored text. The new model must give 1024 dimensions.
- **Without email, the owner cannot reset a forgotten password.** For everyone
  else, an admin makes a reset link in Settings and passes it on.
- **Old Office files are refused.** Save `.doc`, `.ppt` and `.xls` in the current
  format first. Attachments inside an email are not read.
- **One server.** Postgres and the worker run on the same machine. The worker
  reads up to two documents at once, and files of 8 MB or more one at a time, so
  a large batch of uploads takes a while to become searchable.
- **Postgres only, for now.** A SQLite option for a desktop app is planned; the
  search engine already sits behind an interface for it.
- **In Docker, no built-in HTTPS.** Put your own reverse proxy in front, or use the
  Cloudflare tunnel in the compose file. The one-line install has it.
- **Recordings are heard, not watched.** Video is transcribed from its sound;
  what is only shown on screen (slides, captions burned in) is not read.

## Support and sponsorship

Syntext is free, and keeping it that way is the point.

- **Need it set up, secured or integrated for your team?** Setup, self-hosting and
  support consulting is available through [Osas Inc](https://osas-inc.com).
- **Want to support the project?** Get in touch through
  [Osas Inc](https://osas-inc.com) to sponsor the work.

## Contributing

Issues and pull requests are welcome. For development, `docker-compose.local.yml`
runs the stack with hot reload. Read `docs/ENGINEERING_OVERVIEW.md` first: it
records why things are the way they are, including what was measured and dropped.
To extend Syntext without changing it, see [Building on Syntext](docs/DEVELOPERS.md).

## License

[Apache License 2.0](LICENSE). You are free to use, modify and run Syntext,
including commercially. See the LICENSE file for the full terms.
