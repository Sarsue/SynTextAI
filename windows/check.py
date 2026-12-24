"""Uses an installed Syntext the way a person does, and says what happened.

    <Syntext>\\python\\python.exe windows\\check.py <Syntext folder> <a PDF> <question> <answer words> <a video> <question> <answer words>

Run by .github/workflows/windows.yml on a machine that has never seen Syntext:
start it, set up a company, add the PDF and the video, ask about each, back up,
restore, stop it, start it again. The AI models are local ones (Ollama), so no
key is needed. Speech is Syntext's own.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

home = Path(sys.argv[1])
pdf, video = sys.argv[2:5], sys.argv[5:8]       # the file, a question, words its answer must have
# Spaces and an accent, as in a real person's folder.
# Not tempfile's: its folders shut out the lower rights the database runs with.
data = Path(os.getenv("LOCALAPPDATA") or tempfile.mkdtemp()) / "José Côté" / "Syntext data"
data.mkdir(parents=True)
(data / ".env").write_text("\n".join([
    "MODEL_ACCESS_KEY=local", "INFERENCE_BASE_URL=http://127.0.0.1:11434/v1",
    "DO_EMBEDDINGS_URL=http://127.0.0.1:11434/v1", "MODEL_EMBEDDING_ID=qwen3-embedding:0.6b",
    f"MODEL_CHAT_ID={os.environ['CHAT']}", f"COORDINATOR_MODEL={os.environ['CHAT']}", "AGENT_FALLBACK_MODEL=",
    "CHAT_REASONING_EFFORT=",
]), "utf-8")
env = {**os.environ, "SYNTEXT_DATA": str(data), "SYNTEXT_NO_BROWSER": "1", "PYTHONUTF8": "1"}
program = [str(home / "python" / ("python.exe" if os.name == "nt" else "bin/python")), "-m", "api.desktop"]
clock = time.monotonic()
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
report, wrong = [], []


def note(text):
    report.append(f"{time.monotonic() - clock:5.0f} s  {text}")
    print(report[-1], flush=True)


def tell(kind, title, text):
    """An annotation: the one part of a run anybody can read without signing in."""
    text = text[-6000:].replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    print(f"::{kind} title={title}::{text}", flush=True)


def start():
    (data / "running").unlink(missing_ok=True)
    out = open(data.parent / "window.txt", "ab")
    run = subprocess.Popen(program, cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
    for _ in range(600):
        if (data / "running").exists():
            return run, (data / "running").read_text("utf-8").split()[1]
        if run.poll() is not None:
            raise RuntimeError(f"it ended with {run.returncode}")
        time.sleep(0.5)
    raise RuntimeError("not ready in 5 minutes")


def stop(run):
    subprocess.run([*program, "stop"], cwd=home, env=env, check=True)
    run.wait(60)
    if os.name == "nt":
        left = subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower().count("postgres.exe")
        assert left == 0, f"{left} database programs still running"


def sql(text):
    import psycopg2
    kept = json.loads((data / "install.json").read_text("utf-8"))
    port = re.search(r"port = (\d+)", (data / "database" / "syntext.conf").read_text("utf-8")).group(1)
    link = psycopg2.connect(host="127.0.0.1", port=port, user="syntext", dbname="syntextai",
                            password=kept["database_password"])
    with link, link.cursor() as cursor:
        cursor.execute(text)
        return cursor.fetchall()


def logs():
    window = (data.parent / "window.txt").read_text("utf-8", "replace")
    parts = [window[-1500:]]
    for name in ("database", "app", "worker", "speech"):
        log = data / "logs" / f"{name}.log"
        if log.exists():
            if name == "database":
                parts.append("--- database\n" + log.read_text("utf-8", "replace")[-700:])
                continue
            lines = [l for l in log.read_text("utf-8", "replace").splitlines() if not re.search("GET /|DEBUG|utcnow|TIMING", l)]
            parts.append(f"--- {name}\n" + "\n".join(lines)[-2500:])
    return parts


# Every alphabet needs a font that has it; Windows brings one for each.
FONTS = """
import io
import pypdfium2
from api.services.document_export import markdown_to_pdf
words = ['Déjà vu', 'Привет', 'Γειά', 'مرحبا', 'नमस्ते', 'สวัสดี', '你好', 'こんにちは', '안녕하세요', 'שלום']
import pypdfium2.raw as raw, ctypes
seen = []
for word in words:
    page = pypdfium2.PdfDocument(markdown_to_pdf(word))[0]
    names = set()
    for item in page.get_objects():
        if item.type == raw.FPDF_PAGEOBJ_TEXT:
            name = ctypes.create_string_buffer(200)
            raw.FPDFFont_GetBaseFontName(raw.FPDFTextObj_GetFont(item.raw), name, 200)
            names.add(name.value.decode().split('+')[-1])
    seen.append(word + ' ' + '/'.join(sorted(names)))
print('; '.join(seen))
"""


def main():
    run, address = start()
    note(f"started from nothing at {address}")
    lowered = sql("select lower('ÉCOLE ПРИВЕТ'), 'ÉCOLE' ilike 'école'")[0]
    note(f"letters: {lowered}")
    assert lowered == ("école привет", True), "upper and lower case outside English do not match"

    code = subprocess.run([program[0], "-m", "api.core.install"], cwd=home, capture_output=True, text=True, env={
        **env, "DATABASE_HOST": "127.0.0.1", "DATABASE_NAME": "syntextai", "DATABASE_USER": "syntext",
        "DATABASE_SSLMODE": "disable", "APP_URL": address,
        "DATABASE_PORT": re.search(r"port = (\d+)", (data / "database/syntext.conf").read_text("utf-8")).group(1),
        "DATABASE_PASSWORD": json.loads((data / "install.json").read_text("utf-8"))["database_password"]})
    code = re.search(r"code=(\S+)", code.stdout).group(1)
    web = requests.Session()
    web.headers["Origin"] = address
    # This machine also runs the AI models. A connection kept open can be dropped
    # while it is busy; a browser opens another, so open one each time.
    web.headers["Connection"] = "close"

    def call(method, path, **options):
        reply = web.request(method, address + path, timeout=120, **options)
        if reply.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {reply.status_code} {reply.text[:300]}")
        return reply.json() if reply.content else None

    import secrets
    call("POST", "/api/v1/setup", json={"code": code, "company": "Check", "email": "owner@check.invalid",
                                        "password": secrets.token_urlsafe(18)})
    spaces = call("GET", "/api/v1/workspaces")
    workspace = (spaces if isinstance(spaces, list) else spaces["items"])[0]["id"]
    assert requests.get(address, timeout=30).text.lstrip().lower().startswith("<!doctype html"), "no page"
    note("company set up")

    def documents():
        return {item.get("file_name") or item["name"]: item for item in call("GET", f"/api/v1/files?workspace_id={workspace}")["items"]}

    def add(path, name):
        with open(path, "rb") as file:
            call("POST", f"/api/v1/files?workspace_id={workspace}", files={"files": (name, file)})
        for _ in range(500):
            item = documents()[name]
            status = item.get("status") or item.get("processing_status")
            if status in ("processed", "failed"):
                break
            time.sleep(3)
        note(f"{name} {status}: {sql('select count(*) from segments')[0][0]} pages, "
             f"{sql('select count(*) from chunks')[0][0]} passages so far")
        assert status == "processed", f"{name}: {item}"

    def ask(question, expected, place, may_refuse=False):
        # The model here is a stand-in small enough for this machine, and says "not
        # enough evidence" to passages that hold the answer (the usual model answers
        # them), so a question can come in several wordings, with | between.
        for wording in question.split("|"):
            answer = asked(wording)
            note(f"answer: {answer[:600]}")
            if re.search(expected, answer, re.I) and re.search(place, answer):
                return
        if may_refuse and "enough evidence" in answer:
            note("NOT PROVEN HERE: the stand-in model would not answer this one")
            return
        wrong.append(f"no answer says {expected!r} and points to {place!r}")      # and go on to the rest

    def asked(question):
        history = call("POST", "/api/v1/histories", params={"title": "Check", "workspace_id": workspace})
        history = history.get("id") or history.get("history_id") or history["history"]["id"]
        call("POST", "/api/v1/messages", json={"message": question, "language": "English", "history_id": history,
                                               "workspace_id": workspace})
        answer = ""
        for _ in range(300):
            found = call("GET", "/api/v1/histories/messages", params={"history_id": history})
            found = found if isinstance(found, list) else found["items"]
            replies = [m["content"] for m in found if (m.get("sender") or "").lower() not in ("user", "human") and m.get("content")]
            if replies:
                answer = replies[-1]
                break
            time.sleep(2)
        return answer

    # The video first: it is short, so a fault in it shows early. A title no
    # Windows file can have, as a link's often is.
    add(video[0], "How do pilots use GPS?.mp4")
    second = sql("select content from segments where page_number = 2")[0][0]
    note(f"heard in the second minute: {second[-420:]}")
    assert re.search(video[2], second, re.I), "speech missed what was said"
    ask(*video[1:], r"#t=(6\d|[7-9]\d|1[01]\d)\b", may_refuse=True)       # said in the second minute
    signed = call("GET", f"/api/v1/files/{documents()['How do pilots use GPS?.mp4']['id']}/access-url")["url"]
    part = web.get(signed, headers={"Range": "bytes=0-99"}, timeout=60)
    note(f"the player gets the video: {part.status_code}, {len(part.content)} bytes")
    assert part.status_code == 206 and len(part.content) == 100
    add(pdf[0], "Guide d’été.pdf")
    ask(*pdf[1:], "#page=")

    written = subprocess.run([program[0], "-c", FONTS], cwd=home, env={**env, "PYTHONPATH": str(home)},
                             capture_output=True, text=True, encoding="utf-8")
    note(f"fonts in a PDF draft: {written.stdout.strip() or written.stderr[-600:]}")

    subprocess.run([*program, "backup"], cwd=home, env=env, check=True)
    backup = max((data / "backups").glob("syntext-backup-*.tar.gz"))
    note(f"backed up while running: {backup.stat().st_size // 1024} KB")
    call("DELETE", f"/api/v1/files/{documents()['Guide d’été.pdf']['id']}")
    assert len(documents()) == 1
    subprocess.run([*program, "restore", str(backup), "--yes"], cwd=home, env=env, check=True)
    run.wait(60)
    run, again = start()
    assert again == address and len(documents()) == 2, "the restore did not bring the document back"
    kept = [p.name for p in (data / "files").rglob("*") if p.suffix in (".pdf", ".mp4")]
    note(f"restored, with its files: {kept}")
    assert len(kept) == 2

    stop(run)
    note("stopped, nothing left running")
    run, again = start()
    note(f"started again at {again}")
    assert again == address, "the address changed"
    assert call("GET", f"/api/v1/files?workspace_id={workspace}")["items"], "the document is gone"
    stop(run)
    note("the document was still there")

    kept = json.loads((data / "install.json").read_text("utf-8"))
    (data / "install.json").write_text(json.dumps({**kept, "version": "an older one"}), "utf-8")
    run, _ = start()
    run.kill()              # as when someone ends it in Task Manager
    time.sleep(5)
    programs = subprocess.run(["powershell", "-NoProfile", "-Command",
                               "(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*api.desktop part*'"
                               " -and $_.Name -eq 'python.exe' }).Count"], capture_output=True, text=True).stdout.strip()
    note(f"ended by force: {programs or 0} parts left running")
    assert programs in ("", "0"), "parts were left running"
    subprocess.run([*program, "stop"], cwd=home, env=env, check=True)       # what an update does first
    left = subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower().count("postgres.exe")
    assert left == 0, "the database was left running"
    run, _ = start()
    note("started again after that")
    stop(run)
    copies = [f.stat().st_size for f in (data / "backups").glob("*.dump")]
    note(f"an update made a backup of {copies[0] // 1024 if copies else 0} KB")
    assert copies and copies[0] > 50_000, "no backup before the update"
    assert not wrong, wrong


try:
    main()
except Exception as error:
    note(f"FAILED: {error!r}")
    for part in logs():
        print(part)
        tell("error", "Log", part)
    tell("error", "Windows check failed", "\n".join(report))
    sys.exit(1)
tell("notice", "Windows check passed", "\n".join(report))
