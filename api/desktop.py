"""Syntext as an app on one computer, without Docker.

    python -m api.desktop          start Syntext and open it in the browser
    python -m api.desktop stop     stop it (documents and data stay)
    python -m api.desktop backup   everything in one dated file, while it runs or not
    python -m api.desktop restore [file]    put one of those back
    python -m api.desktop service on|off    Linux: run in the background, from when the computer starts
    python -m api.desktop update            Linux: install a newer release, if there is one (api/desktop_updates.py)
    python -m api.desktop autoupdate on|off Linux: do that every 5 minutes, for a server
    python -m api.desktop link              its address, or the private setup link until setup is done
    python -m api.desktop uninstall         Linux: remove the program; documents and data stay

WHY THIS EXISTS

Osas, 2026-12-22: "i want a docker free app". Docker is the step that loses
people: a second program to install, that larger companies must pay for, before
Syntext has done anything. This runs what docker-compose.selfhost.yml runs, as
plain programs: the database, the schema step, the worker, the app and speech.

- The database is the official PostgreSQL with pgvector, which the installer puts
  in postgres/ beside the code (SYNTEXT_POSTGRES names another folder). It
  answers only this computer, with a password made on the first start. The
  ready-made package on PyPI, pixeltable-pgserver, was tried first: its pgvector
  is built for new processors and crashes on others ("Illegal instruction",
  2026-12-23), so the installer builds pgvector itself, for any processor.
- On Linux, Valkey (Redis under its free licence) comes with it, for what the
  redis container does: the homepage demo's queue, answers kept for a repeated
  question, and work announced at once. It has no Windows version, and there the
  worker asks the database every second and tells the app over HTTP
  (api/core/events.py has always been able to).
- database.conf in the data folder is the owner's: PostgreSQL's own settings,
  such as how much memory it may use, kept over restarts and updates.
- Speech (speech/app.py) is one more program. Its model, 1.6 GB, is downloaded
  when the first recording is added, so people with only documents never wait.
- The app, the worker and speech end when this program does, however it ends:
  each watches it (run_part).
- An update that does not start goes back by itself: the installer of the version
  before is kept (installers()), and run again with its database put back.
- A backup is the file `./syntext backup` writes: the same parts, the same names.

Everything lives in one folder: %LOCALAPPDATA%\\Syntext on Windows, or
SYNTEXT_DATA. A .env there overrides any setting, as it does with Docker.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

CODE = Path(__file__).resolve().parent.parent       # the folder that holds api/
WINDOWS = os.name == "nt"
LOG_LIMIT = 10 * 1024 * 1024
BACKUPS_KEPT = 3
UPDATE_MINUTES = 10     # for a new version to answer, before the one before is put back
GOING_BACK = 3          # how start() ends then: a service must not start this version again

# What docker-compose.selfhost.yml sets for a fresh install.
DEFAULTS = {
    "INFERENCE_BASE_URL": "https://api.deepinfra.com/v1/openai",
    "DO_EMBEDDINGS_URL": "https://api.deepinfra.com/v1/openai",
    "MODEL_CHAT_ID": "openai/gpt-oss-20b",
    "MODEL_EMBEDDING_ID": "Qwen/Qwen3-Embedding-0.6B",
    "POLL_INTERVAL": "1",
    # One computer that is also doing other things: one document at a time.
    "INGEST_CONCURRENCY": "1",
    # The first recording also waits for the model to download.
    "SPEECH_WINDOW_TIMEOUT_S": "7200",
}
FIRST_ENV = """\
# Settings for this Syntext. Save this file, then close Syntext and open it again.
# Every setting is listed under Configuration on the /docs page. For example:
#
# WATCH_FOLDER=C:\\Users\\you\\OneDrive
# DAILY_BACKUPS=7
"""
FIRST_DATABASE_CONF = """\
# PostgreSQL's settings for this Syntext, one per line. Restart Syntext to use them.
# What each one does: https://www.postgresql.org/docs/17/runtime-config.html
# Its address and port are Syntext's to choose. For example, on a server with 16 GB:
#
# shared_buffers = 2GB
# effective_cache_size = 10GB
# log_min_duration_statement = 200ms
"""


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
            raise RuntimeError(f"The database reported a problem ({program}). The reason is in {self.log}.")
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
            # The last word on a setting wins: theirs over the first line, ours over theirs.
            "shared_buffers = 128MB\nmax_connections = 60\ninclude_if_exists = '../database.conf'\n"
            f"listen_addresses = '127.0.0.1'\nport = {port}\nunix_socket_directories = ''\n", "utf-8")
        try:
            self.run("pg_ctl", "-D", plain(self.folder), "-w", "-t", "120", "start")
        except RuntimeError as error:
            theirs = self.folder.with_name("database.conf")
            if theirs.exists() and re.search(r"^\s*[^#\s]", theirs.read_text("utf-8", "replace"), re.MULTILINE):
                raise RuntimeError(f"{error} It may be a setting in {theirs}.") from None
            raise
        return port

    def port(self) -> int:
        """Where the running one answers."""
        return int(re.search(r"port = (\d+)", (self.folder / "syntext.conf").read_text("utf-8")).group(1))

    def link(self, port: int, name: str = "syntextai") -> Any:
        import psycopg2

        link = psycopg2.connect(host="127.0.0.1", port=port, user="syntext", dbname=name,
                                password=self.settings.values["database_password"])
        link.autocommit = True
        return link

    def one(self, port: int, question: str) -> Any:
        """One value, or None where the table is not there yet."""
        import psycopg2

        link = self.link(port)
        try:
            with link.cursor() as cursor:
                cursor.execute(question)
                return (cursor.fetchone() or [None])[0]
        except psycopg2.errors.UndefinedTable:
            return None
        finally:
            link.close()

    def client(self, program: str, port: int, *args: str) -> None:
        self.run(program, "-h", "127.0.0.1", "-p", str(port), "-U", "syntext", *args,
                 PGPASSWORD=self.settings.values["database_password"])

    def ready(self, port: int) -> None:
        """The database Syntext uses, inside the server."""
        link = self.link(port, "postgres")
        with link.cursor() as cursor:
            cursor.execute("select 1 from pg_database where datname = 'syntextai'")
            if not cursor.fetchone():
                cursor.execute("create database syntextai")
        link.close()

    def put_back(self, port: int, dump: Path, work: Path) -> None:
        """The database as it is in dump. One transaction: if it fails, nothing changed."""
        (work / "empty.sql").write_text("DROP SCHEMA public CASCADE;\nCREATE SCHEMA public;\n", "utf-8")
        self.run("pg_restore", "--no-owner", "--no-privileges", "-f", f"{plain(work)}/database.sql",
                 f"{plain(dump.parent)}/{dump.name}")
        try:
            self.client("psql", port, "-q", "-1", "-v", "ON_ERROR_STOP=1", "-f", f"{plain(work)}/empty.sql",
                        "-f", f"{plain(work)}/database.sql", "syntextai")
        finally:
            for name in ("empty.sql", "database.sql"):
                (work / name).unlink(missing_ok=True)

    def back_up(self, port: int, folder: Path, name: str) -> Path:
        """Everything but the files people added, which updates never change."""
        folder.mkdir(exist_ok=True)
        fresh = folder / "unfinished"
        self.client("pg_dump", port, "-Fc", "-f", f"{plain(folder)}/{fresh.name}", "syntextai")
        done = folder / f"{time.strftime('%Y-%m-%d-%H%M%S')}-before-{name}.dump"
        os.replace(fresh, done)
        for old in sorted(folder.glob("*.dump"))[:-BACKUPS_KEPT]:
            old.unlink()
        return done

    def stop(self) -> None:
        if (self.folder / "postmaster.pid").exists():
            self.run("pg_ctl", "-D", plain(self.folder), "-m", "fast", "-w", "-t", "30", "stop", check=False)


def memory_store(folder: Path, settings: Settings) -> Optional[Dict[str, str]]:
    """Valkey's settings file and address, or None where it does not come with Syntext.
    As the redis container is set: nothing on disk, and the oldest goes when it is full."""
    if not (CODE / "valkey" / "valkey-server").exists():
        return None
    if "memory_password" not in settings.values:
        settings.keep(memory_password=secrets.token_urlsafe(24))
    password, port = settings.values["memory_password"], free_port(54629)
    conf = folder / "valkey.conf"
    conf.touch(0o600)
    conf.write_text(f"bind 127.0.0.1\nport {port}\nrequirepass {password}\nsave \"\"\nappendonly no\n"
                    "maxmemory 128mb\nmaxmemory-policy allkeys-lru\n", "utf-8")
    return {"conf": str(conf), "url": f"redis://:{password}@127.0.0.1:{port}/0"}


# Upper and lower case outside English need a real locale: with "C", a search
# for "École" would not find "école".
LOCALE = ["--locale=en-US"] if WINDOWS else ["--locale=C.UTF-8"]


def _remove(folder: Path) -> None:
    if folder.exists():
        shutil.rmtree(folder)


def chosen(folder: Path) -> Dict[str, str]:
    """What this person set in .env."""
    from dotenv import dotenv_values

    # Notepad may put a mark at the start of the file. interpolate: a folder can
    # hold a $, and Windows ones hold \\ which is only special inside quotes.
    return {k: v or "" for k, v in dotenv_values(folder / ".env", encoding="utf-8-sig", interpolate=False).items()}


def environment(folder: Path, port: int, database_port: int, settings: Settings,
                speech_port: Optional[int] = None, memory_url: str = "") -> Dict[str, str]:
    env = {**os.environ, **DEFAULTS}
    # An empty line means "off", except where Syntext cannot do without a value.
    env.update({k: v or DEFAULTS.get(k, "") for k, v in chosen(folder).items()})
    models = CODE / "models"
    if models.is_dir():         # the installer puts them there; a checkout uses its own
        env.update(DOCLING_ARTIFACTS_PATH=str(models / "docling"), HF_HOME=str(models / "hf"), HF_HUB_OFFLINE="1")
    fonts = CODE / "fonts"      # Windows has its own; a Linux may have none
    if fonts.is_dir():
        env["SYNTEXT_FONTS"] = str(fonts)
    tesseract = CODE / "tesseract"
    if tesseract.is_dir():
        env.update(PATH=f"{tesseract}{os.pathsep}{env.get('PATH', '')}", TESSDATA_PREFIX=str(tesseract / "tessdata"))
    env.update(
        DATABASE_HOST="127.0.0.1", DATABASE_PORT=str(database_port), DATABASE_NAME="syntextai",
        DATABASE_USER="syntext", DATABASE_PASSWORD=settings.values["database_password"], DATABASE_SSLMODE="disable",
        SYNTEXT_DESKTOP="1", SYNTEXT_RELEASE=version() or "unknown", REDIS_URL=memory_url, STORAGE_BACKEND="local", STORAGE_DIR=str(folder / "files"),
        SYNTEXT_ADDONS_DIR=str(folder / "addons"), WATCH_DIR=env.get("WATCH_FOLDER") or str(folder / "watched"),
        WORKER_HEARTBEAT_PATH=str(folder / "worker-heartbeat"),
        API_BASE_URL=f"http://127.0.0.1:{port}",
        # Windows still reads files as cp1252 unless told otherwise.
        PYTHONUTF8="1", PYTHONUNBUFFERED="1", PYTHONPATH=str(CODE),
    )
    # A model on this computer shares its time between the batches it is given, so four at once all
    # pass the three minute limit together and a long document starts over again and again.
    if urlparse(env["DO_EMBEDDINGS_URL"]).hostname in ("localhost", "127.0.0.1", "::1"):
        env.setdefault("EMBED_CONCURRENCY", "1")
    env.setdefault("APP_URL", f"http://localhost:{port}")
    env.setdefault("CORS_ORIGINS", env["APP_URL"])
    if speech_port:
        env["SPEECH_URL"] = f"http://127.0.0.1:{speech_port}"
    return env


def speech_environment(folder: Path, env: Dict[str, str]) -> Dict[str, str]:
    """Speech keeps its model with the data, so an update does not download it again."""
    kept = folder / "speech"
    kept.mkdir(exist_ok=True)
    env = {**env, "HF_HOME": plain(kept), "HF_HUB_DISABLE_SYMLINKS": "1", "HF_HUB_DISABLE_SYMLINKS_WARNING": "1"}
    env.pop("HF_HUB_OFFLINE", None)
    if sys.platform != "darwin":        # an NVIDIA card is used once its libraries are here
        env["SPEECH_LIBRARIES_DIR"] = plain(kept) + os.sep + "nvidia"
    return env


def tell_of_card(port: int, asked: threading.Event) -> None:
    """Say in the window whether recordings use the graphics card, once that is known."""
    while not asked.wait(10):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as reply:
                card = json.load(reply)["card"]
        except (OSError, ValueError, KeyError):
            continue
        if card["state"] == "ready":
            say("Recordings now use your NVIDIA graphics card.")
            return
        if card["state"] == "not used":
            if card["why"] != "no NVIDIA card":
                say(f"Recordings use the processor. The graphics card could not be used: {card['why']}")
            return


class Part:
    """The app, the worker or speech: started, and started again if it falls over.
    program: one that is not ours (Valkey), so it cannot watch for this one's end."""

    def __init__(self, name: str, args: List[str], env: Dict[str, str], logs: Path, program: str = ""):
        self.program = program
        self.name, self.args, self.env, self.log = name, args, env, logs / f"{name}.log"
        self.process: Optional[subprocess.Popen] = None
        self.started: List[float] = []

    def start(self) -> None:
        if self.log.exists() and self.log.stat().st_size > LOG_LIMIT:
            os.replace(self.log, self.log.with_suffix(".old.log"))
        run = [self.program, *self.args] if self.program else [sys.executable, "-m", "api.desktop", "part", *self.args]
        with open(self.log, "ab") as log:
            self.process = subprocess.Popen(run, cwd=CODE, preexec_fn=_end_with_this() if self.program else None,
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
            if WINDOWS or self.program:
                self.process.terminate()
            else:
                self.process.stdin.close()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(10)


def _end_with_this() -> Any:
    """Linux: the system ends a program when the one that started it ends, however that was."""
    import ctypes

    prctl = ctypes.CDLL(None).prctl         # found here: little is safe between fork and exec
    return lambda: prctl(1, int(signal.SIGTERM))        # PR_SET_PDEATHSIG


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


def tell_link() -> int:
    """For a server, which has no browser to open the setup page in (frontend/public/install.sh)."""
    folder = data_folder()
    if not running_at(folder):
        say("Syntext is not running.")
        return 1
    settings = Settings(folder)
    port = int((folder / "running").read_text("utf-8").split()[0])
    say(link(environment(folder, port, Database(folder / "database", folder / "logs", settings).port(), settings)))
    return 0


# --- Backups -----------------------------------------------------------------------------------------------------------

def back_up(folder: Path, database: Database, port: int, keep: int = 0) -> Path:
    """Everything in this install in one file, as `./syntext backup` writes it."""
    kept, stamp = folder / "backups", time.strftime("%Y%m%d-%H%M%S")
    work = kept / "unfinished-backup"
    _remove(work)               # one that was cut short
    work.mkdir(parents=True)
    try:
        database.client("pg_dump", port, "-Fc", "--no-owner", "--no-privileges", "-f",
                        f"{plain(work)}/database.dump", "syntextai")
        with tarfile.open(work / "files.tar", "w") as files:
            for path in sorted((folder / "files").rglob("*")):
                if path.is_dir():
                    continue
                try:
                    source = open(path, "rb")
                except FileNotFoundError:
                    continue    # deleted in Syntext while this runs
                with source:
                    name = f"files/{path.relative_to(folder / 'files').as_posix()}"
                    files.addfile(files.gettarinfo(arcname=name, fileobj=source), source)
        if (folder / ".env").exists():
            shutil.copyfile(folder / ".env", work / "settings.env")
        counts = {name: database.one(port, f"select count(*) from {table}")
                  for name, table in (("companies", "organizations"), ("users", "users"), ("documents", "files"))}
        (work / "manifest.txt").write_text("".join(f"{k}={v}\n" for k, v in {
            "created": stamp, "code_commit": version()[:7] or "unknown",
            "schema_revision": database.one(port, "select version_num from alembic_version"),
            "storage": "local", **counts}.items()), "utf-8")
        with tarfile.open(work / "all.tar.gz", "w:gz", compresslevel=3) as everything:
            for name in ("manifest.txt", "settings.env", "database.dump", "files.tar"):
                if (work / name).exists():
                    everything.add(work / name, arcname=f"./{name}")
        done = kept / f"syntext-backup-{stamp}.tar.gz"
        os.replace(work / "all.tar.gz", done)
    finally:
        _remove(work)
    if not WINDOWS:             # it holds the settings, keys included
        done.chmod(0o600)
    if keep > 0:
        for old in sorted(kept.glob("syntext-backup-*.tar.gz"))[:-keep]:
            old.unlink()
    return done


def daily_backups(folder: Path, database: Database, port: int, asked: threading.Event) -> None:
    """DAILY_BACKUPS=7 in .env: one a day while Syntext runs, keeping the newest 7."""
    try:
        keep = int(chosen(folder).get("DAILY_BACKUPS") or 0)
    except ValueError:
        keep = 0
    while keep > 0 and not asked.wait(60):
        newest = max((f.stat().st_mtime for f in (folder / "backups").glob("syntext-backup-*.tar.gz")), default=0)
        if time.time() - newest > 23.5 * 3600:
            try:
                say(f"Backed up to {back_up(folder, database, port, keep)}")
            except Exception as error:
                say(f"Today's backup failed, and will be tried again in an hour: {error}")
                asked.wait(3540)


def make_backup() -> int:
    folder = data_folder()
    if not (folder / "database" / "PG_VERSION").exists():
        say("There is nothing to back up yet.")
        return 1
    database = Database(folder / "database", folder / "logs", Settings(folder))
    running = running_at(folder)
    say("Backing up the database and your documents.")
    try:
        done = back_up(folder, database, database.port() if running else database.start())
    finally:
        if not running:
            database.stop()
    say(f"\nBackup written: {done}\nIt holds your documents and settings, keys included. "
        "Keep a copy somewhere safe, on another computer.")
    return 0


def unpack(files: Path, into: Path) -> None:
    """files.tar, from this app or from Docker, into an empty folder."""
    with tarfile.open(files) as tar:
        for member in tar:
            name = member.name.removeprefix("./")
            if not member.isfile() or not name.startswith("files/"):
                continue
            name = name.removeprefix("files/")
            if WINDOWS:         # as api/core/storage_backends.py will look for it
                name = re.sub(r'[<>:"|?*\\\x00-\x1f]', "_", name)
            target = (into / name).resolve()
            if into.resolve() not in target.parents:
                raise RuntimeError("This is not a Syntext backup.")
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as source, open(target, "wb") as out:
                shutil.copyfileobj(source, out, 1024 * 1024)


def pick(folder: Path) -> Optional[Path]:
    """Which backup, when none was named."""
    found = sorted((folder / "backups").glob("syntext-backup-*.tar.gz"), reverse=True)
    if not found:
        say(f"There are no backups in {folder / 'backups'}. Put one there, then try again.")
        return None
    for number, each in enumerate(found, 1):
        say(f"  {number}  {each.name}  {each.stat().st_size / 1e6:,.0f} MB")
    typed = input("Which one? Type its number: ").strip()
    return found[int(typed) - 1] if typed.isdigit() and 0 < int(typed) <= len(found) else None


def restore(archive: Optional[Path], sure: bool = False) -> int:
    folder = data_folder()
    archive = archive or pick(folder)
    if not archive or not archive.is_file():
        say("Nothing changed.")
        return 1
    for each in (folder / "logs", folder / "files", folder / "backups"):
        each.mkdir(parents=True, exist_ok=True)
    work, fresh = folder / "backups" / "unfinished-restore", folder / "files.new"
    _remove(work)
    _remove(fresh)
    work.mkdir()
    settings = Settings(folder)
    database = Database(folder / "database", folder / "logs", settings)
    try:
        with tarfile.open(archive) as everything:
            for member in everything:
                name = member.name.removeprefix("./")
                if name in ("manifest.txt", "settings.env", "database.dump", "files.tar") and member.isfile():
                    with everything.extractfile(member) as source, open(work / name, "wb") as out:
                        shutil.copyfileobj(source, out, 1024 * 1024)
        if not (work / "database.dump").exists() or not (work / "manifest.txt").exists():
            raise RuntimeError("This is not a Syntext backup.")
        manifest = (work / "manifest.txt").read_text("utf-8")
        revision = re.search(r"^schema_revision=(\w+)", manifest, re.M)
        known = "".join(f.read_text("utf-8") for f in (CODE / "api" / "alembic" / "versions").glob("*.py"))
        if revision and not re.search(rf"""^revision(: str)? = ['"]{revision.group(1)}['"]""", known, re.M):
            raise RuntimeError("This backup comes from a newer version of Syntext. Update this one first.")
        say(f"This replaces everything in this Syntext with the backup:\n\n{manifest}")
        if not sure and input("Type RESTORE to continue: ").strip() != "RESTORE":
            say("Nothing changed.")
            return 1
        if stop():
            return 1
        fresh.mkdir()
        if (work / "files.tar").exists():
            unpack(work / "files.tar", fresh)

        port = database.start()
        database.ready(port)
        if database.one(port, "select version_num from alembic_version"):
            say("Backing up what is here now, in case you want it back.")
            say(f"  {back_up(folder, database, port)}")
        say("Restoring.")
        database.put_back(port, work / "database.dump", work)
        if (work / "files.tar").exists():
            _remove(folder / "files")
            os.replace(fresh, folder / "files")
        settings.keep(version=version())
        theirs, ours = work / "settings.env", folder / ".env"
        if theirs.exists() and (not ours.exists() or ours.read_text("utf-8-sig") == FIRST_ENV):
            shutil.copyfile(theirs, ours)
        elif theirs.exists() and theirs.read_bytes() != ours.read_bytes():
            shutil.copyfile(theirs, folder / ".env.from-backup")
            say("Your settings were kept. The backup's are beside them, in .env.from-backup.")
        say(f"\nRestored: {database.one(port, 'select count(*) from users')} people, "
            f"{database.one(port, 'select count(*) from files')} documents. Open Syntext to use it.")
        return 0
    finally:
        database.stop()
        _remove(work)
        _remove(fresh)


# --- Going back when an update does not start --------------------------------------------------------------------------

def installers() -> Path:
    """Where the installer leaves a copy of itself: now/ for this version, before/ for the last."""
    return (Path(os.environ["LOCALAPPDATA"]) / "Syntext" if WINDOWS else Path.home() / ".syntext-app") / "installer"


def make_way() -> None:
    """The installer asks this just before it replaces the program."""
    kept = installers()
    if (data_folder() / "go-back").exists() or not (kept / "now").is_dir():
        return                  # before/ is what is being installed
    _remove(kept / "before")
    os.replace(kept / "now", kept / "before")


def go_back(folder: Path, dump: Path) -> bool:
    """Install the version before again. It puts its own database back when it starts."""
    found = sorted((installers() / "before").glob("Syntext*")) if (installers() / "before").is_dir() else []
    if not found:
        say("The version before was not kept. Install it again, then use Restore Syntext.")
        return False
    (folder / "go-back").write_text(f"{dump}\n{version()}", "utf-8")
    say("The new version did not start. Going back to the version you had, with its data.")
    # On Linux through sh: a downloaded file is not marked as a program.
    run = [str(found[0]), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/OPEN=1"] if WINDOWS else ["sh", str(found[0]), "--open"]
    with open(folder / "logs" / "go-back.log", "ab") as log:
        # A service takes everything it started with it when it ends; this has to outlive it.
        apart = ["systemd-run", "--user", "--collect", "--quiet", f"--setenv=SYNTEXT_DATA={folder}",
                 f"--setenv=SYNTEXT_NO_BROWSER={os.getenv('SYNTEXT_NO_BROWSER', '')}"] if os.getenv("INVOCATION_ID") and not WINDOWS else []
        subprocess.Popen([*apart, *run], cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **_hidden())
    return True


# --- Linux: a service, and removing it. Windows' installer does both itself. --------------------------------------------

UNIT = Path.home() / ".config" / "systemd" / "user" / "syntext.service"


def service(on: bool) -> int:
    """Run by the computer, not by a window: what `restart: unless-stopped` is with Docker."""
    def systemctl(*words: str) -> int:
        return subprocess.run(["systemctl", "--user", *words]).returncode

    if not on:
        from api import desktop_updates

        desktop_updates.automatic(False)
        if UNIT.exists():
            systemctl("disable", "--now", "syntext")
            UNIT.unlink()
            systemctl("daemon-reload")
        say("Syntext no longer runs in the background. Open it when you need it.")
        return 0
    if stop():
        return 1
    UNIT.parent.mkdir(parents=True, exist_ok=True)
    kept = "".join(f'Environment="{name}={os.environ[name]}"\n' for name in ("SYNTEXT_DATA",) if os.getenv(name))
    UNIT.write_text(f"""[Unit]
Description=Syntext

[Service]
WorkingDirectory={CODE}
ExecStart="{sys.executable}" -m api.desktop --quiet
{kept}Restart=on-failure
RestartPreventExitStatus={GOING_BACK}
RestartSec=10
KillMode=mixed
TimeoutStopSec=90

[Install]
WantedBy=default.target
""", "utf-8")
    if systemctl("daemon-reload") or systemctl("enable", "--now", "syntext"):
        say("This Linux has no systemd for your account, so Syntext cannot run in the background here.")
        return 1
    # Without this, the service ends when its person signs out.
    if subprocess.run(["loginctl", "enable-linger"], stdin=subprocess.DEVNULL, capture_output=True).returncode:
        say(f"One more step, so it also runs while you are signed out:  sudo loginctl enable-linger {os.environ.get('USER', '')}")
    say("Syntext now runs in the background and starts with this computer. To stop that: syntext service off")
    return 0


def uninstall() -> int:
    program = Path.home() / ".syntext-app"
    if CODE != (program / "program").resolve():
        say("This Syntext was not installed by its installer, so there is nothing to remove.")
        return 1
    if UNIT.exists():
        service(False)
    if stop():
        return 1
    for each in (Path.home() / ".local/bin/syntext", Path.home() / ".local/share/applications/syntext.desktop"):
        each.unlink(missing_ok=True)
    _remove(program)
    say(f"Syntext is removed. Your documents and data are still in {data_folder()}.")
    return 0


def open_browser(url: str) -> None:
    if not os.getenv("SYNTEXT_NO_BROWSER") and "--quiet" not in sys.argv:
        webbrowser.open(url)


def start() -> int:
    folder = data_folder()
    logs, running, stop_asked = folder / "logs", folder / "running", folder / "stop"
    for each in (logs, folder / "files", folder / "addons", folder / "watched"):
        each.mkdir(parents=True, exist_ok=True)
    if not (folder / ".env").exists():
        (folder / ".env").write_text(FIRST_ENV, "utf-8")
    if not (folder / "database.conf").exists():
        (folder / "database.conf").write_text(FIRST_DATABASE_CONF, "utf-8")
    settings = Settings(folder)

    address = running_at(folder)
    if address:
        say("Syntext is already running.")
        open_browser(address)
        return 0
    running.unlink(missing_ok=True)
    stop_asked.unlink(missing_ok=True)

    say("Starting Syntext. The first time takes a minute or two.")
    back = folder / "go-back"
    if back.exists() and back.read_text("utf-8").split("\n")[1:] == [version()] and version():
        say("The version before is being installed. Syntext opens when it is ready.")
        return GOING_BACK
    database = Database(folder / "database", logs, settings)
    parts: List[Part] = []
    failed: Optional[Path] = None
    updating: Optional[Path] = None         # the database from before, until the new version has started
    asked = threading.Event()
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):      # SIGBREAK: the window was closed, on Windows
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: asked.set())
    try:
        database_port = database.start()
        database.ready(database_port)
        if back.exists():
            dump, broken = (back.read_text("utf-8").split("\n") + [""])[:2]
            database.put_back(database_port, Path(dump), folder)
            settings.keep(version=version(), failed=broken)      # not to be tried again by itself
            back.unlink()
            say("This is the version you had before. Your documents and data are as they were.")
        # An update changes the database, so keep a copy from just before it.
        if settings.values.get("version", version()) != version():
            say("Backing up before the update.")
            updating = database.back_up(database_port, folder / "backups", version()[:7])
        # The same address every day, for bookmarks. Another only while it is taken.
        wanted = chosen(folder).get("APP_PORT", "")
        port = free_port(int(wanted) if wanted.isdigit() else int(settings.values.get("port", 3000)))
        if "port" not in settings.values and not wanted:
            settings.keep(port=port)
        # Not in a checkout without speech/requirements.txt, nor with a speech service of their own.
        hears = importlib.util.find_spec("faster_whisper") and not chosen(folder).get("SPEECH_URL")
        speech_port = free_port(54429) if hears else None
        memory = memory_store(folder, settings)
        env = environment(folder, port, database_port, settings, speech_port, memory["url"] if memory else "")
        with open(logs / "database.log", "ab") as log:
            if subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=CODE / "api", env=env,
                              stdin=subprocess.DEVNULL, stdout=log, stderr=log, **_hidden()).returncode:
                raise RuntimeError(f"The database could not be prepared. The reason is in {logs / 'database.log'}.")

        # 127.0.0.1 answers this computer only. For a team, SYNTEXT_HOST=0.0.0.0 in .env.
        parts = [Part("app", ["uvicorn", "api.app:app", "--host", env.get("SYNTEXT_HOST", "127.0.0.1"),
                              "--port", str(port)], env, logs),
                 Part("worker", ["api.workers.worker"], env, logs)]
        if speech_port:
            parts.append(Part("speech", ["uvicorn", "speech.app:app", "--host", "127.0.0.1", "--port", str(speech_port)],
                              speech_environment(folder, env), logs))
        if memory:
            parts.insert(0, Part("valkey", [memory["conf"]], dict(os.environ), logs, str(CODE / "valkey" / "valkey-server")))
        for part in parts:
            part.start()
        began = time.monotonic()
        while not answers(port) and not asked.wait(0.5):
            for part in parts:
                part.check()
            if updating and time.monotonic() - began > UPDATE_MINUTES * 60:
                raise RuntimeError(f"The new version did not answer within {UPDATE_MINUTES} minutes. The reason may be in {logs / 'app.log'}.")
        if not asked.is_set():
            settings.keep(version=version())
            updating = None
            url = link(env)
            running.write_text(f"{port} {env['APP_URL']}", "utf-8")
            say(f"\nSyntext is running at {env['APP_URL']}\nKeep this window open. Close it to stop Syntext.")
            open_browser(url)
            if speech_port:
                threading.Thread(target=tell_of_card, args=(speech_port, asked), daemon=True).start()
            threading.Thread(target=daily_backups, args=(folder, database, database_port, asked), daemon=True).start()
        while not asked.wait(1) and not stop_asked.exists():
            for part in parts:
                part.check()
        return 0
    except Exception as error:
        say(f"\n{error}" if isinstance(error, RuntimeError) else f"\nSomething went wrong: {error!r}")
        failed = updating
        return 1
    finally:
        say("Stopping Syntext.")
        running.unlink(missing_ok=True)
        for part in reversed(parts):
            part.stop()
        database.stop()
        stop_asked.unlink(missing_ok=True)
        if failed and go_back(folder, failed):
            return GOING_BACK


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
        sys.exit()
    words = [w for w in sys.argv[1:] if not w.startswith("--")]
    try:
        if words[:1] == ["backup"]:
            result = make_backup()
        elif words[:1] == ["restore"]:
            result = restore(Path(words[1]).resolve() if words[1:] else None, sure="--yes" in sys.argv)
        elif words[:1] == ["service"] and words[1:] in (["on"], ["off"]) and sys.platform == "linux":
            result = service(words[1] == "on")
        elif words[:1] == ["autoupdate"] and words[1:] in (["on"], ["off"]) and sys.platform == "linux":
            from api import desktop_updates

            result = desktop_updates.automatic(words[1] == "on", tell=True)
        elif words == ["update"] and sys.platform == "linux":
            from api import desktop_updates

            result = desktop_updates.update(quiet="--quiet" in sys.argv, again="--retry" in sys.argv)
        elif words == ["link"]:
            result = tell_link()
        elif words == ["uninstall"] and sys.platform == "linux":
            result = uninstall()
        else:
            result = stop() if words[:1] == ["stop"] else start()
            if "--make-way" in sys.argv and not result:
                make_way()
    except (RuntimeError, tarfile.TarError, OSError) as error:
        say(f"\n{error}")
        result = 1
    if "--wait" in sys.argv:        # opened from the Start menu: leave time to read it
        input("\nPress Enter to close this window.")
    sys.exit(result)
