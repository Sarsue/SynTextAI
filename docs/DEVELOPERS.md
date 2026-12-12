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
| Add a tool people run in a workspace | The Tools list: a form drawn from JSON Schema | Your own page for complex tools |
| Run long work in the background | Add-on jobs in the worker | Heavy video work in its own container |
| Use software the server does not have | Listed in the add-on's label; you install it | |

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

### Trust first

An add-on is Python that runs inside the Syntext app, with the app's full
rights: the database, the files, the settings and every user's session. Nothing
contains it. Install only add-ons you wrote or trust as much as Syntext itself.
The same goes for an add-on's scripts in the browser: served from Syntext's own
address, they can read anything the app can.

Syntext has no add-on sandbox and no add-on marketplace. Add-ons that run apart
from the app, with their own narrow permissions, may come later. Until then,
treat every add-on as part of your install.

### What an add-on is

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
      addon.json          <- its label: name, version, contract
      __init__.py         <- register(app), and HOME_ASSETS if it has a home section
      static/
        home.js
        home.css
```

The folder is ignored by git, so your add-ons never mix with Syntext's code. Keep
each add-on in its own repository and clone it here.

### The label

Every add-on has an `addon.json` beside its `__init__.py`. Syntext reads it
before running any of the add-on's code.

```json
{
  "name": "hello",
  "version": "1.0.0",
  "contract": 1,
  "description": "Says hello to whoever is signed in.",
  "requires": []
}
```

- `name` is the add-on's folder name.
- `version` is your add-on's version, like `1.0.0`.
- `contract` is the add-on contract you built it for. This Syntext supports
  contract 1.
- `description` is one plain line.
- `requires`, optional, lists software the server must have, such as `ffmpeg`.
  Syntext does not install it. Your install steps say how.

With no label, a broken label, or a contract this Syntext does not support, the
add-on is refused and none of its code runs. The log says why:

```
Add-on hello refused: it was built for add-on contract 2; this Syntext supports 1
```

### The toolbox

An add-on uses one part of Syntext and nothing else: the toolbox.

```python
from api import addon
```

Everything behind it can change between releases. The toolbox only changes with
a new contract number, and your label says which one you built for.

| Helper | What it does |
| --- | --- |
| `addon.router(name)` | Your web addresses, under `/addons/<name>/api`, open only to signed-in people. `public=True` opens them. |
| `addon.signed_in` | Gives a route the `Context` of the person calling it. |
| `addon.Context` | `user_id`, `language` (the answer language they chose, or None), `device`, and `can()` / `require()`. |
| `ctx.device` | `kind` (`phone`, `tablet`, `desktop` or `unknown`), `installed` (the installed app or a browser tab), `width`. |
| `addon.documents` | `in_workspace`, `get`, `pages`, `transcript` (with timings, in seconds), `original` (the file as uploaded) and `table` (a spreadsheet's sheets as headers and rows). |
| `addon.search.search` | Search a workspace. Passages come back with their source and place: "page 3", "sheet 2", "at 12:00". |
| `addon.models.ask` | Ask the install's own AI model, the same one its answers use. `max_tokens` up to 8000 for long writing; `effort` for how much a reasoning model thinks first. |
| `addon.answers.ask` | Ask the documents a question the way Chat does: the answer and its sources. |
| `addon.conversations.recent` | The last messages of a chat in the workspace, oldest first. A chat from another workspace reads as empty. |
| `addon.results` | `save_draft` (Markdown, approved by a person before it is searched; with the `request` and the `sources` it was written from) and `save_file` (read and searched like an upload). `save_table` writes sheets to a new .xlsx. `save_text` shows text in the app and saves no document. The others count against the plan's document limit. |
| `addon.settings` | `get` and `put`, per install or per workspace. JSON values, up to 64 KB. Not for secrets. |
| `addon.database` | Your own tables, named `addon_<name>_...`. |
| `addon.static` | Serve your scripts, styles and pictures at `/addons/<name>/static`. |
| `addon.tool` | A tool in the workspace's Tools list: a job with a title and a form. |
| `addon.job`, `addon.jobs` | Background work on the worker: declare a job, then `start`, `get` and `stop` it. |
| `addon.on_document_ready`, `addon.on_document_deleted` | Run something when a document finishes reading or is deleted. |
| `addon.READ`, `UPLOAD`, `DELETE`, `EDIT_WORKSPACE` | What a person may do in a workspace. |

**Every helper checks permission itself, every time.** Pass it the `Context` and
the workspace or document. It answers only if that person may, right now. A
document in a workspace they cannot open is "not found", so nobody can learn
which documents exist elsewhere. Someone removed from a workspace is refused on
the very next call.

### The smallest add-on

```python
# addons/hello/__init__.py
from api import addon

router = addon.router("hello")

@router.get("")
async def hello(ctx: addon.Context = addon.signed_in):
    return {"hello": ctx.user_id, "on": ctx.device.kind}

def register(app):
    app.include_router(router)
```

Add the label above as `addons/hello/addon.json`, restart the app
(`docker compose -f docker-compose.selfhost.yml restart app`) and open
`/addons/hello/api` while signed in. The log says
`Add-on loaded: hello 1.0.0 (contract 1)`.

### A tool that does a whole job

Read a document, ask the model, save the result where people will find it:

```python
@router.post("/workspaces/{workspace_id}/files/{file_id}/summary")
async def summarise(workspace_id: int, file_id: int, ctx: addon.Context = addon.signed_in):
    document = await addon.documents.get(ctx, file_id)
    pages = await addon.documents.pages(ctx, file_id)
    words = 40 if ctx.device.small_screen else 150
    summary = await addon.models.ask(
        ctx, f"Summarise in {words} words:\n\n" + "\n\n".join(p["text"] for p in pages))
    draft_id = await addon.results.save_draft(
        ctx, workspace_id, title=f"Summary of {document['name']}",
        content=summary, made_by="Hello summaries")
    return {"draft_id": draft_id}
```

Syntext keeps this exact add-on in `api/tests/addon_fixtures/toolbox_demo`, and a
test fails if it ever imports anything but the toolbox.

### Long work in the background

Anything that takes more than a few seconds runs as a job on the worker, the
part of Syntext that reads uploads. The page starts it and gets an id back; the
person watches it and can stop it.

```python
@addon.job("hello", "sort", needs=addon.UPLOAD, time_limit=600)
async def sort(job: addon.Job, inputs: dict):
    rows = await addon.documents.pages(job, inputs["file_id"])
    out = []
    for n, row in enumerate(rows, 1):
        await job.progress(n, len(rows), f"Sorting sheet {n} of {len(rows)}")
        out.append(await addon.models.ask(job, f"Categorise:\n{row['text']}"))
    await addon.results.save_file(job, job.workspace_id, filename="sorted.csv",
                                  data="\n".join(out).encode())

@router.post("/workspaces/{workspace_id}/sort/{file_id}")
async def start_sort(workspace_id: int, file_id: int, ctx: addon.Context = addon.signed_in):
    return {"job_id": await addon.jobs.start(ctx, "hello", "sort", workspace_id, {"file_id": file_id})}
```

A page follows a job at `GET /api/v1/addon-jobs/<id>` and stops it with
`POST /api/v1/addon-jobs/<id>/stop`. The person who started it also gets live
`addon_job` updates. A job is a `Context` too, so it uses the same toolbox, with
`job.workspace_id` and the `job.device` it was started from.

What Syntext promises about every job:

- **One person, one workspace,** fixed when it starts.
- **Permission is checked when it runs,** and on every read and save. Remove
  someone and their job stops at its next step.
- **Progress** through `job.progress(done, total, message)`.
- **Stop** takes effect at the next `progress` or `check_stopped()`. Anything the
  job saved is removed.
- **A time limit:** 10 minutes by default, 60 at most.
- **No second copies.** What a job saves through `addon.results` is recorded. If
  the job runs again, after a passing failure or a crashed worker, that output is
  removed first.
- **One retry,** only for a passing problem (the model or storage was down).
  A refusal or a bug is never retried.
- **Its own lane** on the worker, one add-on job at a time by default
  (`ADDON_CONCURRENCY`). Uploads and answers never wait behind add-on jobs.
- **At most five** waiting or running jobs per person.

The worker shares memory with document reading. Text work fits well; heavy
video work does not belong there.

### A tool in the Tools menu

Tools are listed in the Knowledge Base column: Chat, Find, Write, Summarize,
Tidy, then any an add-on brings. The one you pick opens in the main area.

A tool has three parts: the work (your Python), the form and the result. Most
tools let Syntext draw the form and the result. If yours needs more, such as a
timeline for cutting clips, give it its own page with `addon.router` and
`addon.static` and start the same job from there.

**Syntext's own Write is built this way.** `api/builtin/write.py` uses nothing
but the toolbox. It is the best example to copy: search, an optional conversation, a long model answer, a draft
with its sources, progress and a plain refusal when the documents do not cover
the request. A test fails if it ever imports anything else from Syntext.

`api/builtin/summarize.py` is the shortest example, and the one to copy for a
tool that answers on the screen and asks no AI model.

`api/builtin/tidy.py`, Tidy a spreadsheet, is the example for a tool in the
menu that reads a spreadsheet and saves a new one: a document field, optional
fields, `documents.table`, the model called in batches with progress between
them (where Stop takes effect), and `results.save_table`. Its rules that must
hold whatever the model says are plain code next to the prompt, with tests.

Most add-ons should start here. A tool is a job with a title and a form.
Syntext draws the form, checks it, runs the job and shows its progress, so you
write no screens.

```python
@addon.tool("hello", "sort",
            title="Sort expenses",
            description="Suggests a category for each line, for your accountant.",
            form={"type": "object",
                  "properties": {
                      "sheet": {"type": "integer", "format": "document",
                                "title": "Spreadsheet", "accept": [".xlsx", ".csv"]},
                      "country": {"type": "string", "title": "Country",
                                  "enum": ["Canada", "United States"]}},
                  "required": ["sheet"]},
            needs=addon.UPLOAD, produces="file",
            translations={"fr": {"title": "Trier les dépenses"}})
async def sort(job: addon.Job, inputs: dict):
    ...  # the same as any job
```

The form is JSON Schema, limited to what a form needs:

| Field | Schema |
| --- | --- |
| Text | `{"type": "string"}`, with `maxLength`, `minLength`, `default` |
| A choice | `{"type": "string", "enum": [...]}` |
| A number | `{"type": "number"}` or `"integer"`, with `minimum`, `maximum` |
| Yes or no | `{"type": "boolean"}` |
| A document in this workspace | `{"type": "integer", "format": "document", "accept": [".xlsx"]}` |
| A list of text, one per line | `{"type": "array", "items": {"type": "string"}, "maxItems": 50}` |

Anything else is refused when the add-on loads, with the reason in the log, so
a form never breaks in front of someone.

- **Who sees it:** people allowed `needs` in that workspace. Staff who can only
  read never see a tool that writes.
- **Its own place:** `listed=False` keeps a tool out of the menu when your own
  page starts it, as Write's own box starts Write. Its runs stay out of the list
  too.
- **An answer on the screen:** declare `produces="text"` and call
  `addon.results.save_text` with `text` (Markdown), `passages` (quoted sentences,
  each with its file and page) or `tables` (a look at some rows). Syntext draws
  it with links to the pages. `private=True` shows it only to the person who ran
  it.
- **No AI model:** `uses_model=False` promises the tool never asks one, so it
  costs nothing to run. `addon.models` and `addon.answers` refuse if it tries.
- **Settings:** `settings=` takes a second form, without documents. People who
  manage the workspace fill it in once, and each run reads it as `job.settings`.
- **Recipes:** anyone can save a filled-in form under a name and run it again on
  another document. You write nothing for this.
- **Where:** `devices=("desktop",)` hides a tool on phones and tablets. The
  default is every device.
- **Checked again on the server:** every value against the schema, and a picked
  document must be in this workspace and of an accepted type.
- **Recent runs:** everyone in the workspace sees who ran what and how it went.
  The person who started a run watches it live and can stop it.
- **Words:** the menu is in every language Syntext speaks. Your tool's title,
  description and field names come from you; add `translations` keyed by
  language code (`fr`, `es`, `zh`, ...), or they show as written.

The same tools answer at `GET /api/v1/workspaces/<id>/tools`,
`POST /api/v1/workspaces/<id>/tools/<addon>/<name>/runs` (the filled-in form as
JSON) and `GET /api/v1/workspaces/<id>/tool-runs`, for your own pages or
scripts.

### Events

```python
@addon.on_document_ready("hello")
async def offer(ctx: addon.Context, document: dict):
    ...  # document: id, name, workspace_id, type

@addon.on_document_deleted("hello")
async def tidy(ctx: addon.Context, document: dict):
    ...
```

An event runs as the person who added or deleted the document, with their
permissions. It has 30 seconds; real work starts a job. A failing handler is
logged and never breaks the upload or the delete.

### Works on every device

People use Syntext from a phone, a computer and the installed app, sometimes all
in one day. The app tells the server which, on every request, and the toolbox
hands it to you as `ctx.device`. Shorten what you show on a phone, and if a tool
cannot work on one, say so instead of showing something broken. Every add-on
Osas Inc sells works on a phone or says clearly that it does not.

### A section on the home page

Declare a script and a stylesheet. The home page loads them, from your own
server only, and gives the script an empty `<div id="home-addons">` to fill.

```python
import os
from api import addon

HOME_ASSETS = [{"script": "/addons/hello/static/home.js",
                "style": "/addons/hello/static/home.css"}]

def register(app):
    addon.static(app, "hello", os.path.join(os.path.dirname(__file__), "static"))
```

The page's security rules allow scripts from your own server only, so bundle
what you need. Write text with `textContent`, never `innerHTML`, so nothing a
visitor typed can run as code. The app is a single-page app: the slot can be
drawn again after someone navigates away and back, so fill it whenever it
appears empty.

### Your own tables

Settings cover most needs. For more, declare your own tables, named
`addon_<name>_...`, and Syntext creates them when it starts:

```python
from sqlalchemy import Column, Integer, MetaData, String, Table
from api import addon

metadata = MetaData()
notes = Table("addon_hello_notes", metadata,
              Column("id", Integer, primary_key=True),
              Column("text", String, nullable=False))

def register(app):
    addon.database.create_tables(app, "hello", metadata)

async def add_note(text):
    async with addon.database.engine().begin() as conn:
        await conn.execute(notes.insert().values(text=text))
```

A table without the prefix is refused. Syntext never migrates your tables: if
you change one, change it yourself. Backups include them. Read Syntext's own
data through `documents`, `search` and `settings`, which check permission; use
the engine for your own tables only.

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

## Add-on contract, version 1

Approved 2026-12-11, and being built in steps. Version 1 is for trusted add-ons
only.

- **The label.** Done: see [The label](#the-label).
- **The toolbox.** Done: see [The toolbox](#the-toolbox).
- **Tools, defined by JSON Schema.** Done: see
  [A tool in the Tools menu](#a-tool-in-the-tools-menu). Offering a tool over
  MCP comes with connectable tools, below.
- **Jobs and events.** Done: see [Long work in the background](#long-work-in-the-background)
  and [Events](#events).
- **Pages and home sections,** through a documented frontend API.
- **Readers.** An add-on registers a reader for a file extension.
- **Outside software, declared.** An add-on lists software it needs and how to
  install it. Syntext does not start containers for add-ons in version 1.
- **Connectable tools,** after the permission model: a tool can be offered to
  connected AI assistants, off by default, turned on one at a time.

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

**Planned, with tools and jobs.** A tool on a recording:

1. Reads the transcript with timings, through the helpers.
2. Asks the model for strong short moments.
3. Lets a person pick, trim and edit the caption words.
4. Makes the clip from the audio, the words and an image, with video software
   the add-on declares and you install on the server.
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

1. Trusted code only. Never describe an add-on as sandboxed.
2. A label (`addon.json`) that says which contract it was built for.
3. Uses only the toolbox (`from api import addon`).
4. Same permissions as Syntext. Read through the toolbox, which checks every
   call. Never read another workspace's data.
5. Its own tables, prefixed `addon_<name>_`. No Syntext migrations.
6. Fails alone. Never take the app down; show errors in your own part of the
   page.
7. Results are ordinary documents. Save what a tool makes as a file or draft, so
   people can search, cite and delete it.
8. No secrets in code or in the browser. Read keys from the environment on the
   server.
9. Write for people: plain words, and say if your add-on is English only.
10. Measure what you claim on real data before you call it done.

## Contributing

Build an add-on when the feature is yours: your format, your workflow, your
brand. Send a change to Syntext when it would help everyone, like a common file
format or a fix. Open an issue first for anything large, so we can agree on the
shape before you build it.

Syntext is Apache-2.0. Your add-ons are yours, under the license you choose.
