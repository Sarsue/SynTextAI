# Building on Syntext

Syntext is where a company keeps its documents and asks them questions, on its
own server and in its own language. This guide is for people who want it to do
more: a clinic that reads its own file format, a studio that cuts clips from
recordings, a finance team that tidies expenses for the accountant.

You do not need to fork Syntext. You write a plug-in.

Each part of this guide says whether it works **today** or is **planned**.
Planned parts may change before they ship.

## Three words

| Word | What it is | Example |
| --- | --- | --- |
| **Tool** | Does one thing. A form, the work, a result. | Tidy a spreadsheet |
| **Page** | A screen of your own, when a form is not enough. | A timeline for cutting clips |
| **Plug-in** | The folder that brings them. One plug-in can hold many tools and pages. | Your company's plug-in |

Start with a tool. Syntext draws its form and its result, so you write only the
work. Add a page when people need to see, pick or drag something first. Both can
call the same code.

In code and in the logs a plug-in is called an add-on: the folder is `addons`,
the label is `addon.json` and the import is `from api import addon`. It is the
same thing.

## Your first plug-in

The starter has a tool, **Find every mention**, and a page with a quick tool
behind it. It asks no AI model, so it runs on any install. From the folder where
Syntext runs:

```bash
mkdir -p addons
docker compose -f docker-compose.selfhost.yml cp app:/app/api/examples/starter ./addons/my_plugin
```

1. Open `addons/my_plugin/addon.json` and change `"name"` to `"my_plugin"`. It
   must match the folder. Use small letters, numbers and underscores.
2. Restart both parts. The app shows your tool, the worker runs it:

   ```bash
   docker compose -f docker-compose.selfhost.yml restart app worker
   ```

3. Open a workspace. **Find every mention** is in the Tools list. Run it on a
   document, then follow **Look in every document** to your page. The page is in
   the list too, as **Mentions everywhere**.

Now make it yours. Everything is in three places:

| File | What to change |
| --- | --- |
| `__init__.py` | `find` is the work. `@addon.tool` is the form and the words people read. `addon.page` puts your screen in the list. |
| `static/page.html`, `page.js`, `page.css` | Your screen. |
| `tests/test_starter.py` | Its tests. Rename `starter` to your folder's name. |

Restart after each change. If your tool does not appear, see
[When it breaks](#when-it-breaks).

## What you can add

| You want to | Today | Planned |
| --- | --- | --- |
| Add a job people run on their documents | [A tool](#tools) | Tools offered to connected AI assistants |
| Add your own screen | [A page](#pages), shown inside the app | A row in Settings |
| Add something to the homepage | [A homepage section](#a-section-on-the-homepage) | |
| React when a document arrives | [Events](#events) | |
| Read a new file format | Change `api/ingestion` in your own copy | A plug-in registers a reader |
| Use your own AI models | Settings in `.env`, any OpenAI-compatible server | |
| Call Syntext from your own software or AI assistant | [API keys and MCP](#calling-syntext-from-outside) | |
| Use software the server does not have | Listed in the label; you install it | |

## Plug-ins

A plug-in is a Python package in your install's `addons` folder. Syntext loads it
when it starts (`api/core/addons.py`).

### Trust first

A plug-in is Python that runs inside the Syntext app, with the app's full
rights: the database, the files, the settings and every user's session. Nothing
contains it. Install only plug-ins you wrote or trust as much as Syntext itself.
The same goes for a plug-in's scripts in the browser: served from Syntext's own
address, they can read anything the app can.

Syntext has no plug-in sandbox and no plug-in store. Plug-ins that run apart
from the app, with their own narrow permissions, may come later. Until then,
treat every plug-in as part of your install.

### The folder

```
syntext/
  docker-compose.selfhost.yml
  addons/                 <- your plug-ins, mounted read only at /app/addons
    my_addon/
      addon.json          <- its label: name, version, contract
      __init__.py         <- register(app), and HOME_ASSETS if it has a home section
      static/
        home.js
        home.css
```

The folder is ignored by git, so your plug-ins never mix with Syntext's code. Keep
each plug-in in its own repository and clone it here.

### The label

Every plug-in has an `addon.json` beside its `__init__.py`. Syntext reads it
before running any of the plug-in's code.

```json
{
  "name": "hello",
  "version": "1.0.0",
  "contract": 1,
  "description": "Says hello to whoever is signed in.",
  "requires": []
}
```

- `name` is the plug-in's folder name.
- `version` is your plug-in's version, like `1.0.0`.
- `contract` is the plug-in contract you built it for. This Syntext supports
  contract 1.
- `description` is one plain line.
- `requires`, optional, lists software the server must have, such as `ffmpeg`.
  Syntext does not install it. Your install steps say how.

With no label, a broken label, or a contract this Syntext does not support, the
plug-in is refused and none of its code runs. The log says why:

```
Add-on hello refused: it was built for add-on contract 2; this Syntext supports 1
```

## Tools

A tool is a job with a title and a form. Syntext draws the form, checks it, runs
the job, shows its progress and draws the result.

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

Anything else is refused when the plug-in loads, with the reason in the log, so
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
- **History:** a run also appears in that person's own History, with your tool's
  name, and opens back in your tool. You write nothing for this. Its title is
  what the run made, or the document it read, or the first text in the form.
- **Words:** the menu is in every language Syntext speaks. Your tool's title,
  description and field names come from you; add `translations` keyed by
  language code (`fr`, `es`, `zh`, ...), or they show as written.

The same tools answer at `GET /api/v1/workspaces/<id>/tools`,
`POST /api/v1/workspaces/<id>/tools/<addon>/<name>/runs` (the filled-in form as
JSON; a job answers with a `job_id`, a quick tool with its `answer`) and `GET /api/v1/workspaces/<id>/tool-runs`, for your own pages or
scripts. `GET /api/v1/workspaces/<id>/history` is the signed-in person's own
chats, searches and runs.

### Tools that answer straight away

A tool is a job, so it waits its turn, shows progress and can be stopped. A
lookup needs none of that. Add `quick=True` and it answers in the same moment:

```python
@addon.tool("hello", "suppliers", title="Find a supplier",
            form={"type": "object", "required": ["name"],
                  "properties": {"name": {"type": "string", "title": "Name", "minLength": 2}}},
            quick=True, listed=False)
async def suppliers(lookup: addon.Lookup, inputs: dict):
    found = await addon.documents.in_workspace(lookup, lookup.workspace_id)
    return [d["name"] for d in found if inputs["name"].lower() in d["name"].lower()]
```

What the function returns goes to the page that asked, as `answer`. To show
something on the screen from the tool's own form, call `results.save_text`, as in
a job. The form, the permission checks and the settings are the same.

| | A job | A quick tool |
| --- | --- | --- |
| Time | 10 minutes, 60 at most | 10 seconds, 30 at most |
| Progress and stop | Yes | No |
| Recent runs and History | Yes | Nothing is kept |
| The AI model | Yes | No |
| Saves a document | Yes | No |
| Who may run it, unless you say | People who may add documents | Everyone who can read the workspace |

A quick tool runs inside the app, beside everyone else's requests. Keep it to
reading and looking up. If it calculates for more than a moment, make it a job:
remove `quick=True`, and say who may run it and what it produces.

### What a tool can hand back

| `produces` | Call | People get |
| --- | --- | --- |
| `"text"` | `results.save_text` | An answer on the screen, with links to the pages it came from |
| `"draft"` | `results.save_draft` | A document to check, then add to the knowledge base |
| `"file"` | `results.save_file`, `results.save_table` | A new file in the workspace, read and searched like an upload |
| `"nothing"` | | The tool does something elsewhere |

### Built-in tools to copy

Syntext's own tools use the same toolbox you do, and a test fails if one ever
imports anything else. They are in `api/builtin/`:

- `summarize.py` is the shortest. It answers on the screen and asks no AI model.
- `write.py` searches, asks the model for a long document and saves a draft with
  its sources. It refuses plainly when the documents do not cover the request.
- `tidy.py` reads a spreadsheet and saves a new one, asking the model in batches
  with progress between them. Rules that must hold whatever the model says are
  plain code, with tests.
- `chat.py` asks a question the way Chat does, so a recipe or another tool can.

### Long work in the background

Every tool is a job, unless it is quick. Use `@addon.job` by itself when your own page starts
the work. Anything that takes more than a few seconds runs as a job on the worker, the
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
- **Its own lane** on the worker, one plug-in job at a time by default
  (`ADDON_CONCURRENCY`). Uploads and answers never wait behind plug-in jobs.
- **At most five** waiting or running jobs per person.

The worker shares memory with document reading. Text work fits well; heavy
video work does not belong there.

## Pages

A page is your own HTML, script and style, shown inside the app. It is in the
Tools list beside the tools, and it knows the workspace, the language, and
whether the app is light or dark. Build it with plain files or any framework
that compiles to them.

```python
addon.page("hello", "review", title="Review expenses", file="review.html",
           needs=addon.READ, translations={"fr": {"title": "Vérifier les dépenses"}})

def register(app):
    addon.static(app, "hello", os.path.join(os.path.dirname(__file__), "static"))
```

`file` is in your `static` folder. `needs` and `devices` work as they do for a
tool: people who may not open the page never see it.

### The browser helper

Two lines in your page:

```html
<script src="/theme.js"></script>
<script src="/addon.js"></script>
```

The first makes the page light or dark like the app. The second gives your script
`syntext`:

```js
const run = await syntext.tools.run('sort', { sheet: 12 }, (now) => {
    status.textContent = now.progress?.message || 'Waiting';
});
```

| Call | What it does |
| --- | --- |
| `syntext.workspace`, `syntext.language` | The workspace the person is in, and the language of their menus |
| `syntext.tools.run(name, inputs, onChange)` | Runs a tool and waits. Gives the finished run, with its `text` and `outputs`. `"sort"` is your own tool, `"other.sort"` another plug-in's |
| `syntext.tools.start`, `watch`, `get`, `stop` | The same, one step at a time, for a job |
| `(await syntext.tools.run(name, inputs)).answer` | What a [quick tool](#tools-that-answer-straight-away) returned |
| `syntext.documents()` | The workspace's documents, newest first |
| `syntext.search(words)` | The pages that match, best first |
| `syntext.documentLink(id, page)` | A link to a document, at a page |
| `syntext.get(path, query)`, `syntext.post(path, body)` | Your own addresses, from `addon.router` |

When Syntext refuses, the call fails with an `error.message` you can show to the
person as it is.

- **Use a tool for the work.** The page runs it, the form runs it, and the
  permission checks, progress and history come with it. For a lookup, such as
  results while someone types, use a quick tool. Write your own address only for
  what neither fits, like receiving a file. `listed=False` keeps a tool out of the list when only your page runs it.
- **Links.** A tool's result can link to your page, with anything it needs in the
  address, as the starter does. It opens inside the app. Other links in your page
  open in a new tab.
- **Permission is checked on the server,** on every call. The helper saves you
  typing; it does not limit what your page can do.
- **Scripts in files.** The security rules run scripts from your own server only:
  no inline scripts, no CDN. Bundle what you need.
- **`textContent`, never `innerHTML`,** for anything from a document or a person.
- **Only your declared pages can be shown in a frame,** and only by Syntext
  itself. Every other address refuses.

Which screen to write?

| People need to | Build |
| --- | --- |
| Fill in a form and get a result | A tool. Syntext draws both |
| Look at something, then choose | A page that runs a tool |
| Do the same thing every month | A tool. They save it as a recipe |

### A section on the homepage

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

### Works on every device

People use Syntext from a phone, a computer and the installed app, sometimes all
in one day. The app tells the server which, on every request, and the toolbox
hands it to you as `ctx.device`. Shorten what you show on a phone, and if a tool
cannot work on one, say so instead of showing something broken. Every plug-in
Osas Inc sells works on a phone or says clearly that it does not.

## The toolbox

A plug-in uses one part of Syntext and nothing else: the toolbox.

```python
from api import addon
```

Everything behind it can change between releases. The toolbox can gain things, but
nothing in it breaks without a new contract number. Your label says which one you
built for.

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
| `addon.tool(quick=True)`, `addon.Lookup` | A tool that answers straight away, and what it runs with. |
| `addon.page` | Your own screen, in the Tools list and shown inside the app. |
| `addon.job`, `addon.jobs` | Background work on the worker: declare a job, then `start`, `get` and `stop` it. |
| `addon.on_document_ready`, `addon.on_document_deleted` | Run something when a document finishes reading or is deleted. |
| `addon.READ`, `UPLOAD`, `DELETE`, `EDIT_WORKSPACE` | What a person may do in a workspace. |

**Every helper checks permission itself, every time.** Pass it the `Context` and
the workspace or document. It answers only if that person may, right now. A
document in a workspace they cannot open is "not found", so nobody can learn
which documents exist elsewhere. Someone removed from a workspace is refused on
the very next call.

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

## Testing it

Test against a copy of Syntext you develop on, never the install your company
uses: the tests make and delete people and workspaces in its database. With your
plug-in in that copy's `addons` folder:

```bash
docker compose -f docker-compose.selfhost.yml exec -e SYNTEXT_ADDONS_DIR=/app/addons app python -m pytest /app/addons/my_plugin/tests -p api.tests.conftest --rootdir /app -p no:cacheprovider -o asyncio_mode=auto -o asyncio_default_test_loop_scope=session -o asyncio_default_fixture_loop_scope=session
```

Import `api.app` at the top of your test file, so the plug-ins load before your
tests import them. The fixtures `client`, `store` and `tenant` give you the real
app, its database and a company with an owner. The starter's tests are the
example to copy.

### When it breaks

A plug-in that fails to load is logged and skipped, and the rest of Syntext keeps
running. Look in the log:

```bash
docker compose -f docker-compose.selfhost.yml logs app worker | grep -i add-on
```

| The log says | It means |
| --- | --- |
| `Add-on loaded: my_plugin 1.0.0` | It works. Check the person may run the tool, and the device is allowed |
| `Add-on my_plugin refused: ...` | The label is wrong. The rest of the line says how |
| `Add-on my_plugin failed to load` | Your code raised an error. It follows in the log |
| No line about your plug-in | The folder is not in `addons`, or has no `__init__.py` |

A tool that shows in the list but never starts usually means the worker was not
restarted.

## Rules every plug-in follows

1. Trusted code only. Never describe a plug-in as sandboxed.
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
9. Write for people: plain words, and say if your plug-in is English only.
10. Measure what you claim on real data before you call it done.

## Sharing and selling yours

Syntext is Apache-2.0. Your plug-ins are yours, under the license you choose.
Give them away, sell them, or keep them for one customer.

Keep each in its own repository. People install it by cloning it into `addons`
and restarting. There is no plug-in directory yet. In your README, say what it
does in one line, which contract it needs, what software it requires, what it
sends outside the install, and which languages it speaks.

Build a plug-in when the feature is yours: your format, your workflow, your
brand. Send a change to Syntext when it would help everyone, like a common file
format or a fix. Open an issue first for anything large, so we can agree on the
shape before you build it.

If the toolbox is missing something you need, open an issue that says what you
are building. That is how the toolbox grows.

## Outside a plug-in

### How Syntext is put together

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

### Your own AI models

Syntext talks to any server that speaks the OpenAI API: a provider, or your own
vLLM, Ollama or LM Studio. Set the addresses and model names in `.env`. See
**Configuration** in the [README](../README.md#configuration).

Changing the answering model is a settings change. Changing the embedding model
means uploading your documents again, because stored vectors belong to the model
that made them.

### Calling Syntext from outside

**Today.**

- **API keys.** An owner or admin creates a key for a workspace in Settings. A
  key can never do more than the person who made it, and it stops working when
  it is revoked or that person loses access.
- **MCP.** Claude and other AI assistants can connect to Syntext and search your
  documents. Three tools, all read only: search the knowledge base, read a page
  in full, and list drafts. Every answer carries its citation.

## What is done and what is next

The plug-in contract is version 1, approved 2026-12-11, for trusted plug-ins
only. The toolbox may gain things within a contract. Anything that would break a
plug-in comes with a new contract number.

**Done:** the label, the toolbox, tools, quick tools, jobs, events, pages inside the app with
a browser helper, homepage sections.

**Planned, in this order:**

1. **Readers.** A plug-in registers a reader for a file extension.
2. **Plug-ins that run apart from the app,** with only the permissions the owner
   approves. Until then, trust is the only protection.
3. **Tools for connected AI assistants,** off by default, turned on one at a time.

## Two plug-ins we want to make possible

### A clinic's own file format

A clinic wants Syntext to read its exported visit notes, saved as `.visit` files.

**Planned, with readers.** The plug-in registers a reader for `visit`. A reader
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

A tool and a page on a recording:

1. Reads the transcript with timings, through the helpers.
2. Asks the model for strong short moments.
3. Lets a person pick, trim and edit the caption words.
4. Makes the clip from the audio, the words and an image, with video software
   the plug-in declares and you install on the server.
5. Saves each clip into the workspace.

Today Syntext keeps a recording's transcript in one-minute passages. Exact clips
need the timing of each sentence. The speech step already works it out, but
Syntext throws it away today. Keeping it comes first.
