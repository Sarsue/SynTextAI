"""Uses an installed Syntext the way a person does, and says what happened.

    <Syntext>\\python\\python.exe windows\\check.py <Syntext folder> <a PDF> <question> <page words> <answer words>

Run by .github/workflows/windows.yml on a machine that has never seen Syntext:
start it, set up a company, add the PDF, ask, stop it, start it again. The AI
models are local ones (Ollama), so no key is needed.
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

home, pdf, question, expected = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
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
report = []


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
    for name in ("database", "app", "worker"):
        log = data / "logs" / f"{name}.log"
        if log.exists():
            if name == "database":
                parts.append("--- database\n" + log.read_text("utf-8", "replace")[-700:])
                continue
            lines = [l for l in log.read_text("utf-8", "replace").splitlines() if not re.search("GET /|DEBUG|utcnow|TIMING", l)]
            parts.append(f"--- {name}\n" + "\n".join(lines)[-2500:])
    return parts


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

    with open(pdf, "rb") as file:
        call("POST", f"/api/v1/files?workspace_id={workspace}", files={"files": ("Guide d’été.pdf", file)})
    for _ in range(400):
        item = call("GET", f"/api/v1/files?workspace_id={workspace}")["items"][0]
        status = item.get("status") or item.get("processing_status")
        if status in ("processed", "failed"):
            break
        time.sleep(3)
    note(f"PDF {status}: {sql('select count(*) from segments')[0][0]} pages, {sql('select count(*) from chunks')[0][0]} passages")
    assert status == "processed"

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
    note(f"answer: {answer[:900]}")
    assert re.search(expected, answer, re.I), f"the answer does not say {expected!r}"
    assert "#page=" in answer, "the answer has no page to check"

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
