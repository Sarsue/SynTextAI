# Building on Syntext

Add what your company needs without forking Syntext. You write a plug-in: a
folder of Python that adds a **tool**, a **page** of your own, or both. Syntext
gives it the documents, search, the AI model, permissions and background work.
The plug-in brings the business logic.

## Getting started

Copy the starter that comes with Syntext. It works as it is and uses no AI
model. Run this in the folder Syntext runs from. If you used the download, that
is `Syntext` in your home folder.

```bash
mkdir -p addons
docker compose -f docker-compose.selfhost.yml cp app:/app/api/examples/starter ./addons/
docker compose -f docker-compose.selfhost.yml restart app worker
```

Give it a minute, then open a workspace. **Find every mention** is in the Tools
list. Run it on a document, and follow **Look in every document** in the result
to the starter's page.

On Linux, if the copy is refused, Docker owns the folder. Run
`sudo chown "$USER" addons` and copy again. For anything else, see
[When it breaks](#when-it-breaks).

To make it yours:

1. **Name it.** Rename the folder, and change `"name"` in `addon.json` to match.
   Use small letters, numbers and underscores.
2. **Change the work.** It is one function, `find`, in `__init__.py`. Below it,
   `@addon.tool` holds the form and the words people read.
3. **Change the page,** in `static/`. Many plug-ins need none: Syntext draws a
   tool's form and its result for you.
4. **Restart** `app` and `worker` after each change, as above.

### Trust first

A plug-in is Python that runs inside the Syntext app, with the app's full
rights: the database, the files, the settings and every user's session. Nothing
contains it. Install only plug-ins you wrote or trust as much as Syntext itself.
The same goes for a plug-in's scripts in the browser: served from Syntext's own
address, they can read anything the app can.

Syntext has no plug-in sandbox and no plug-in store. Until plug-ins can run
apart from the app with their own narrow permissions, treat every plug-in as
part of your install.

### The folder and the label

```
syntext/
  docker-compose.selfhost.yml
  addons/                 <- your plug-ins, mounted read only at /app/addons
    my_addon/
      addon.json          <- its label
      __init__.py         <- its tools and pages, and register(app)
      static/             <- its page's files, if it has a page
```

The folder is ignored by git, so your plug-ins never mix with Syntext's code. Keep
each plug-in in its own repository and clone it here.

Syntext reads `addon.json` before running any of the plug-in's code:

```json
{
  "name": "hello",
  "version": "1.0.0",
  "contract": 2,
  "description": "Says hello to whoever is signed in.",
  "requires": []
}
```

- `name` is the folder's name.
- `version` is your plug-in's version, like `1.0.0`.
- `contract` is the plug-in contract you built it for: `2`. Plug-ins built for
  contract 1 still load.
- `description` is one plain line.
- `requires`, optional, lists software the server must have, such as `ffmpeg`.
  Syntext does not install it. Your install steps say how.

With no label, a broken label, or a contract this Syntext does not support, the
plug-in is refused and none of its code runs. The log says why.

## Tools

A tool is a function with a title and a form. Syntext draws the form, checks
what people fill in, runs the function in the background, shows its progress,
and draws the result.

```python
from api import addon

@addon.tool("hello", "sort",
            title="Sort expenses",
            description="Suggests a category for each line, for your accountant.",
            form={"type": "object",
                  "properties": {
                      "sheet": {"type": "integer", "format": "document",
                                "title": "Spreadsheet", "accept": [".xlsx", ".csv"]}},
                  "required": ["sheet"]},
            needs="upload", produces="file")
async def sort(job: addon.Job, inputs: dict):
    pages = await addon.documents.pages(job, inputs["sheet"])
    out = []
    for n, page in enumerate(pages, 1):
        await job.progress(n, len(pages), f"Sorting page {n} of {len(pages)}")
        out.append(await addon.models.ask(job, f"Categorise:\n{page['text']}"))
    await addon.results.save_file(job, job.workspace_id, filename="sorted.md",
                                  data="\n\n".join(out).encode())
```

`job` says who runs it and where: `job.user_id`, `job.workspace_id`,
`job.language`, `job.device`, `job.settings`. Every call in the toolbox takes it.

### The form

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
a form never breaks in front of someone. The server checks every value against
the schema again, and a picked document must be in this workspace and of an
accepted type.

### What a tool can say about itself

| Option | What it does |
| --- | --- |
| `needs` | What a person must be allowed in the workspace: `"read"`, `"upload"`, `"delete"` or `"edit"`. Others never see the tool. |
| `produces` | What it hands back: `"text"`, `"draft"`, `"file"` or `"nothing"`. See below. |
| `uses_model=False` | A promise it never asks the AI model, so it costs nothing to run. `addon.models` and `addon.answers` refuse if it tries. |
| `settings=` | A second form, without documents. People who manage the workspace fill it in once; each run reads it as `job.settings`. |
| `group=` | Where people find it: `"ask"`, `"change"` or `"create"`. Without it, a tool that picks a document is under Change, and any other is under Create. In Change a person picks the file first and sees only the tools whose first document field accepts that type. |
| `devices=("desktop",)` | Hides it on phones and tablets. The default is every device. |
| `listed=False` | Keeps it out of the menu, when only your own page starts it. |
| `time_limit=` | Seconds it may run. 600 by default, 3600 at most. |
| `translations=` | Its title, description and field names in other languages, keyed by code: `{"fr": {"title": ...}}`. Without them they show as written. |

People can save a filled-in form as a recipe and run it again next month. Runs
show in the workspace's recent runs and in the person's own History. You write
nothing for any of this.

### What a tool hands back

| `produces` | Call | People get |
| --- | --- | --- |
| `"text"` | `results.save_text` | An answer on the screen, with links to the pages it came from. `private=True` shows it only to the person who ran it. |
| `"draft"` | `results.save_draft` | A document to check, then add to the knowledge base |
| `"file"` | `results.save_file`, `results.save_table` | A new file in the workspace, read and searched like an upload |
| `"nothing"` | | The tool does something elsewhere |

### How a run behaves

Every tool runs on the worker, the part of Syntext that reads uploads, so it
never slows the app. A short one is done before anyone notices. A long one shows
its progress, and people can stop it. You write both the same way.

- **Starting** gives a run id at once. People watch it in the app; your page
  follows it with the browser helper; your code with `addon.jobs.get`.
- **Progress** comes from `job.progress(done, total, message)`.
- **Stop** takes effect at the next `progress` or `job.check_stopped()`, which
  raise `addon.Stopped`. Let it pass up; to tidy something first, catch it and
  raise it again. Anything the run saved is removed.
- **Permission is checked when the run starts,** and again on every read and
  save. Someone removed from the workspace is refused at the next call.
- **Failure** ends the run with a plain message people see; the details go to
  the log. A passing problem (the model or storage was down) is retried once. A
  refusal or a bug is never retried.
- **A restarted worker** runs it again from the start. What the first attempt
  saved through `addon.results` is removed first, so there is never a second
  copy.
- **Limits:** one plug-in run at a time on the worker by default
  (`ADDON_CONCURRENCY`), and at most five waiting or running per person. Uploads
  and answers never wait behind plug-in tools.

To start a tool from code, call
`addon.tools.run(ctx, workspace_id, "hello", "sort", {"sheet": 7})`. It returns
the run id. Follow it with `addon.jobs.get(ctx, id)` and stop it with
`addon.jobs.stop(ctx, id)`.

The worker shares memory with document reading. Text work fits well; heavy video
work does not belong there. `addon.media.look` and `addon.media.make` read and write
video in a program of their own.

### Built-in tools to copy

Syntext's own tools use the same toolbox you do, and a test fails if one ever
imports anything else. They are in `api/builtin/`:

- `summarize.py` is the shortest. It answers on the screen and asks no AI model.
- `write.py` searches, asks the model for a long document and saves a draft with
  its sources. It refuses plainly when the documents do not cover the request.
- `tidy.py` reads a spreadsheet and saves a new one, asking the model in batches
  with progress between them. Rules that must hold whatever the model says are
  plain code, with tests.
- `translate.py` works on many pages at once, waits out a busy AI service and
  checks what the model wrote with plain code.
- `chat.py` asks a question the way Chat does, so a recipe or another tool can.

## Pages

A page is your own HTML, script and style, shown inside the app beside the tools.
It knows the workspace, the language, and whether the app is light or dark.
Build it with plain files or any framework that compiles to them.

```python
import os
from api import addon

addon.page("hello", "review", title="Review expenses", file="review.html", needs="read")

def register(app):
    addon.static(app, "hello", os.path.join(os.path.dirname(__file__), "static"))
```

`file` is in your `static` folder. `needs`, `devices` and `translations` work as
they do for a tool. It is listed under Create unless you give another `group`.

### The browser helper

Two lines in your page:

```html
<script src="/theme.js"></script>
<script src="/addon.js"></script>
```

The first makes the page light or dark like the app. The second gives your
script `syntext`:

```js
const run = await syntext.tools.run('sort', { sheet: 12 }, (now) => {
    status.textContent = now.progress?.message || 'Waiting';
});
```

| Call | What it does |
| --- | --- |
| `syntext.workspace`, `syntext.language` | The workspace the person is in, and the language of their menus |
| `syntext.tools.run(name, inputs, onChange)` | Runs a tool and waits. Gives the finished run, with its `text` and `outputs`. `"sort"` is your own tool, `"other.sort"` another plug-in's |
| `syntext.tools.start`, `watch`, `get`, `stop` | The same, one step at a time |
| `syntext.documents()` | The workspace's documents, newest first |
| `syntext.search(words)` | The pages that match, best first |
| `syntext.documentLink(id, page)` | A link to a document, at a page |
| `syntext.get(path, query)`, `syntext.post(path, body)` | Your own addresses, from `addon.router` |

When Syntext refuses, the call fails with an `error.message` you can show as it
is.

- **Use a tool for the work.** The page runs it, and the permission checks,
  progress and history come with it. Write your own address with
  `addon.router` only for what a tool does not fit, like looking something up
  while someone types. Those addresses are for signed-in people only.
- **Permission is checked on the server,** on every call. The helper saves you
  typing; it does not limit what your page can do.
- **Scripts in files.** The security rules run scripts from your own server
  only: no inline scripts, no CDN. Bundle what you need.
- **`textContent`, never `innerHTML`,** for anything from a document or a person.
- **Phones.** `ctx.device` says what the person is holding. Shorten what you
  show on a phone, and if something cannot work there, say so.

A plug-in can also put a section on the home page: list
`HOME_ASSETS = [{"script": "/addons/hello/static/home.js", "style": "/addons/hello/static/home.css"}]`
in `__init__.py`, and the script fills the empty `<div id="home-addons">`. The
same script rules apply.

## The toolbox

A plug-in uses one part of Syntext: `from api import addon`. Everything behind
it can change between releases. Nothing in it breaks without a new contract
number.

| Helper | What it does |
| --- | --- |
| `addon.tool`, `addon.page` | Declare a tool or a page, as above. |
| `addon.Job`, `addon.Stopped` | What a run gets, and what stop raises. |
| `addon.tools.run`, `addon.jobs.get`, `addon.jobs.stop` | Start, follow and stop a run from code. |
| `addon.router(name)` | Your own web addresses, under `/addons/<name>/api`, for signed-in people only. |
| `addon.signed_in`, `addon.Context` | The person calling a route: `user_id`, `language`, `device`, and `can(needs, workspace)` / `require(needs, workspace)`. |
| `addon.static` | Serve your scripts, styles and pictures at `/addons/<name>/static`. |
| `addon.documents` | `in_workspace`, `get`, `pages`, `transcript` (with timings, in seconds), `original` (the file as uploaded), `pictures` (a PDF's diagrams and photos, as PNG) and `table` (a spreadsheet's sheets as headers and rows). |
| `addon.search.search` | Search a workspace. Passages come back with their source and place: "page 3", "sheet 2", "at 12:00". |
| `addon.answers.ask` | Ask the documents a question the way Chat does: the answer and its sources. |
| `addon.models.ask` | Ask the install's own AI model. `max_tokens` up to 8000 for long writing; `effort` for how much a reasoning model thinks first. `task="translation"` uses the model the install translates with. |
| `addon.models.look` | Ask about pictures: `await look(job, "Is the door open?", [jpeg, ...])`, up to 12, seen in order. Needs an AI model that sees (`MODEL_VISION_ID`; `can_look()` says whether there is one). Pictures are sent as they are: privacy settings only hide words. |
| `addon.checks.until_right` | Deliver what was asked for. `await until_right(make, check, again=2)`: `make(wrong)` makes one, `check(made)` lists what is wrong with it, and it is made again until nothing is. Gives the best one as `.made`, and what is still `.wrong` with it, which your tool must show. |
| `addon.translation.Translator` | `into = Translator(job, "Français", words=[])`. `await into.text(text)` translates words or Markdown and says in `lost` which numbers, codes or units went missing. `await into.picture(png)` does it to the words in a picture and leaves the drawing alone. `await into.spoken([Spoken(text, speaker, voice, room)])` translates what people say, each line with the ones before it in mind and about as long as there is time for. |
| `addon.media` | `listen` (who says what, and when), `say` (a voice, for the languages in `voices()`), `write_voice`, `look` (the pictures of a video that hold still long enough to read), `translate_screen` (the words on them) and `make` (a new video from one: pictures laid over it, a new voice). A voice must be announced as a machine's: `NOTE` has the words. |
| `addon.template` | `read` finds the blanks in a Word template (`number`, `kind`, `label`, `options`, `columns`); `fill` writes in them and keeps the template's look; `entry` writes one in a draft a person can correct. Save the template with the draft as `files={addon.template.KEPT: found.file}` and Word downloads it filled in. |
| `addon.subtitles` | `cut` sentences into subtitles people can read in time, `srt` and `vtt` for files, `picture` to lay one over a video. |
| `addon.conversations.recent` | The last messages of a chat in the workspace, oldest first. |
| `addon.results` | `save_text`, `save_draft`, `save_file`, `save_table`, `read_draft`, `change_draft`. A draft can hold pictures, a video, sound and downloads (`files=`). Drafts and files count against the plan's document limit. |
| `addon.settings` | `get` and `put`, per install or per workspace. JSON values, up to 64 KB. Not for secrets: read keys from the server's environment. |
| `addon.CONTRACT` | The contract this toolbox keeps: `2`. |

**Every helper checks permission itself, every time.** Pass it the context and
the workspace or document. It answers only if that person may, right now. A
document in a workspace they cannot open is "not found", so nobody learns which
documents exist elsewhere.

Contract 2 is contract 1 made smaller. Permissions became words (`"read"`
instead of `addon.READ`), and document events, plug-in tables and public
addresses were taken out, unused. If your plug-in needs one of them, open an
issue that says what you are building.

## Testing and sharing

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
running.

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

### Rules every plug-in follows

1. Trusted code only. Never describe a plug-in as sandboxed.
2. A label that says which contract it was built for.
3. Uses only the toolbox (`from api import addon`).
4. Reads through the toolbox, which checks every call. Never reads another
   workspace's data.
5. Fails alone. Never takes the app down.
6. Results are ordinary documents, so people can search, cite and delete them.
7. No secrets in code or in the browser.
8. Plain words for people, and says if it speaks only English.

### Sharing and selling

Syntext is Apache-2.0. Your plug-ins are yours, under the license you choose.
Give them away, sell them, or keep them for one customer. People install one by
cloning it into `addons` and restarting. In its README, say what it does in one
line, which contract it needs, what software it requires, what it sends outside
the install, and which languages it speaks.

Build a plug-in when the feature is yours: your format, your workflow, your
brand. Send a change to Syntext when it would help everyone, like a common file
format or a fix. Open an issue first for anything large.

### Calling Syntext from outside

Your own software can use Syntext without a plug-in. An owner or admin creates
an API key for a workspace in Settings; a key never does more than the person
who made it, and stops when it is revoked or they lose access. AI assistants
such as Claude connect through MCP to search the documents, read a page and
list drafts, read only. How Syntext is built, and how to use your own AI models,
is in the [README](../README.md).
