# Building on Syntext

Syntext answers questions from a company's own documents, on its own server.
This guide is for developers who want to make it fit their work: a clinic that
reads its own file format, a studio that turns recordings into clips, a finance
team that pre-sorts expenses before the accountant sees them.

You do not need to fork Syntext to do most of that. You add to it.

Each part of this guide says whether it works **today** or is **planned**.
Planned parts are being designed now and may change before they ship.

## Ways to extend it

| You want to | Today | Planned |
| --- | --- | --- |
| Use your own AI models | Settings in `.env`, any OpenAI-compatible server | |
| Call Syntext from your own software or AI assistant | API keys and the MCP connection | Add-on tools on the MCP connection |
| Add your own pages, routes or a home page section | Add-ons | Pages inside the app, a row in Settings |
| Read a new file format | Change `api/ingestion` in your own copy | An add-on registers a reader |
| Add a tool people run in a workspace | | A Tools menu add-ons fill |
| Run long work (video, big files) | | Add-on jobs in the worker |
| Use software the server does not have | | An add-on brings its own container |

If what you need would help every Syntext user, consider sending it to the
project instead. See [Contributing](#contributing).

## How Syntext is put together

Five containers run from `docker-compose.selfhost.yml`:

- `app` serves the web app and the API.
- `worker` reads uploads and writes answers in the background.
- `migrate` updates the database, then exits.
- `postgres` stores everything, including the search index.
- `redis` passes jobs from `app` to `worker`.

The code is in modules under `api/`: ingestion (reading files), language, query
(search and answers) and operations. A device gateway comes with the desktop app. The
[README](../README.md) explains how a document is read and how a question is
answered.

## Your own AI models

Syntext talks to any server that speaks the OpenAI API: a provider, or your own
vLLM, Ollama or LM Studio. Set the addresses and model names in `.env`. See
**Configuration** in the [README](../README.md#configuration).

Changing the answering model is a settings change. Changing the embedding model
means uploading your documents again, because stored vectors belong to the model
that made them.

## Calling Syntext from outside

**Today.**

- **API keys.** An owner or admin creates a key for a workspace in Settings. A
  key can never do more than the person who made it, and it stops working when
  it is revoked or that person loses access.
- **MCP.** Claude and other AI assistants can connect to Syntext and search your
  documents. Three tools, all read only: search the knowledge base, read a page
  in full, and list drafts. Every answer carries its citation.

## Add-ons

**Today.** An add-on is a Python package in your install's `addons` folder.
Syntext loads it when it starts. It can add API routes, its own pages, its own
database tables and a section on the home page. The code that loads it is
`api/core/addons.py`.

### Where it goes

```
syntext/
  docker-compose.selfhost.yml
  addons/                 <- your add-ons, mounted read only at /app/addons
    my_addon/
      __init__.py         <- register(app), and HOME_ASSETS if it has a home section
      static/
        home.js
        home.css
```

The folder is ignored by git, so your add-ons never mix with Syntext's code. Keep
each add-on in its own repository and clone it here.

### The smallest add-on

```python
# addons/hello/__init__.py
from fastapi import APIRouter, Depends
from api.core.auth import authenticate_user

router = APIRouter(prefix="/addons/hello/api")

@router.get("")
async def hello(user=Depends(authenticate_user)):
    return {"hello": user["user_id"]}

def register(app):
    app.include_router(router)
```

Restart the app (`docker compose -f docker-compose.selfhost.yml restart app`) and
open `/addons/hello/api` while signed in.

### A section on the home page

Declare a script and a stylesheet. The home page loads them, from your own
server only, and gives the script an empty `<div id="home-addons">` to fill.

```python
HOME_ASSETS = [{"script": "/addons/hello/static/home.js",
                "style": "/addons/hello/static/home.css"}]

def register(app):
    from fastapi.staticfiles import StaticFiles
    import os
    app.mount("/addons/hello/static",
              StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static")))
```

The page's security rules allow scripts from your own server only, so bundle
what you need. Write text with `textContent`, never `innerHTML`, so nothing a
visitor typed can run as code. The app is a single-page app: the slot can be
drawn again after someone navigates away and back, so fill it whenever it
appears empty.

### Your own tables

Create them yourself when the app starts, and prefix them `addon_<name>_` so they
never collide with Syntext's:

```python
from sqlalchemy import Column, Integer, MetaData, String, Table
from api.models.async_db import get_engine

metadata = MetaData()
notes = Table("addon_hello_notes", metadata,
              Column("id", Integer, primary_key=True),
              Column("text", String, nullable=False))

async def ensure_tables():
    async with get_engine().begin() as conn:
        await conn.run_sync(lambda c: metadata.create_all(c, checkfirst=True))

def register(app):
    app.router.add_event_handler("startup", ensure_tables)
```

Do not add Syntext migrations for an add-on. Its history must not depend on your
code. Backups include your tables.

### Who may do what

Use Syntext's own checks. Never trust a workspace id a browser sends without
checking it:

```python
from api.core.permissions import Capability, assert_workspace_capability
from api.core.auth import get_store

@router.post("/workspaces/{workspace_id}/thing")
async def thing(workspace_id: int, user=Depends(authenticate_user), store=Depends(get_store)):
    await assert_workspace_capability(store, user["user_id"], workspace_id, Capability.UPLOAD_DOCUMENT)
    ...
```

### When it breaks

An add-on that fails to load is logged and skipped, and the rest of Syntext keeps
running. Check the log for `Add-on <name> failed to load`.

### Testing it

Run your tests inside Syntext's own test setup, so they exercise the real app
with your add-on loaded. From a Syntext container with your add-on mounted at
`/app/addons`:

```bash
SYNTEXT_ADDONS_DIR=/app/addons python -m pytest /app/addons/tests -p api.tests.conftest --rootdir /app -o asyncio_mode=auto -o asyncio_default_test_loop_scope=session -o asyncio_default_fixture_loop_scope=session
```

Import `api.app` at the top of your test file so the add-ons load before your
tests import them. The fixtures `client`, `store` and `tenant` give you a real
app, a test database and a company with an owner.

### Today's limits

Add-ons import Syntext's internals directly (`api.core.auth`,
`api.models.async_db`), and those can change between releases. Pin the Syntext
version you tested against. The planned helpers below replace this with one
stable module.

## Planned: add-on contract, version 1

This is being designed now.

- **A manifest.** Each add-on declares its name, version, the contract version
  it was built for, and what it adds. Syntext refuses an add-on built for a
  contract it does not support, instead of half-loading it.
- **One stable helpers module.** The only thing an add-on imports: who the user
  is and what they may do, a workspace's documents and transcripts, the
  configured AI model, saving a result as a file or draft, jobs, and settings.
- **Readers.** An add-on registers a reader for a file extension.
- **Tools.** A Tools menu in each workspace lists add-on tools. A tool has a
  form, shows progress, and saves its result into the workspace, where it can be
  searched and cited like anything else.
- **Pages inside the app,** with the app's header, sign-in and theme.
- **Jobs.** The worker loads add-ons too, so long work runs in the background
  with progress.
- **Its own container,** for software the server image does not have, called
  over the internal network only.
- **Connectable tools.** An add-on tool can be offered to connected AI
  assistants, off by default, turned on one tool at a time.

## Examples

### A clinic's own file format

A clinic wants Syntext to read its exported visit notes, saved as `.visit` files.

**Planned, with readers.** The add-on registers a reader for `visit`. A reader
turns a file into passages. Each passage is a dict:

```python
{"page_num": 3,                 # where it is, for the citation
 "text": "...",                 # what is searched and embedded
 "page_text": "...",            # the whole page, shown when a citation is opened
 "flags": {...}}                # optional: what kind of passage it is
```

Syntext does the rest: it embeds the passages, detects the language, and cites
them in answers.

**Today, in your own copy.** Write a reader beside the others in
`api/ingestion/` (`spreadsheet.py` is the simplest to copy), and add its
extension to `factory.py` and to the list in `api/ingestion/__init__.py`.

Medical records are sensitive. Run your own models
([Two ways to run it](../README.md#two-ways-to-run-it)) if nothing may leave your
network, and follow your own rules on what may be stored.

### Clips from recorded lectures

A studio wants to turn recorded lectures into short captioned clips for social
media.

**Planned, with tools, jobs and its own container.** A tool on a recording:

1. Reads the transcript with timings, through the helpers.
2. Asks the model for strong short moments.
3. Lets a person pick, trim and edit the caption words.
4. Sends the audio, words and an image to the add-on's own video container,
   which makes the clip.
5. Saves each clip into the workspace.

Today Syntext keeps a recording's transcript in one-minute passages. Exact clips
need the sentence timings the speech step already makes, kept rather than
discarded. That change comes first.

### Expenses sorted for an accountant

**Planned, with tools and jobs.** A tool on a spreadsheet already in the
workspace. The model gives each line a likely category, a short reason and a
confidence, and flags what it cannot place. The result is a new spreadsheet,
flagged lines first. It is a first pass to save the accountant time, not tax
advice.

## Rules every add-on follows

1. Same permissions as Syntext. Check the user's capability in the workspace for
   every action. Never read another workspace's data.
2. Its own tables, prefixed `addon_<name>_`. No Syntext migrations.
3. Fails alone. Never take the app down; show errors in your own part of the
   page.
4. Results are ordinary documents. Save what a tool makes as a file or draft, so
   people can search, cite and delete it.
5. No secrets in code or in the browser. Read keys from the environment on the
   server.
6. Write for people: plain words, and say if your add-on is English only.
7. Measure what you claim on real data before you call it done.

## Contributing

Build an add-on when the feature is yours: your format, your workflow, your
brand. Send a change to Syntext when it would help everyone, like a common file
format or a fix. Open an issue first for anything large, so we can agree on the
shape before you build it.

Syntext is Apache-2.0. Your add-ons are yours, under the license you choose.
