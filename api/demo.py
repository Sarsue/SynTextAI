"""The homepage demo: a visitor adds one file or link and sees its summary.

Step 7 part 2 (Osas, 2026-12-12): "they can just get summaries and see how good
our ingestion is, that is the real sales for the product". It is the same
reading customers get (Docling, the spreadsheet reader, the speech service, the
link reader) and the same Summarize, with no account made.

THE SUMMARY (Osas, 2026-12-18: picked sentences "isn't a good summary"). The
reader picks the key sentences with their pages, as before, and hands back the
text it read. The worker, which has the model keys, asks the install's chat
model for a short summary of that text, in the language detected in it, shown above the
key sentences. If the model gives nothing, the key sentences are shown alone.
The slots below cap how many summaries strangers can cost per five minutes.

OFF BY DEFAULT. A company's own install must never take files from strangers,
so an admin turns it on in Settings > Homepage demo.

WHERE THINGS ARE KEPT. The queue and the results are in Redis and expire after
an hour. The file sits under demo/ in storage only until it is read. The
one thing that reaches Postgres is the list of the last public links, in
addon_settings. A visitor's file is never in that list.

LIMITS. Slots in Redis, each held for five minutes: so many of each kind across
all visitors, which caps what the demo can ever cost whoever is asking, and so
many for one visitor. The kind's slot is given back when the file is unreadable.

THE READER is its own process (`python -m api.demo`), started by the worker
(workers/worker.py) and kept warm between visitors:
  - a file built to crash or hang a parser takes down the reader, not the
    worker that customers' answers and uploads run in;
  - it starts without the install's keys and database password, so it cannot
    ask a paid model and a hostile file finds nothing worth taking;
  - customers come first: it is stopped the moment an upload starts, and the
    visitor's item goes back to the front of the queue.
Starting it took 50 s on the dev Mac (2026-12-12), which is why it stays warm,
and it uses about 1.5 GB, which is why it does not stay for ever.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import ipaddress
import json
import logging
import os
import re
import secrets
import sys
import time
import zipfile
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

SCHEMA = {
    "type": "object",
    "properties": {
        "on": {"type": "boolean", "title": "Let visitors try Syntext on the homepage",
               "description": "Anyone can add a file or a link and see its summary, written by your AI "
                              "model. Their files are deleted once read."},
        "show_links": {"type": "boolean", "title": "Show the last 10 public links visitors added",
                       "description": "Only YouTube and web page links, never files."},
    },
}
DEFAULTS = {"on": False, "show_links": True}

WINDOW_S = 300
# How many of each kind in WINDOW_S, across everyone.
LIMITS = {"document": 3, "page": 5, "spreadsheet": 1, "recording": 1, "video": 1}
PER_VISITOR = 3
MAX_MB = {"document": 20, "spreadsheet": 10, "recording": 100, "video": 200}
KINDS = {"pdf": "document", "docx": "document", "md": "document", "txt": "document",
         "xlsx": "spreadsheet", "csv": "spreadsheet",
         "mp3": "recording", "m4a": "recording", "wav": "recording",
         "mp4": "video", "mov": "video", "webm": "video"}
MAX_PAGES = 20
PAGES_AT_ONCE = 3
READ_FOR_S = 60
MAX_MEDIA_S = 600
MAX_YOUTUBE_S = 3600
MAX_UNZIPPED = 150 * 1024 * 1024
RECENT = 10

RESULT_TTL_S = 3600
READ_TIMEOUT_S = int(os.getenv("DEMO_READ_TIMEOUT_S", "420"))
READER_IDLE_S = 600
MAX_INTERRUPTIONS = 3
# The text the model summarizes: about 15 pages, a few tenths of a cent.
SUMMARY_SOURCE_CHARS = 40_000
SUMMARY_MAX_TOKENS = 600
PREFIX = "demo/"

BUSY = "Syntext is busy right now. Try again in a few minutes."
UNREADABLE = "That could not be read. Try another file."

SETTING_ADDON = "syntext"


class Refused(ValueError):
    """Something a visitor added that cannot be read; the message is theirs to see."""


class Full(Exception):
    """Every slot is taken; `wait` is the seconds until one is free."""

    def __init__(self, wait: int, mine: bool):
        self.wait, self.mine = max(1, wait), mine
        super().__init__(f"try again in {self.wait} s")


# --- Settings and the list of links -----------------------------------------------------------------------------

async def _stored(store: Any, key: str) -> Any:
    from sqlalchemy import text

    async with store.file_repo.get_async_session() as session:
        row = (await session.execute(
            text("SELECT value FROM addon_settings WHERE addon = :a AND key = :k AND workspace_id IS NULL"),
            {"a": SETTING_ADDON, "k": key})).first()
    return row[0] if row else None


async def settings(store: Any) -> Dict[str, Any]:
    saved = await _stored(store, "demo")
    return {**DEFAULTS, **(saved if isinstance(saved, dict) else {})}


async def recent(store: Any) -> List[Dict[str, Any]]:
    return list(await _stored(store, "demo_recent") or [])


async def _change_recent(store: Any, change: Callable[[List[Dict]], List[Dict]]) -> None:
    from sqlalchemy import text

    where = {"a": SETTING_ADDON, "k": "demo_recent"}
    async with store.file_repo.get_async_session() as session:
        async with session.begin():
            await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('syntext.demo_recent'))"))
            row = (await session.execute(
                text("SELECT value FROM addon_settings WHERE addon = :a AND key = :k AND workspace_id IS NULL"),
                where)).first()
            links = change(list(row[0]) if row else [])
            await session.execute(
                text("DELETE FROM addon_settings WHERE addon = :a AND key = :k AND workspace_id IS NULL"), where)
            await session.execute(
                text("INSERT INTO addon_settings (addon, workspace_id, key, value) "
                     "VALUES (:a, NULL, :k, CAST(:v AS JSONB))"), {**where, "v": json.dumps(links)})


async def forget_link(store: Any, link_id: str) -> None:
    await _change_recent(store, lambda links: [l for l in links if l["id"] != link_id])


def public_link(kind: str, url: str) -> bool:
    """May this link be shown to other visitors? An address with a query or a
    sign-in in it can be somebody's private page."""
    if kind == "video":
        return True  # already rewritten to youtube.com/watch?v=<id>
    parsed = urlparse(url)
    return not (parsed.query or parsed.fragment or parsed.username or parsed.password)


SUMMARY_PROMPT = """Summarize the text below for someone deciding whether to read it.

Write 3 to 5 plain sentences, in {language}. Say what it is
and its main points. Use only what the text says: no outside facts, no opinions, no
preamble like "This text". No headings or lists.{spoken}

TEXT
{text}
"""


# Speech recognition guesses how a name is spelled: the first video on our own
# homepage had its speaker's name wrong (2026-12-19).
SPOKEN = (" The text was\nheard from a recording, so people's names in it may be misspelled: never name a "
          "person,\nsay \"the speaker\" or what they do instead.")


async def summary(source: str, spoken: bool = False) -> Optional[str]:
    """A short summary written by the install's chat model, or None. `spoken`
    says the text was heard, not read."""
    from api.language.languages import detect_language, language_name
    from api.services import llm_service

    # Named, not "the text's language": told that, the model wrote an English
    # page's summary in German (2026-12-18).
    language = language_name(detect_language(source[:5000])) or "the language the text is written in"
    try:
        reply = await llm_service.gradient_chat(SUMMARY_PROMPT.format(language=language, spoken=SPOKEN if spoken else "",
                                                                      text=source[:SUMMARY_SOURCE_CHARS]),
                                                max_tokens=SUMMARY_MAX_TOKENS, reasoning_effort="low")
    except Exception as exc:
        logger.warning("Homepage demo: no summary: %s: %s", type(exc).__name__, exc)
        return None
    return (reply or "").strip() or None


async def _remember_link(store: Any, kind: str, result: Dict[str, Any]) -> None:
    url = result.get("url")
    if not url or not public_link(kind, url) or not (await settings(store))["show_links"]:
        return
    entry = {"id": hashlib.sha256(url.encode()).hexdigest()[:16], "kind": kind, "url": url, "at": int(time.time()),
             "title": result["title"], "text": result.get("text"), "passages": result["passages"],
             "note": result.get("note")}
    await _change_recent(store, lambda links: ([entry] + [l for l in links if l["url"] != url])[:RECENT])


# --- Slots --------------------------------------------------------------------------------------------------------

async def _redis():
    from api.core import events

    return await events._get_client()


def visitor_of(peer: Optional[str], headers: Any) -> str:
    """One visitor's address as a hash. Behind a proxy or a tunnel every request
    comes from the proxy's private address, so the address it passes on is used.
    Someone who forges that header gets past the per-visitor limit only."""
    address = peer or ""
    try:
        if not ipaddress.ip_address(address).is_global:
            forwarded = (headers.get("x-forwarded-for") or "").split(",")[-1].strip()
            address = headers.get("cf-connecting-ip") or forwarded or address
    except ValueError:
        pass
    secret = os.getenv("INTERNAL_API_SECRET", "")
    return hashlib.sha256(f"{secret}|{address}".encode()).hexdigest()[:24]


async def _take(client: Any, name: str, limit: int, mine: bool) -> str:
    waits = []
    for n in range(limit):
        key = f"demo:slot:{name}:{n}"
        if await client.set(key, "1", nx=True, ex=WINDOW_S):
            return key
        waits.append(await client.ttl(key))
    raise Full(min(w for w in waits), mine)


async def take_slots(kind: str, visitor: str) -> List[str]:
    """Slot keys now held: the visitor's, then the kind's. Raises Full."""
    client = await _redis()
    mine = await _take(client, f"visitor:{visitor}", PER_VISITOR, True)
    try:
        return [mine, await _take(client, kind, LIMITS[kind], False)]
    except Full:
        await client.delete(mine)
        raise


# --- The queue ------------------------------------------------------------------------------------------------------

def new_id() -> str:
    return secrets.token_urlsafe(24)


def object_path(job_id: str, name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower()
    return f"{PREFIX}{job_id}.{ext}"


async def _save(client: Any, job: Dict[str, Any]) -> None:
    await client.set(f"demo:job:{job['id']}", json.dumps(job), ex=RESULT_TTL_S)


async def expect(job: Dict[str, Any]) -> None:
    """Record an item before its file is stored, or sweep() would take the file
    for a leftover. job: {"id", "kind", "name", "slots", and "path" or "url"}."""
    await _save(await _redis(), {**job, "status": "waiting", "at": time.time(), "interrupted": 0})


async def queue(job_id: str) -> None:
    client = await _redis()
    await client.rpush("demo:queue", job_id)


async def drop(job_id: str, slots: List[str]) -> None:
    client = await _redis()
    await client.delete(f"demo:job:{job_id}", *slots)


async def result(job_id: str) -> Optional[Dict[str, Any]]:
    """What a visitor may see of their item, or None when it is unknown or gone."""
    client = await _redis()
    raw = await client.get(f"demo:job:{job_id}") if client is not None else None
    if not raw:
        return None
    job = json.loads(raw)
    late = job["status"] in ("waiting", "reading") and time.time() - job["at"] > RESULT_TTL_S / 2
    return {"status": "failed" if late else job["status"], "name": job["name"], "kind": job["kind"],
            "result": job.get("result"), "error": BUSY if late else job.get("error")}


# --- The worker's side ------------------------------------------------------------------------------------------------

class Reader:
    """The warm reading process. One item at a time."""

    _PRIVATE = re.compile(r"SECRET|PASSWORD|_KEY|TOKEN$|DATABASE|REDIS|WEBHOOK|SMTP", re.IGNORECASE)

    def __init__(self) -> None:
        self.process: Optional[asyncio.subprocess.Process] = None
        self.used = 0.0

    @classmethod
    def environment(cls) -> Dict[str, str]:
        return {k: v for k, v in os.environ.items()
                if not cls._PRIVATE.search(k) or k.startswith(("S3_", "STORAGE_"))}

    async def _start(self) -> None:
        self.process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "api.demo", env=self.environment(), limit=4 * 1024 * 1024,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)

    async def stop(self) -> None:
        process, self.process = self.process, None
        if process is not None:
            if process.returncode is None:
                process.kill()
            await process.wait()

    async def read(self, item: Dict[str, Any]) -> Dict[str, Any]:
        if self.process is None or self.process.returncode is not None:
            await self._start()
        self.process.stdin.write((json.dumps(item) + "\n").encode())
        await self.process.stdin.drain()
        line = await self.process.stdout.readline()
        self.used = time.monotonic()
        if not line:
            raise RuntimeError("the demo reader stopped while reading")
        return json.loads(line)


async def _read_unless_busy(reader: Reader, item: Dict[str, Any], busy: Callable[[], bool]) -> Optional[Dict[str, Any]]:
    """The reader's answer, or None when a customer's upload took over."""
    reading = asyncio.create_task(reader.read(item))
    try:
        deadline = time.monotonic() + READ_TIMEOUT_S
        while True:
            done, _ = await asyncio.wait({reading}, timeout=1.0)
            if done:
                return reading.result()
            if busy():
                return None
            if time.monotonic() > deadline:
                raise TimeoutError(f"not read in {READ_TIMEOUT_S} s")
    finally:
        if not reading.done():
            reading.cancel()
            await asyncio.gather(reading, return_exceptions=True)
            await reader.stop()


async def handle(store: Any, reader: Reader, job_id: str, busy: Callable[[], bool]) -> None:
    from api.core.storage_backends import get_backend

    client = await _redis()
    raw = await client.get(f"demo:job:{job_id}")
    if not raw:
        return
    job = {**json.loads(raw), "status": "reading"}
    await _save(client, job)
    try:
        answer = await _read_unless_busy(reader, {k: job.get(k) for k in ("id", "kind", "name", "path", "url")}, busy)
    except Exception as exc:
        # The kind and the reason, never the visitor's file name.
        logger.warning("Homepage demo: a %s could not be read: %s: %s", job["kind"], type(exc).__name__, exc)
        await reader.stop()
        answer = {"error": UNREADABLE}
    if answer is None:
        job["interrupted"] += 1
        if job["interrupted"] < MAX_INTERRUPTIONS:
            await _save(client, {**job, "status": "waiting"})
            await client.lpush("demo:queue", job_id)
            return
        answer = {"error": BUSY}
    if job.get("path"):
        await asyncio.to_thread(get_backend().delete, job["path"])
    if answer.get("error"):
        # The kind's slot goes to the next visitor. This visitor's own is kept,
        # or unreadable files could be sent without end.
        client_slots = job["slots"] if answer["error"] == BUSY else job["slots"][1:]
        if client_slots:
            await client.delete(*client_slots)
        await _save(client, {**job, "status": "failed", "error": answer["error"], "slots": []})
        return
    result = {k: v for k, v in answer["result"].items() if k != "source"}
    source = answer["result"].get("source")
    if source:
        result["text"] = await summary(source, spoken=job["kind"] in ("recording", "video"))
    await _save(client, {**job, "status": "done", "result": result})
    if job.get("url"):
        await _remember_link(store, job["kind"], result)


async def sweep() -> int:
    """Delete files whose item is finished or gone: a worker killed mid-read
    leaves one behind."""
    from api.core.storage_backends import get_backend

    client, backend, gone = await _redis(), get_backend(), 0
    for path in await asyncio.to_thread(lambda: list(backend.list_prefix(PREFIX))):
        raw = await client.get(f"demo:job:{path[len(PREFIX):].split('.', 1)[0]}")
        if raw and json.loads(raw)["status"] in ("waiting", "reading"):
            continue
        await asyncio.to_thread(backend.delete, path)
        gone += 1
    return gone


async def serve(store: Any, busy: Callable[[], bool], stopping: asyncio.Event) -> None:
    """The worker's demo loop. busy() is true while a customer's upload is read."""
    reader, swept = Reader(), 0.0
    try:
        while not stopping.is_set():
            try:
                client = await _redis()
                if client is None:
                    return  # no Redis, no demo
                if time.monotonic() - swept > 600 or not swept:
                    await sweep()
                    swept = time.monotonic()
                if reader.process and (busy() or time.monotonic() - reader.used > READER_IDLE_S):
                    await reader.stop()
                job_id = None if busy() else await client.lpop("demo:queue")
                if job_id:
                    await handle(store, reader, job_id, lambda: busy() or stopping.is_set())
                    continue
            except Exception:
                logger.exception("Homepage demo loop")
            try:
                await asyncio.wait_for(stopping.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
    finally:
        await reader.stop()


# --- The reading process ------------------------------------------------------------------------------------------------

def _check_unzipped(data: bytes) -> None:
    """A small .docx or .xlsx can unpack to gigabytes."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
                raise Refused("That file is too large to read here.")
    except zipfile.BadZipFile:
        raise Refused(UNREADABLE)


def _read_pdf(data: bytes) -> tuple:
    """(pages, how many were read, how many there are).

    A few pages at a time until MAX_PAGES or READ_FOR_S, whichever is first: a
    page of plain text takes a second or two, a page of wiring diagrams half a
    minute, and a visitor will not wait seven minutes to see that (measured
    2026-12-12 on an 18 MB service manual)."""
    import pypdfium2

    from api.ingestion.docling_processor import read_document

    try:
        pdf = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError:
        raise Refused("That PDF is damaged or has a password.")
    total, done, pages = len(pdf), 0, []
    started = time.monotonic()
    while done < min(total, MAX_PAGES) and time.monotonic() - started < READ_FOR_S:
        numbers = list(range(done, min(done + PAGES_AT_ONCE, total, MAX_PAGES)))
        part, out = pypdfium2.PdfDocument.new(), io.BytesIO()
        part.import_pages(pdf, numbers)
        part.save(out)
        read = read_document(out.getvalue(), "demo.pdf")  # never the file's name: it would reach the log
        pages += [{"page": done + n, "text": t} for n, t in
                  sorted({u["page_num"]: u["page_text"] for u in read["units"]}.items())]
        done = numbers[-1] + 1
    return pages, done, total


def _read_speech(path: str) -> tuple:
    """(pages, note) for the first MAX_MEDIA_S seconds of a recording."""
    import httpx

    from api.ingestion.media import minute_units, speech_url

    with httpx.Client(timeout=READ_TIMEOUT_S, trust_env=False) as client:
        found = client.post(f"{speech_url()}/probe", json={"path": path})
        if found.status_code != 200:
            raise Refused(UNREADABLE)
        length = float(found.json()["duration"])
        heard = client.post(f"{speech_url()}/transcribe",
                            json={"path": path, "start": 0.0, "end": min(length, MAX_MEDIA_S), "language": None})
        heard.raise_for_status()
    pages = [{"page": u["page_num"], "text": u["text"]} for u in minute_units(heard.json().get("segments") or [])]
    if not pages:
        raise Refused("No speech was found in that recording.")
    note = {"unit": "minutes", "read": MAX_MEDIA_S // 60, "of": round(length / 60)} if length > MAX_MEDIA_S + 30 else None
    return pages, note


def read_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """{"title", "url", "passages": [{"text", "place"}], "tables", "note", "source"}. source is the text read, for summary()."""
    from api.builtin.summarize import overview, summarize
    from api.core.storage_backends import get_backend
    from api.ingestion import place_label

    kind, title, url, note = item["kind"], item["name"], item.get("url"), None
    placed = title

    if kind == "spreadsheet":
        from api.ingestion.spreadsheet import read_tables

        data = get_backend().read(item["path"])
        if title.lower().endswith(".xlsx"):
            _check_unzipped(data)
        tables = overview(read_tables(data, title))
        if not tables:
            raise Refused("That spreadsheet has no rows to show.")
        return {"title": title, "url": None, "passages": [], "tables": tables, "note": None}

    if kind == "document":
        data = get_backend().read(item["path"])
        if title.lower().endswith(".pdf"):
            pages, done, total = _read_pdf(data)
            if done < total:
                note = {"unit": "pages", "read": done, "of": total}
        else:
            from api.ingestion.docling_processor import read_document

            if title.lower().endswith(".docx"):
                _check_unzipped(data)
            read = read_document(data, f"demo.{title.rsplit('.', 1)[-1].lower()}")
            # Word and Markdown have sections, not pages a reader could turn to.
            pages, placed = [{"page": n, "text": t} for n, t in
                             sorted({u["page_num"]: u["page_text"] for u in read["units"]}.items())], None
    elif kind == "page":
        from api.ingestion.links import read_web_page

        name, markdown = read_web_page(url)
        title, placed = name.rsplit(".", 1)[0], None
        pages = [{"page": None, "text": markdown.split("\n\n", 2)[2]}]  # after its title and source lines
    elif url:
        from api.ingestion.links import fetch_youtube_audio, youtube_info

        info = youtube_info(url)
        if info["duration"] > MAX_YOUTUBE_S:
            raise Refused("That video is longer than an hour. Try a shorter one.")
        title, placed = info["title"] or info["file_name"], "video.m4a"
        url = f"https://www.youtube.com/watch?v={info['id']}"
        path = object_path(item["id"], "audio.m4a")
        try:
            fetch_youtube_audio(url, path)
            pages, note = _read_speech(path)
        finally:
            get_backend().delete(path)
    else:
        pages, note = _read_speech(item["path"])

    found = summarize(pages)["sentences"]
    if not found:
        raise Refused("There are too few full sentences in that to summarize.")
    return {"title": title, "url": url, "tables": [], "note": note,
            "source": "\n\n".join(p["text"] for p in pages if p.get("text"))[:SUMMARY_SOURCE_CHARS],
            "passages": [{"text": s["text"], "place": place_label(placed, s["page"]) if placed else None}
                         for s in found]}


def main() -> None:
    """Items in on stdin, answers out on stdout, one JSON line each."""
    from api.ingestion.links import LinkRefused

    # Libraries print; only answers may reach the worker.
    answers = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    os.nice(10)
    try:
        # If memory runs out, the system stops this process and not the worker.
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass
    for line in sys.stdin:
        item = json.loads(line)
        try:
            answer = {"result": read_item(item)}
        except (Refused, LinkRefused) as exc:
            answer = {"error": str(exc)}
        except Exception as exc:
            logger.warning("Homepage demo: reading a %s failed: %s", item["kind"], type(exc).__name__, exc_info=True)
            answer = {"error": UNREADABLE}
        answers.write(json.dumps(answer) + "\n")
        answers.flush()


if __name__ == "__main__":
    main()
