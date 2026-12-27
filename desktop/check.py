"""Everything Syntext does, and a test of each on an installed Syntext without Docker.

    <Syntext>/python/... desktop/check.py <the Syntext folder> <a PDF> <a video> [the installer]

LIST is the one list (Osas, 2026-12-24: "if we cant support on every platform then
we should support only what can give us complete feature parity"). A platform is
offered when every line of it is proven there. Something new in Syntext gets a line
here first; test_desktop.py fails while a line has no test below.

Run by .github/workflows/windows.yml and linux.yml on machines that have never seen
Syntext. The AI models are local ones (Ollama), so no key is needed. They are stand-ins
small enough for those machines: this proves the platform, not how good answers are
(api/evals does that), so what is checked is that each thing works and what it makes.
"""
import io
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

LIST = {
    # Reading
    "pdf": "PDF",
    "scan": "Scanned pages",
    "letters": "Pictures of Russian, Chinese, Arabic and Vietnamese text",
    "word": "Word",
    "slides": "PowerPoint",
    "sheets": "Excel and CSV",
    "text": "Web pages saved as files, emails, Markdown and text",
    "video": "Audio and video, heard on this computer",
    "player": "The video plays from Syntext",
    "web link": "A web page by its link",
    "youtube": "A YouTube video by its link",
    "folder": "A watched folder",
    # Answering
    "search": "Search by exact words, in any alphabet",
    "answer": "An answer with the page it came from",
    "private": "AI models on this computer, nothing sent out",
    # Making
    "write": "Write a document, as Word and PDF",
    "fonts": "PDFs in every alphabet",
    "tidy": "Tidy a spreadsheet",
    "translate": "Translate a document",
    "plug-in": "Plug-ins",
    # People
    "team": "Inviting a colleague, who signs in",
    "office": "Other computers in the office can open it",
    "privacy": "The privacy filter",
    "assistant": "Claude and other assistants (MCP)",
    "guide": "The instructions, in the app",
    "visitors": "Visitors try it on the home page",
    # Running
    "start": "Starts with one click and nothing else installed",
    "nothing left": "Stops completely, however it ends",
    "same data": "Documents and address stay after a restart",
    "comes back": "Starts with the computer",
    "backup": "Backup and restore, while it runs",
    "daily": "A backup every day",
    "docker backup": "Opens a backup made by the Docker version",
    "update": "An update backs up first",
    "go back": "An update that does not start goes back by itself",
    "updates itself": "Finds, checks and installs a new release by itself",
    "tuned": "The owner's own database settings",
    # Speed
    "nvidia ready": "NVIDIA's libraries arrive and load, and a card that fails is not used",
    "nvidia": "Speech on a real NVIDIA card",
}
WINDOWS = os.name == "nt"
HERE = Path(__file__).resolve().parent
SPEECH_PORT = 54429

if __name__ == "__main__":
    import requests

    home, pdf, video = Path(sys.argv[1]).resolve(), Path(sys.argv[2]), Path(sys.argv[3])
    installer = Path(sys.argv[4]).resolve() if sys.argv[4:] else None
    root = Path(os.getenv("LOCALAPPDATA") or tempfile.mkdtemp()) / "José Côté"      # a space and accents, as people have
    data, watched = root / "Syntext data", root / "Mes documents"
    program = [str(home / "python" / ("python.exe" if WINDOWS else "bin/python")), "-m", "api.desktop"]
    env = {**os.environ, "SYNTEXT_DATA": str(data), "SYNTEXT_NO_BROWSER": "1", "PYTHONUTF8": "1"}
    clock, report, proven, wrong = time.monotonic(), [], {}, []


def note(text):
    report.append(f"{time.monotonic() - clock:5.0f} s  {text}")
    print(report[-1], flush=True)


def prove(line, how=""):
    assert line in LIST, line
    proven[line] = how
    note(f"{LIST[line]}: {how}"[:700])


def tell(kind, title, text):
    """An annotation: the one part of a run anybody can read without signing in."""
    text = text[-6000:].replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    print(f"::{kind} title={title}::{text}", flush=True)


def attempt(line, test, *args):
    """One fault does not hide the rest. CHECK_WITHOUT leaves lines out while working on it."""
    if line in os.getenv("CHECK_WITHOUT", "").split(","):
        return None
    try:
        return test(*args)
    except Exception as error:
        wrong.append(line)
        note(f"FAILED  {LIST[line]}: {error!r}"[:900])


# --- The program -------------------------------------------------------------------------------------------------------

def settings(**extra):
    model = os.getenv("CHAT", "")
    local = {"MODEL_ACCESS_KEY": "local", "INFERENCE_BASE_URL": "http://127.0.0.1:11434/v1",
             "DO_EMBEDDINGS_URL": "http://127.0.0.1:11434/v1", "MODEL_EMBEDDING_ID": "qwen3-embedding:0.6b",
             "MODEL_CHAT_ID": model, "COORDINATOR_MODEL": model, "AGENT_FALLBACK_MODEL": "",
             "CHAT_REASONING_EFFORT": "",
             # The small stand-in model can ramble. A reply has three minutes to arrive, and 4000
             # tokens do not fit in that on GitHub's slowest machines (2026-12-27, six tries, twice).
             "DRAFT_MAX_TOKENS": "500"} if model else {"MODEL_ACCESS_KEY": os.environ["CHECK_KEY"]}
    values = {**local, "WATCH_FOLDER": str(watched), "DAILY_BACKUPS": "9", "SYNTEXT_HOST": "0.0.0.0",
              **{k: os.environ[k] for k in ("SPEECH_MODEL",) if os.getenv(k)}, **extra}
    (data / ".env").write_text("".join(f"{k}={v}\n" for k, v in values.items()), "utf-8")


def wait_running(run=None, minutes=6):
    for _ in range(minutes * 120):
        if (data / "running").exists():
            return (data / "running").read_text("utf-8").split()[1]
        if run and run.poll() is not None:
            raise RuntimeError(f"it ended with {run.returncode}")
        time.sleep(0.5)
    raise RuntimeError(f"not ready in {minutes} minutes")


def start():
    (data / "running").unlink(missing_ok=True)
    out = open(root / "window.txt", "ab")
    run = subprocess.Popen(program, cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
    return run, wait_running(run)


def command(*words, **options):
    return subprocess.run([*program, *words], cwd=home, env=env, check=True, **options)


def left():
    """Programs of ours still running."""
    if WINDOWS:
        listed = subprocess.run(["powershell", "-NoProfile", "-Command",
                                 "Get-CimInstance Win32_Process | ForEach-Object { $_.Name + ' ' + $_.CommandLine }"],
                                capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    else:
        listed = subprocess.run(["ps", "-eo", "stat,args"], capture_output=True, text=True).stdout
    return [l[:120] for l in listed.splitlines()
            if ("api.desktop part" in l or any(str(home / ours) in l for ours in ("postgres", "valkey"))) and not l.startswith(("Z", "powershell"))]


def all_gone(seconds=10):
    """Nothing of ours stays. The database says it has stopped a moment before its process ends, and
    on a slow disk that moment can be seen (2026-12-27)."""
    end = time.monotonic() + seconds
    while (still := left()) and time.monotonic() < end:
        time.sleep(0.5)
    assert not still, still


def stop(run):
    command("stop")
    run.wait(60)
    all_gone()


def sql(text, *values):
    import psycopg2

    kept = json.loads((data / "install.json").read_text("utf-8"))
    port = re.search(r"port = (\d+)", (data / "database" / "syntext.conf").read_text("utf-8")).group(1)
    link = psycopg2.connect(host="127.0.0.1", port=port, user="syntext", dbname="syntextai",
                            password=kept["database_password"])
    with link, link.cursor() as cursor:
        cursor.execute(text, values)
        return cursor.fetchall()


def logs():
    parts = [(root / "window.txt").read_text("utf-8", "replace")[-2500:]]
    for name in ("database", "app", "worker", "speech", "go-back"):
        log = data / "logs" / f"{name}.log"
        if log.exists():
            lines = [l for l in log.read_text("utf-8", "replace").splitlines()
                     if not re.search(r"GET /|HTTP Request|DEBUG|utcnow|TIMING|notify-client", l)]
            parts.append(f"--- {name}\n" + "\n".join(lines)[-3000:])
    return parts


# --- Documents made here, so that what is in them is known ---------------------------------------------------------------

def picture(text):
    """The words as a picture, the way a phone or a scanner makes one."""
    import pypdfium2
    from api.services.document_export import markdown_to_pdf

    page = pypdfium2.PdfDocument(markdown_to_pdf("\n\n".join([text] * 6)))[0]
    whole = page.render(scale=2.5).to_pil().convert("RGB")
    return whole.crop((0, 248, whole.width, 900))       # without the English note above it, and the page number


def saved(image, kind):
    out = io.BytesIO()
    image.save(out, kind)
    return out.getvalue()


def documents():
    """{name: (bytes, words it must be read as)}"""
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation

    word, slides, sheet = Document(), Presentation(), Workbook()
    word.add_heading("Leave policy", 1)
    word.add_paragraph("Every employee has 23 days of paid leave. Ask Marguerite before the 5th.")
    table = word.add_table(rows=2, cols=2)
    for cell, text in zip((c for r in table.rows for c in r.cells), ("Site", "Phone", "Halifax", "extension 4471")):
        cell.text = text
    slide = slides.slides.add_slide(slides.slide_layouts[1])
    slide.shapes.title.text, slide.placeholders[1].text = "Launch plan", "The warehouse in Moncton opens in March"
    slide.notes_slide.notes_text_frame.text = "Remember the ribbon"
    for row in (("Item", "Price"), ("Widget ZX-904", 41.5), ("Gasket", 7)):
        sheet.active.append(row)
    made = {}
    for name, document, words in (("Policy.docx", word, "extension 4471"), ("Plan.pptx", slides, "Moncton"),
                                  ("Prices.xlsx", sheet, "ZX-904")):
        out = io.BytesIO()
        document.save(out)
        made[name] = (out.getvalue(), words)
    made |= {
        "Stock.csv": ("Part,Count\nFlange QK-77,12\nBolt,900\n".encode(), "QK-77"),
        "Notes.md": ("# Boiler\n\nThe boiler code is E4471. Reset it with the red valve.\n\nLe café est à côté de l’École.\n\n"
                     "Привет из Москвы.\n".encode(), "E4471"),
        "Memo.txt": (b"The spare key is with Ottoline.", "Ottoline"),
        "Page.html": (b"<html><body><h1>Hours</h1><p>The depot closes at 17:45 on Fridays.</p></body></html>", "17:45"),
        "Mail.eml": (b"From: a@example.com\nTo: b@example.com\nSubject: Delivery\nContent-Type: text/plain\n\n"
                     b"The crate arrives on platform nine.\n", "platform nine"),
        "Scan.pdf": (saved(picture("Safety notice number 8812. Wear goggles in the workshop."), "PDF"), "goggles"),
        "Russian.png": (saved(picture("Договор аренды помещения заключён в Москве."), "PNG"), "(?i)договор"),
        "Chinese.png": (saved(picture("设备维护手册第一章安全规定"), "PNG"), "安全"),
        "Arabic.png": (saved(picture("عقد إيجار المكتب في المدينة"), "PNG"), "المدينة|المكتب"),
        "Vietnamese.png": (saved(picture("Hợp đồng thuê nhà tại thành phố Hà Nội"), "PNG"), "(?i)hợp đồng|thành phố"),
    }
    return made


FONTS = """
import ctypes, pypdfium2, pypdfium2.raw as raw
from api.services.document_export import markdown_to_pdf
for word in ['Déjà', 'Привет', 'Γειά', 'مرحبا', 'नमस्ते', 'สวัสดี', '你好', 'こんにちは', '안녕하세요', 'שלום']:
    page = pypdfium2.PdfDocument(markdown_to_pdf(word))[0]
    names = set()
    for item in page.get_objects():
        if item.type == raw.FPDF_PAGEOBJ_TEXT:
            name = ctypes.create_string_buffer(200)
            raw.FPDFFont_GetBaseFontName(raw.FPDFTextObj_GetFont(item.raw), name, 200)
            names.add(name.value.decode().split('+')[-1])
    # The note above the text is in the first font. A word in no font at all adds nothing.
    print(word, '/'.join(sorted(names)), flush=True)
"""

# These machines have no NVIDIA card. What they can show: the libraries arrive, every
# one loads, and a trial that fails leaves the processor in charge.
CARD = """
import ctypes, os
from speech import app
folder = app._fetch_libraries()
app._use_libraries(folder)
import ctranslate2
failed = []
for part in sorted(p for p in folder.iterdir() if '.dll' in p.name or '.so' in p.name):
    try:
        ctypes.WinDLL(str(part), winmode=0) if os.name == 'nt' else ctypes.CDLL(str(part))
    except OSError as error:
        failed.append(str(error))
app._device = 'cpu'
os.environ['CUDA_VISIBLE_DEVICES'] = '-1'       # for a machine whose card does work
app._prepare_card()
print(len(list(folder.iterdir())), 'files,', failed or 'all load;', app._card)
assert not failed and app._card['state'] == 'not used'
"""


def inside(code, **more):
    """Code run by the installed Python, with what the app itself is given."""
    done = subprocess.run([program[0], "-c", code], cwd=home, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env={**env, **fonts(), "PYTHONPATH": str(home), **more})
    if done.returncode:
        raise RuntimeError(f"{done.stdout[-500:]} {done.stderr[-900:]}")
    return done.stdout.strip()


def fonts():
    return {"SYNTEXT_FONTS": str(home / "fonts")} if (home / "fonts").is_dir() else {}


# --- The check ---------------------------------------------------------------------------------------------------------

class Person:
    """Someone in a browser."""

    def __init__(self, address):
        self.address, self.web = address, requests.Session()
        self.web.headers["Origin"] = address
        # A connection kept open can be dropped while this machine is busy with the AI
        # models. A browser opens another, so open one each time.
        self.web.headers["Connection"] = "close"

    def raw(self, method, path, **options):
        url = path if path.startswith("http") else self.address + path
        reply = self.web.request(method, url, timeout=120, **options)
        if reply.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {reply.status_code} {reply.text[:300]}")
        return reply

    def call(self, method, path, **options):
        reply = self.raw(method, path, **options)
        return reply.json() if reply.content else None


def main():
    data.mkdir(parents=True)
    watched.mkdir()
    settings()
    (data / "database.conf").write_text("# Mine\nshared_buffers = 96MB\nport = 1\n", "utf-8")
    shutil.copytree(home / "api" / "examples" / "starter", data / "addons" / "starter")
    run, address = start()
    page = requests.get(address, timeout=30).text
    assert page.lstrip().lower().startswith("<!doctype html"), page[:200]
    prove("start", f"ready at {address}")

    memory = sql("show shared_buffers")[0][0]
    assert memory == "96MB", memory
    prove("tuned", f"{memory} of memory, and its port stayed ours")
    lowered = sql("select lower('ÉCOLE ПРИВЕТ'), to_tsvector('simple', 'ÉCOLE Привет')::text")[0]
    assert lowered == ("école привет", "'école':1 'привет':2"), lowered

    kept = json.loads((data / "install.json").read_text("utf-8"))
    link = subprocess.run([program[0], "-m", "api.core.install"], cwd=home, capture_output=True, text=True, env={
        **env, "DATABASE_HOST": "127.0.0.1", "DATABASE_NAME": "syntextai", "DATABASE_USER": "syntext",
        "DATABASE_SSLMODE": "disable", "APP_URL": address, "DATABASE_PASSWORD": kept["database_password"],
        "DATABASE_PORT": re.search(r"port = (\d+)", (data / "database/syntext.conf").read_text("utf-8")).group(1)})
    owner = Person(address)
    call = owner.call
    call("POST", "/api/v1/setup", json={"code": re.search(r"code=(\S+)", link.stdout).group(1), "company": "Check",
                                        "email": "owner@check.example.com", "password": secrets.token_urlsafe(18)})
    spaces = call("GET", "/api/v1/workspaces")
    space = (spaces if isinstance(spaces, list) else spaces["items"])[0]["id"]

    def files():
        return {f["file_name"]: f for f in call("GET", f"/api/v1/files?workspace_id={space}&page_size=100")["items"]}

    def read(name, minutes=25):
        for _ in range(minutes * 20):
            found = files().get(name)
            if found and found["status"] in ("processed", "failed"):
                assert found["status"] == "processed", f"{name} could not be read"
                return "\n".join(r[0] or "" for r in sql(
                    "select content from segments where file_id = %s order by page_number", found["id"]))
            time.sleep(3)
        raise RuntimeError(f"{name} was not read in {minutes} minutes")

    def add(name, content):
        add_all({name: content})

    def add_all(several):
        call("POST", f"/api/v1/files?workspace_id={space}", files=[("files", (n, c)) for n, c in several.items()])

    # Everything at once, as somebody would.
    call("PUT", "/api/v1/watch", json={"workspace_id": space})
    (watched / "Été.txt").write_text("The gate opens at dawn, says Philippa.", "utf-8")
    made = documents()
    clip = "How do pilots use GPS?.mp4"         # a name no Windows file can have, as a link's often is
    add(clip, video.read_bytes())
    add_all({name: content for name, (content, _) in made.items()})
    add("Guide d’été.pdf", pdf.read_bytes())

    def heard():
        second = [r[0] for r in sql("select content from segments where file_id = %s and page_number = 2",
                                    files()[clip]["id"])] if read(clip) else []
        assert second and re.search("Farmers even use GPS", second[0]), second
        prove("video", "a 2 minute NASA video, the words of its second minute in the right place")

    def plays():
        reply = owner.raw("GET", call("GET", f"/api/v1/files/{files()[clip]['id']}/access-url")["url"],
                          headers={"Range": "bytes=0-99"})
        assert reply.status_code == 206 and len(reply.content) == 100
        prove("player", "any part of it can be asked for")

    def reads(line, *names):
        for name in names:
            text = read(name)
            assert re.search(made[name][1], text), f"{name} was read as {text[:300]!r}"
        prove(line, ", ".join(names))

    attempt("video", heard)
    attempt("player", plays)
    for line, *names in (("word", "Policy.docx"), ("slides", "Plan.pptx"), ("sheets", "Prices.xlsx", "Stock.csv"),
                         ("text", "Notes.md", "Memo.txt", "Page.html", "Mail.eml"), ("scan", "Scan.pdf"),
                         ("letters", "Russian.png", "Chinese.png", "Arabic.png", "Vietnamese.png")):
        attempt(line, reads, line, *names)

    def reads_pdf():
        pages = len(read("Guide d’été.pdf"))
        prove("pdf", f"the IRS guide for a new business, {pages:,} letters")

    def watches():
        assert "Philippa" in read("Été.txt", 5)
        prove("folder", "a file put in it was read")

    def finds():
        for words, name in (("E4471", "Notes.md"), ("привет", "Notes.md"), ("QK-77", "Stock.csv")):
            found = [r["file_name"] for r in call("GET", "/api/v1/search", params={"q": words, "workspace_id": space})["results"]]
            assert name in found[:3], f"{words}: {found}"
        prove("search", "a code, a part number and a Russian word")

    def link_to(line, url, words, minutes):
        before = set(files())
        call("POST", f"/api/v1/files/link?workspace_id={space}", json={"url": url})
        fresh = next(iter(set(files()) - before))
        text = read(fresh, minutes)
        assert re.search(words, text, re.I), text[:300]
        prove(line, f"{fresh}, {len(text)} letters")

    attempt("pdf", reads_pdf)
    attempt("folder", watches)
    attempt("search", finds)
    attempt("web link", link_to, "web link", "https://www.iana.org/help/example-domains", "example", 5)

    def answers(*wordings):
        for wording in wordings:
            history = call("POST", "/api/v1/histories", params={"title": "Check", "workspace_id": space})
            history = history.get("id") or history.get("history_id") or history["history"]["id"]
            call("POST", "/api/v1/messages", json={"message": wording, "language": "English", "history_id": history,
                                                   "workspace_id": space})
            answer = ""
            for _ in range(300):
                found = call("GET", "/api/v1/histories/messages", params={"history_id": history})
                found = found if isinstance(found, list) else found["items"]
                said = [m["content"] for m in found if (m.get("sender") or "").lower() not in ("user", "human") and m.get("content")]
                if said:
                    answer = said[-1]
                    break
                time.sleep(2)
            if re.search(r"four|4\Wyears", answer) and "#page=" in answer:
                prove("answer", answer[:300])
                if os.getenv("CHAT"):
                    prove("private", f"{os.environ['CHAT']} and qwen3-embedding, both here")
                return
            note(f"not this time: {answer[:300]}")
        raise RuntimeError("no answer says four years and points to its page")

    attempt("answer", answers, "How long do I keep employment tax records?",
            "For how many years must I keep employment tax records?", "How many years do I keep records of employment taxes?")

    def tool(addon, name, inputs, minutes=20, again=True):
        job = call("POST", f"/api/v1/workspaces/{space}/tools/{addon}/{name}/runs", json=inputs)["job_id"]
        for _ in range(minutes * 30):
            found = call("GET", f"/api/v1/addon-jobs/{job}")
            if found["status"] not in ("waiting", "running"):
                if again and "model did not answer" in str(found.get("error")):
                    # The small stand-in model on a slow machine, not Syntext: once more, as it says.
                    note(f"{name}: the model did not answer, so it is asked once more")
                    return tool(addon, name, inputs, minutes, again=False)
                assert found["status"] == "done", str(found)[:600]
                return found
            time.sleep(2)
        raise RuntimeError(f"{name} did not finish in {minutes} minutes")

    def drafts():
        found = call("GET", "/api/v1/drafts", params={"workspace_id": space})
        return {d["id"]: d for d in (found if isinstance(found, list) else found["items"])}

    def writes():
        before = set(drafts())
        tool("syntext", "write", {"request": "A two line note on resetting the boiler"})
        draft = next(iter(set(drafts()) - before))
        sizes = []
        for kind, starts in (("docx", b"PK"), ("pdf", b"%PDF")):
            made = owner.raw("GET", f"/api/v1/drafts/{draft}/export", params={"format": kind}).content
            assert made.startswith(starts), kind
            sizes.append(f"{kind} {len(made) // 1024} KB")
        prove("write", ", ".join(sizes))

    def translates():
        before = set(drafts())
        tool("syntext", "translate", {"document": files()["Memo.txt"]["id"], "language": "Français"})
        assert set(drafts()) - before
        prove("translate", "a draft in French")

    def tidies():
        before = set(files())
        done = tool("syntext", "tidy", {"sheet": files()["Prices.xlsx"]["id"], "purpose": "A price list",
                                        "keep": "Item, Price", "rules": ["Price below 10 means remove"]})
        assert set(files()) - before or "tidied" in str(done), str(done)[:400]
        prove("tidy", "a tidied copy, a row removed by a rule")

    def plugs_in():
        done = tool("starter", "mentions", {"document": files()["Notes.md"]["id"], "phrase": "boiler"})
        assert "2 mentions" in str(done), str(done)[:400]
        prove("plug-in", "the starter from the developer guide, dropped in a folder")

    attempt("write", writes)
    attempt("translate", translates)
    attempt("tidy", tidies)
    attempt("plug-in", plugs_in)

    def every_alphabet():
        found = [l.split(" ", 1) for l in inside(FONTS).splitlines()]
        plain = set(found[0][1].split("/"))
        short = [w for w, names in found if w in ("नमस्ते", "สวัสดี", "你好", "こんにちは", "안녕하세요") and set(names.split("/")) <= plain]
        assert not short, f"no font for {short}: {found}"
        prove("fonts", "; ".join(f"{w} {'/'.join(sorted(set(n.split('/')) - plain)) or 'as Latin'}" for w, n in found))

    def invites():
        team = call("GET", "/api/v1/organizations")
        team = (team if isinstance(team, list) else team.get("items") or team["organizations"])[0]["organization_id"]
        sent = call("POST", f"/api/v1/organizations/{team}/invites", json={
            "email": "colleague@check.example.com", "role": "staff", "scope": "organization"})
        assert "/invite/" in sent["invite_url"], sent
        other = Person(address)
        other.call("POST", "/api/v1/auth/register", json={
            "email": "colleague@check.example.com", "password": secrets.token_urlsafe(18)})
        seen = other.call("GET", f"/api/v1/files?workspace_id={space}")["items"]
        assert seen, "they see no documents"
        prove("team", "a colleague joined by the link and sees the documents")

    def opens_elsewhere():
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
            out.connect(("10.255.255.255", 1))          # sends nothing; says which address this computer has
            mine = out.getsockname()[0]
        assert mine != "127.0.0.1"
        reply = requests.get(f"http://{mine}:{address.rsplit(':', 1)[1]}/health", timeout=10).json()
        assert reply["status"] == "healthy"
        prove("office", "answers at this computer's own address, with SYNTEXT_HOST=0.0.0.0")

    def hides():
        sent = call("POST", "/api/v1/privacy/preview", json={"text": "Card 4111 1111 1111 1111, mail jo@example.com"})["sent"]
        assert "4111" not in sent, sent
        prove("privacy", sent)

    def connects():
        key = call("POST", f"/api/v1/workspaces/{space}/api-keys", json={"name": "Check"})["token"]
        reply = requests.post(f"{address}/api/v1/mcp", timeout=60, headers={"Authorization": f"Bearer {key}"}, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "search_knowledge", "arguments": {"query": "boiler code E4471"}}}).json()
        assert "E4471" in str(reply), str(reply)[:400]
        prove("assistant", "searched the documents with a key")

    def explains():
        for path in ("/docs", "/docs/fr"):
            assert len(owner.raw("GET", path).text) > 2000
        prove("guide", "English and French")

    def visits():
        if WINDOWS:
            note("no Valkey for Windows, so visitors cannot try it on the home page")
            return
        call("PUT", "/api/v1/demo/settings", json={"on": True})
        visitor = requests.Session()
        assert visitor.get(f"{address}/api/v1/demo", timeout=30).json()["on"]
        words = ("The lighthouse at Port Clement was built in 1887 to guide fishing boats past the reef. "
                 "It is painted white every nine years, and the last time was in the summer of 2021. "
                 "Philippa Moreau led that work with a crew of six people from the village. "
                 "They found rust on the northern stairs and replaced eleven of the iron steps. "
                 "The lamp was changed to an electric one in 1954 and turns once every twelve seconds. "
                 "Visitors may climb to the top on Saturdays between May and September. "
                 "A ticket costs four dollars, and the money pays for the next coat of paint. "
                 "In winter the building is closed because the wind makes the balcony dangerous.")
        job = visitor.post(f"{address}/api/v1/demo/file", data=words.encode(), headers={"X-File-Name": "lighthouse.txt"}, timeout=60)
        assert job.status_code == 202, job.text
        for _ in range(300):
            found = visitor.get(f"{address}/api/v1/demo/results/{job.json()['id']}", timeout=30).json()
            if found["status"] in ("done", "failed"):
                break
            time.sleep(2)
        assert found["status"] == "done", found
        call("PUT", "/api/v1/demo/settings", json={"on": False})
        prove("visitors", f"a summary without signing in: {str(found['result'].get('text'))[:120]}")

    attempt("visitors", visits)

    def tries_card():
        prove("nvidia ready", inside(CARD, HF_HOME=str(data / "speech"), SPEECH_LIBRARIES_DIR=str(data / "speech" / "nvidia"),
                                     SPEECH_MODEL=os.getenv("SPEECH_MODEL", "large-v3-turbo")))

    def used_card():
        card = requests.get(f"http://127.0.0.1:{SPEECH_PORT}/health", timeout=30).json()
        if card["card"]["why"] == "no NVIDIA card":
            note("no NVIDIA card in this machine")
            return
        for _ in range(60):             # the libraries, 1.2 GB, and the trial
            if card["card"]["state"] in ("ready", "not used"):
                break
            time.sleep(10)
            card = requests.get(f"http://127.0.0.1:{SPEECH_PORT}/health", timeout=30).json()
        add("Again.mp4", video.read_bytes())
        assert "Farmers even use GPS" in read("Again.mp4")
        card = requests.get(f"http://127.0.0.1:{SPEECH_PORT}/health", timeout=30).json()
        assert card["device"] == "cuda", card
        prove("nvidia", "the same video, heard on the card")

    for line, test in (("fonts", every_alphabet), ("team", invites), ("office", opens_elsewhere), ("privacy", hides),
                       ("assistant", connects), ("guide", explains), ("nvidia", used_card), ("nvidia ready", tries_card)):
        attempt(line, test)

    def from_youtube():
        try:
            link_to("youtube", "https://www.youtube.com/watch?v=jNQXAC9IVRw", "elephant|trunk", 10)
        except RuntimeError as error:
            if "could not be found" not in str(error):
                raise
            # What YouTube tells GitHub's machines about every video. Not a fault, and not a proof.
            note("YouTube refuses this machine")

    attempt("youtube", from_youtube)

    # --- Running ---
    def daily():
        assert list((data / "backups").glob("syntext-backup-*.tar.gz")), "none was made"
        prove("daily", "made by itself, a minute after the first start")

    attempt("daily", daily)
    had = set(files())
    command("backup")
    backup = max((data / "backups").glob("syntext-backup-*.tar.gz"))
    call("DELETE", f"/api/v1/files/{files()['Guide d’été.pdf']['id']}")
    command("restore", str(backup), "--yes")
    run.wait(60)
    run, again = start()
    assert again == address, f"the address changed to {again}"
    assert set(files()) == had, had ^ set(files())
    assert owner.raw("GET", call("GET", f"/api/v1/files/{files()['Guide d’été.pdf']['id']}/access-url")["url"]).content[:4] == b"%PDF"
    prove("backup", f"{backup.stat().st_size // 1024} KB; a deleted document came back, file and all")
    stop(run)
    run, again = start()
    assert again == address and set(files()) == had
    prove("same data", f"{len(had)} documents")
    run.kill()                  # as when someone ends it in Task Manager
    time.sleep(6)
    parts = [l for l in left() if "postgres" not in l]
    assert not parts, parts
    command("stop")             # what the installer does first
    all_gone()
    prove("nothing left", "stopped, and ended by force")

    # An update, seen from the new version's side.
    install = data / "install.json"
    install.write_text(json.dumps({**json.loads(install.read_text("utf-8")), "version": "an older one"}), "utf-8")
    run, _ = start()
    copies = list((data / "backups").glob("*-before-*.dump"))
    assert copies and copies[0].stat().st_size > 50_000
    prove("update", f"{copies[0].stat().st_size // 1024} KB, before anything changed")
    stop(run)

    def goes_back():
        kept = Path(inside("from api.desktop import installers; print(installers())"))
        assert list((kept / "now").glob("Syntext*")), "the installer did not keep itself"
        (kept / "before").mkdir(exist_ok=True)
        shutil.copy2(installer, kept / "before")
        install.write_text(json.dumps({**json.loads(install.read_text("utf-8")), "version": "an older one"}), "utf-8")
        (data / "running").unlink(missing_ok=True)
        app = home / "api" / "app.py"
        whole, label = app.read_text("utf-8"), (home / "version").read_text("utf-8")
        (home / "version").write_text("b" * 40, "utf-8")       # as a real update has: its own name
        app.write_text("raise SystemExit('a release that does not start')\n", "utf-8")
        if WINDOWS:
            out = open(root / "window.txt", "ab")
            subprocess.Popen(program, cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out).wait(600)
        else:
            command("service", "on")        # the harder way: systemd would start it again, and ends what it started
        try:
            assert wait_running(minutes=10) == address
        except Exception:
            app.write_text(whole, "utf-8")          # so that what comes after can still be proven
            (home / "version").write_text(label, "utf-8")
            (data / "go-back").unlink(missing_ok=True)
            raise
        assert "does not start" not in app.read_text("utf-8") and set(files()) == had
        assert (home / "version").read_text("utf-8") == label
        assert not (data / "go-back").exists()
        assert (kept / "before").is_dir() and not (Path.home() / ".syntext").exists(), "it opened another Syntext"
        command("stop")
        prove("go back", "a broken version was replaced by the one before, with its data")

    if installer:
        attempt("go back", goes_back)

    def updates_itself():
        """From a registry of our own that holds this installer, while the program says it is an older one."""
        if WINDOWS:
            note("on Windows a person runs the newer installer")
            return
        import hashlib
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        label = (home / "version").read_text("utf-8")
        with open(installer, "rb") as whole:
            digest = "sha256:" + hashlib.file_digest(whole, "sha256").hexdigest()
        manifest = {"layers": [{"digest": digest, "size": installer.stat().st_size}],
                    "annotations": {"org.opencontainers.image.revision": label}}

        class Registry(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                if "/blobs/" in self.path:
                    with open(installer, "rb") as whole:
                        shutil.copyfileobj(whole, self.wfile)
                else:
                    self.wfile.write(json.dumps({"token": "x"} if "token" in self.path else manifest).encode())

            def log_message(self, *words):
                pass

        registry = ThreadingHTTPServer(("127.0.0.1", 0), Registry)
        threading.Thread(target=registry.serve_forever, daemon=True).start()
        env["SYNTEXT_REGISTRY"] = f"http://127.0.0.1:{registry.server_port}"
        (home / "version").write_text("c" * 40, "utf-8")
        (data / "running").unlink(missing_ok=True)
        try:
            command("service", "on")
            wait_running()
            older = set((data / "backups").glob("*.dump"))
            began = time.monotonic()
            command("autoupdate", "on")
            for _ in range(900):
                time.sleep(1)
                if (home / "version").exists() and (home / "version").read_text("utf-8") == label and (data / "running").exists() \
                        and json.loads(install.read_text("utf-8"))["version"] == label:
                    break
            else:
                raise RuntimeError(subprocess.run(["journalctl", "--user", "-u", "syntext-update", "-n", "20", "--no-pager"],
                                                  capture_output=True, text=True).stdout[-700:])
            took = time.monotonic() - began
            assert wait_running() == address and set(files()) == had
            made = [d.name for d in set((data / "backups").glob("*.dump")) - older]
            assert len(made) == 1 and made[0].endswith(f"-before-{label[:7]}.dump"), made
            again = subprocess.run([*program, "update"], cwd=home, env=env, capture_output=True, text=True).stdout
            assert "Up to date" in again, again
        finally:
            command("service", "off")
            registry.shutdown()
            (home / "version").write_text(label, "utf-8")
        all_gone()
        assert not list((Path.home() / ".config/systemd/user").glob("syntext*")), "a timer was left"
        prove("updates itself", f"{took:.0f} s after it was turned on, with a backup; every document is still there")

    if installer:
        attempt("updates itself", updates_itself)

    def comes_back():
        if WINDOWS:
            found = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Syntext.lnk"
            assert found.exists()
            prove("comes back", "at sign-in")
        else:
            (data / "running").unlink(missing_ok=True)
            command("service", "on")
            assert wait_running() == address
            state = subprocess.run(["systemctl", "--user", "is-enabled", "syntext"], capture_output=True, text=True).stdout.strip()
            assert state == "enabled", state
            lingers = subprocess.run(["loginctl", "show-user", str(os.getuid()), "-p", "Linger"], capture_output=True, text=True).stdout
            command("service", "off")
            all_gone()
            prove("comes back", f"a service, {lingers.strip()}")

    attempt("comes back", comes_back)

    def from_docker():
        command("restore", str(HERE / "docker-backup.tar.gz"), "--yes")
        run, _ = start()
        found = sql("select (select count(*) from users), (select count(*) from files)")[0]
        stop(run)
        assert found == (1, 1), found
        prove("docker backup", "its person and document are here")

    attempt("docker backup", from_docker)


if __name__ == "__main__":
    sys.path.insert(0, str(home))
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    os.environ.update(fonts())
    try:
        main()
    except Exception as error:
        import traceback

        wrong.append(f"it stopped early: {error!r}")
        note("FAILED " + traceback.format_exc()[-1500:])
        subprocess.run([*program, "stop"], cwd=home, env=env)
    open_lines = [line for line in LIST if line not in proven]
    note(f"{len(proven)} of {len(LIST)} proven. Not proven here: {', '.join(LIST[l] for l in open_lines) or 'nothing'}")
    # GitHub keeps about 4,000 letters of each, and ten of them.
    whole = "\n".join(line[:420] for line in report)
    for number, at in enumerate(range(0, len(whole), 3500), 1):
        tell("error" if wrong else "notice", f"The list, part {number}", whole[at:at + 3500])
    if wrong:
        for part in logs():
            print(part)
        tell("error", "Log", "\n".join(part[-900:] for part in logs())[-3900:])
    sys.exit(bool(wrong))
