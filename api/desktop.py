"""Syntext as an app on one computer, without Docker.

    python -m api.desktop          start Syntext and open it in the browser
    python -m api.desktop stop     stop it (documents and data stay)

WHY THIS EXISTS

Osas, 2026-12-22: "i want a docker free app". Docker is the step that loses
people: a second program to install, that larger companies must pay for, before
Syntext has done anything. This runs what docker-compose.selfhost.yml runs, as
plain programs: the database, the schema step, the worker and the app.

- The database is the official PostgreSQL with pgvector, which the installer puts
  in postgres/ beside the code (SYNTEXT_POSTGRES names another folder). It
  answers only this computer, with a password made on the first start. The
  ready-made package on PyPI, pixeltable-pgserver, was tried first: its pgvector
  is built for new processors and crashes on others ("Illegal instruction",
  2026-12-23), so the installer builds pgvector itself, for any processor.
- There is no Redis. The worker asks the database every second, and tells the
  app over HTTP (api/core/events.py has always been able to).
- The app and the worker end when this program does, however it ends: each
  watches it (run_part).

Everything lives in one folder: %LOCALAPPDATA%\\Syntext on Windows, or
SYNTEXT_DATA. A .env there overrides any setting, as it does with Docker.
"""
from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

CODE = Path(__file__).resolve().parent.parent       # the folder that holds api/
WINDOWS = os.name == "nt"
LOG_LIMIT = 10 * 1024 * 1024
BACKUPS_KEPT = 3

# What docker-compose.selfhost.yml sets for a fresh install.
DEFAULTS = {
    "INFERENCE_BASE_URL": "https://api.deepinfra.com/v1/openai",
    "DO_EMBEDDINGS_URL": "https://api.deepinfra.com/v1/openai",
    "MODEL_CHAT_ID": "openai/gpt-oss-20b",
    "MODEL_EMBEDDING_ID": "Qwen/Qwen3-Embedding-0.6B",
    "POLL_INTERVAL": "1",
    # One computer that is also doing other things: one document at a time.
    "INGEST_CONCURRENCY": "1",
}


def data_folder() -> Path:
    if os.getenv("SYNTEXT_DATA"):
        return Path(os.environ["SYNTEXT_DATA"]).resolve()
    if WINDOWS:
        return Path(os.environ["LOCALAPPDATA"]) / "Syntext" / "data"
    return Path.home() / ".syntext"


def version() -> str:
    """The commit this was built from (windows/build.ps1); empty in a checkout."""
    label = CODE / "version"
    return label.read_text("utf-8").strip() if label.exists() else ""


def say(text: str) -> None:
    print(text, flush=True)


def _hidden() -> Dict[str, Any]:
    """No black window per program, and none of them hears this one's Ctrl+C."""
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def free_port(wanted: int) -> int:
    """wanted, or the next one nothing on this computer uses."""
    for port in range(wanted, wanted + 200):
        with socket.socket() as answer, socket.socket() as bind:
            answer.settimeout(0.3)
            if answer.connect_ex(("127.0.0.1", port)) == 0:
                continue
            if not WINDOWS:     # a port closed a moment ago is free, which Windows assumes
                bind.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                bind.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No free port between {wanted} and {wanted + 200}.")


def plain(path: Path) -> str:
    """A path PostgreSQL can read. On Windows its programs take names in the
    computer's old alphabet, so C:\\Users\\José can fail; Windows keeps a short
    form in plain letters (C:\\Users\\JOS~1) for programs like these."""
    if not WINDOWS or str(path).isascii():
        return str(path)
    import ctypes

    short = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.kernel32.GetShortPathNameW(str(path), short, 1024) and short.value.isascii():
        return short.value
    return str(path)


class Settings:
    """What this install chose on its first start: its address and the database password."""

    def __init__(self, folder: Path):
        self.path = folder / "install.json"
        self.values: Dict[str, Any] = json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}

    def keep(self, **values: Any) -> None:
        self.values.update(values)
        fresh = self.path.with_suffix(".new")
        fresh.write_text(json.dumps(self.values, indent=2), "utf-8")
        if not WINDOWS:
            fresh.chmod(0o600)
        os.replace(fresh, self.path)


class Database:
    """The PostgreSQL that comes with Syntext."""

    def __init__(self, folder: Path, logs: Path, settings: Settings):
        self.bin = Path(os.getenv("SYNTEXT_POSTGRES") or CODE / "postgres") / "bin"
        self.folder, self.log, self.settings = folder, logs / "database.log", settings

    def run(self, program: str, *args: str, check: bool = True, **env: str) -> int:
        # To a file, never a pipe: the server keeps whatever pg_ctl was given,
        # and waiting for that pipe to close would wait for ever.
        with open(self.log, "ab") as log:
            done = subprocess.run([plain(self.bin / (program + (".exe" if WINDOWS else ""))), *args], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                  env={**os.environ, **env}, timeout=180, **_hidden())
        if check and done.returncode:
            raise RuntimeError(f"The database did not start ({program}). The reason is in {self.log}.")
        return done.returncode

    def create(self) -> None:
        if (self.folder / "PG_VERSION").exists():
            return
        password = secrets.token_urlsafe(24)
        self.settings.keep(database_password=password)
        fresh = self.folder.with_name("database.new")
        _remove(fresh)          # a first start that was cut short
        secret = self.folder.with_name("first-password")
        secret.write_text(password, "utf-8")
        fresh.mkdir()           # the short form exists once the folder does
        try:
            self.run("initdb", "-D", plain(fresh), "-U", "syntext", "-E", "UTF8", "--auth=scram-sha-256",
                     f"--pwfile={plain(secret)}", *LOCALE)
        finally:
            secret.unlink()
        with open(fresh / "postgresql.conf", "a", encoding="utf-8") as conf:
            conf.write("\ninclude_if_exists = 'syntext.conf'\n")
        os.replace(fresh, self.folder)

    def start(self) -> int:
        self.create()
        self.stop()             # one left running when the computer or Syntext was cut off
        port = free_port(54329)
        (self.folder / "syntext.conf").write_text(
            f"listen_addresses = '127.0.0.1'\nport = {port}\nunix_socket_directories = ''\n"
            "shared_buffers = 128MB\nmax_connections = 60\n", "utf-8")
        self.run("pg_ctl", "-D", plain(self.folder), "-w", "-t", "120", "start")
        return port

    def ready(self, port: int) -> None:
        """The database Syntext uses, inside the server."""
        import psycopg2

        link = psycopg2.connect(host="127.0.0.1", port=port, user="syntext", dbname="postgres",
                                password=self.settings.values["database_password"])
        link.autocommit = True
        with link.cursor() as cursor:
            cursor.execute("select 1 from pg_database where datname = 'syntextai'")
            if not cursor.fetchone():
                cursor.execute("create database syntextai")
        link.close()

    def back_up(self, port: int, folder: Path, name: str) -> None:
        """Everything but the files people added, which updates never change."""
        folder.mkdir(exist_ok=True)
        fresh = folder / "unfinished"
        self.run("pg_dump", "-h", "127.0.0.1", "-p", str(port), "-U", "syntext", "-Fc", "-f", f"{plain(folder)}/{fresh.name}", "syntextai",
                 PGPASSWORD=self.settings.values["database_password"])
        os.replace(fresh, folder / f"{time.strftime('%Y-%m-%d-%H%M%S')}-before-{name}.dump")
        for old in sorted(folder.glob("*.dump"))[:-BACKUPS_KEPT]:
            old.unlink()

    def stop(self) -> None:
        if (self.folder / "postmaster.pid").exists():
            self.run("pg_ctl", "-D", plain(self.folder), "-m", "fast", "-w", "-t", "30", "stop", check=False)


# Upper and lower case outside English need a real locale: with "C", a search
# for "École" would not find "école".
LOCALE = ["--locale=en-US"] if WINDOWS else ["--locale=C.UTF-8"]


def _remove(folder: Path) -> None:
    import shutil

    if folder.exists():
        shutil.rmtree(folder)


def environment(folder: Path, port: int, database_port: int, settings: Settings) -> Dict[str, str]:
    from dotenv import dotenv_values

    env = {**os.environ, **DEFAULTS}
    # An empty line means "off", except where Syntext cannot do without a value.
    env.update({k: v or DEFAULTS.get(k, "") for k, v in dotenv_values(folder / ".env").items()})
    models = CODE / "models"
    if models.is_dir():         # the installer puts them there; a checkout uses its own
        env.update(DOCLING_ARTIFACTS_PATH=str(models / "docling"), HF_HOME=str(models / "hf"), HF_HUB_OFFLINE="1")
    tesseract = CODE / "tesseract"
    if tesseract.is_dir():
        env.update(PATH=f"{tesseract}{os.pathsep}{env.get('PATH', '')}", TESSDATA_PREFIX=str(tesseract / "tessdata"))
    env.update(
        DATABASE_HOST="127.0.0.1", DATABASE_PORT=str(database_port), DATABASE_NAME="syntextai",
        DATABASE_USER="syntext", DATABASE_PASSWORD=settings.values["database_password"], DATABASE_SSLMODE="disable",
        SYNTEXT_DESKTOP="1", SYNTEXT_RELEASE=version() or "unknown", REDIS_URL="", STORAGE_BACKEND="local", STORAGE_DIR=str(folder / "files"),
        SYNTEXT_ADDONS_DIR=str(folder / "addons"), WATCH_DIR=str(folder / "watched"),
        WORKER_HEARTBEAT_PATH=str(folder / "worker-heartbeat"),
        API_BASE_URL=f"http://127.0.0.1:{port}",
        # Windows still reads files as cp1252 unless told otherwise.
        PYTHONUTF8="1", PYTHONUNBUFFERED="1", PYTHONPATH=str(CODE),
    )
    env.setdefault("APP_URL", f"http://localhost:{port}")
    env.setdefault("CORS_ORIGINS", env["APP_URL"])
    return env


class Part:
    """The app or the worker: started, and started again if it falls over."""

    def __init__(self, name: str, args: List[str], env: Dict[str, str], logs: Path):
        self.name, self.args, self.env, self.log = name, args, env, logs / f"{name}.log"
        self.process: Optional[subprocess.Popen] = None
        self.started: List[float] = []

    def start(self) -> None:
        if self.log.exists() and self.log.stat().st_size > LOG_LIMIT:
            os.replace(self.log, self.log.with_suffix(".old.log"))
        with open(self.log, "ab") as log:
            self.process = subprocess.Popen([sys.executable, "-m", "api.desktop", "part", *self.args], cwd=CODE,
                                            env={**self.env, "SYNTEXT_STARTED_BY": str(os.getpid())},
                                            stdin=subprocess.DEVNULL if WINDOWS else subprocess.PIPE,
                                            stdout=log, stderr=log, **_hidden())
        self.started.append(time.monotonic())

    def check(self) -> None:
        if self.process.poll() is None:
            return
        if len([t for t in self.started if time.monotonic() - t < 300]) >= 5:
            raise RuntimeError(f"Syntext keeps stopping ({self.name}). The reason is in {self.log}.")
        self.start()

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            if WINDOWS:
                self.process.terminate()
            else:
                self.process.stdin.close()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(10)


def run_part(module: str, args: List[str]) -> None:
    """Inside a part: be that module, and end when the program that started it does.

    On a Mac or Linux that is a pipe from it closing. Not on Windows, where a
    read waiting on that pipe also holds up every library that looks at it while
    loading: numpy never finished, and neither did Syntext (2026-12-23)."""
    import runpy

    def watch() -> None:
        if WINDOWS:
            import ctypes

            kernel = ctypes.WinDLL("kernel32")
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            above = kernel.OpenProcess(0x00100000, False, int(os.environ["SYNTEXT_STARTED_BY"]))    # SYNCHRONIZE
            if above:
                kernel.WaitForSingleObject(above, 0xFFFFFFFF)       # for as long as it runs
        else:
            sys.stdin.buffer.read()
        # The database takes back what was not finished, and a job another run
        # can pick up is handed back when its lease ends, as after a power cut.
        os._exit(0)

    threading.Thread(target=watch, daemon=True).start()
    sys.argv = [module, *args]
    runpy.run_module(module, run_name="__main__", alter_sys=True)


def answers(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as reply:
            return json.load(reply).get("status") == "healthy"
    except (OSError, ValueError):
        return False


def running_at(folder: Path) -> Optional[str]:
    """Its address, or None. The note alone proves nothing: a power cut leaves it."""
    note = folder / "running"
    if note.exists():
        port, address = note.read_text("utf-8").split()
        if answers(int(port)):
            return address
    return None


def link(env: Dict[str, str]) -> str:
    """The setup page the first time, the app after that."""
    done = subprocess.run([sys.executable, "-m", "api.core.install"], cwd=CODE, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", timeout=120, **_hidden())
    return next((l.strip() for l in done.stdout.splitlines() if l.startswith("http")), env["APP_URL"])


def open_browser(url: str) -> None:
    if not os.getenv("SYNTEXT_NO_BROWSER"):
        webbrowser.open(url)


def start() -> int:
    folder = data_folder()
    logs, running, stop_asked = folder / "logs", folder / "running", folder / "stop"
    for each in (logs, folder / "files", folder / "addons", folder / "watched"):
        each.mkdir(parents=True, exist_ok=True)
    settings = Settings(folder)

    address = running_at(folder)
    if address:
        say("Syntext is already running.")
        open_browser(address)
        return 0
    running.unlink(missing_ok=True)
    stop_asked.unlink(missing_ok=True)

    say("Starting Syntext. The first time takes a minute or two.")
    database = Database(folder / "database", logs, settings)
    parts: List[Part] = []
    asked = threading.Event()
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):      # SIGBREAK: the window was closed, on Windows
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: asked.set())
    try:
        database_port = database.start()
        database.ready(database_port)
        # An update changes the database, so keep a copy from just before it.
        if settings.values.get("version", version()) != version():
            say("Backing up before the update.")
            database.back_up(database_port, folder / "backups", version()[:7])
        # The same address every day, for bookmarks. Another only while it is taken.
        port = free_port(int(settings.values.get("port", 3000)))
        if "port" not in settings.values:
            settings.keep(port=port)
        env = environment(folder, port, database_port, settings)
        with open(logs / "database.log", "ab") as log:
            if subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=CODE / "api", env=env,
                              stdin=subprocess.DEVNULL, stdout=log, stderr=log, **_hidden()).returncode:
                raise RuntimeError(f"The database could not be prepared. The reason is in {logs / 'database.log'}.")
        settings.keep(version=version())

        # 127.0.0.1 answers this computer only. For a team, SYNTEXT_HOST=0.0.0.0 in .env.
        parts = [Part("app", ["uvicorn", "api.app:app", "--host", env.get("SYNTEXT_HOST", "127.0.0.1"),
                              "--port", str(port)], env, logs),
                 Part("worker", ["api.workers.worker"], env, logs)]
        for part in parts:
            part.start()
        while not answers(port) and not asked.wait(0.5):
            for part in parts:
                part.check()
        if not asked.is_set():
            url = link(env)
            running.write_text(f"{port} {env['APP_URL']}", "utf-8")
            say(f"\nSyntext is running at {env['APP_URL']}\nKeep this window open. Close it to stop Syntext.")
            open_browser(url)
        while not asked.wait(1) and not stop_asked.exists():
            for part in parts:
                part.check()
        return 0
    except Exception as error:
        say(f"\n{error}" if isinstance(error, RuntimeError) else f"\nSomething went wrong: {error!r}")
        return 1
    finally:
        say("Stopping Syntext.")
        running.unlink(missing_ok=True)
        for part in parts:
            part.stop()
        database.stop()
        stop_asked.unlink(missing_ok=True)


def stop() -> int:
    folder = data_folder()
    if not running_at(folder):
        # After a crash the database can be all that is left, holding files an
        # update has to replace.
        if (folder / "database").exists():
            Database(folder / "database", folder / "logs", Settings(folder)).stop()
        (folder / "running").unlink(missing_ok=True)
        say("Syntext is not running.")
        return 0
    (folder / "stop").write_text("", "utf-8")
    for _ in range(120):
        if not (folder / "stop").exists():
            say("Syntext has stopped. Your documents and data stay.")
            return 0
        time.sleep(0.5)
    say("Syntext did not stop. Restart the computer, then start it again.")
    return 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["part"]:
        run_part(sys.argv[2], sys.argv[3:])
    else:
        sys.exit(stop() if sys.argv[1:] == ["stop"] else start())
