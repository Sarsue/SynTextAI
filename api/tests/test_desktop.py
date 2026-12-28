"""Syntext without Docker (api/desktop.py): what can be tested without its own
database. The whole of it is proven on real machines by desktop/check.py.
"""
import io
import json
import os
import socket
import subprocess
import sys
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from api import desktop
from desktop import check
from api.core.storage_backends import LocalStorageBackend


def test_a_taken_port_is_passed_over():
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert desktop.free_port(port) != port


def test_the_password_is_kept_and_not_readable_by_others(tmp_path):
    desktop.Settings(tmp_path).keep(database_password="x", port=3000)
    assert desktop.Settings(tmp_path).values == {"database_password": "x", "port": 3000}
    assert (tmp_path / "install.json").stat().st_mode & 0o077 == 0


def test_a_persons_env_file_wins_but_cannot_move_the_database(tmp_path, monkeypatch):
    for name in ("APP_URL", "CORS_ORIGINS", "MODEL_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)
    settings = desktop.Settings(tmp_path)
    settings.keep(database_password="secret")
    (tmp_path / ".env").write_text(
        "MODEL_CHAT_ID=mine\nINFERENCE_BASE_URL=\nRERANK_URL=\nDATABASE_HOST=elsewhere\nREDIS_URL=redis://x\n")
    env = desktop.environment(tmp_path, 3001, 5000, settings)
    assert env["MODEL_CHAT_ID"] == "mine"
    assert env["INFERENCE_BASE_URL"] == desktop.DEFAULTS["INFERENCE_BASE_URL"]     # empty is not a setting here
    assert env["RERANK_URL"] == ""                                                  # and is one here
    assert (env["DATABASE_HOST"], env["DATABASE_PORT"], env["DATABASE_PASSWORD"]) == ("127.0.0.1", "5000", "secret")
    assert env["REDIS_URL"] == ""
    assert env["APP_URL"] == env["CORS_ORIGINS"] == "http://localhost:3001"


def test_a_model_on_this_computer_gets_one_batch_at_a_time(tmp_path, monkeypatch):
    monkeypatch.delenv("EMBED_CONCURRENCY", raising=False)
    settings = desktop.Settings(tmp_path)
    settings.keep(database_password="secret")

    def batches(text):
        (tmp_path / ".env").write_text(text)
        return desktop.environment(tmp_path, 1, 2, settings).get("EMBED_CONCURRENCY")

    assert batches("DO_EMBEDDINGS_URL=http://127.0.0.1:11434/v1\n") == "1"
    assert batches("DO_EMBEDDINGS_URL=http://localhost:11434/v1\n") == "1"
    assert batches("DO_EMBEDDINGS_URL=http://localhost:11434/v1\nEMBED_CONCURRENCY=3\n") == "3"
    assert batches("") is None          # a service elsewhere keeps the usual four


def test_the_search_model_is_loaded_before_anyone_searches():
    """Asked again until it answers: after a restart Ollama may start later than Syntext."""
    asks, waits = [], []

    class Model(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asks.append((self.path, body["model"], self.headers["Authorization"]))
            self.send_response(503 if len(asks) == 1 else 200)
            self.end_headers()

        def log_message(self, *_):
            pass

    class Asked:        # Syntext is closed after the third wait
        def wait(self, seconds):
            waits.append(seconds)
            return len(waits) == 3

    server = HTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        desktop.keep_search_ready({"DO_EMBEDDINGS_URL": f"http://127.0.0.1:{server.server_port}/v1/",
                                   "MODEL_EMBEDDING_ID": "small", "EMBEDDING_API_KEY": "k"}, Asked())
    finally:
        server.shutdown()
        server.server_close()
    assert asks == [("/v1/embeddings", "small", "Bearer k")] * 2
    assert waits == [0, 15, 12 * 3600]


def test_the_owners_database_settings_are_kept_and_the_address_is_ours(tmp_path, monkeypatch):
    (tmp_path / "database").mkdir()
    (tmp_path / "database" / "PG_VERSION").write_text("17")
    database = desktop.Database(tmp_path / "database", tmp_path, desktop.Settings(tmp_path))
    (tmp_path / "database.conf").write_text("shared_buffers = 2GB\nport = 1\n")
    monkeypatch.setattr(database, "run", lambda *_, **__: 0)
    port = database.start()
    lines = (tmp_path / "database" / "syntext.conf").read_text().splitlines()
    theirs = lines.index("include_if_exists = '../database.conf'")
    assert lines.index("shared_buffers = 128MB") < theirs < lines.index(f"port = {port}")
    assert (tmp_path / "database.conf").read_text() == "shared_buffers = 2GB\nport = 1\n"
    assert database.port() == port

    def fails(*_, **__):
        raise RuntimeError("no.")

    monkeypatch.setattr(database, "run", fails)
    with pytest.raises(RuntimeError, match="database.conf"):
        database.start()
    (tmp_path / "database.conf").write_text(desktop.FIRST_DATABASE_CONF)
    with pytest.raises(RuntimeError, match="^no.$"):        # nothing of theirs in it, so not their fault
        database.start()


@pytest.mark.skipif(sys.platform != "linux", reason="Valkey comes with Linux only")
def test_a_program_that_is_not_ours_ends_however_this_one_does(tmp_path):
    code = ("import os, sys, time; from pathlib import Path; from api import desktop\n"
            "p = desktop.Part('x', ['60'], dict(os.environ), Path(sys.argv[1]), '/bin/sleep'); p.start()\n"
            "print(p.process.pid, flush=True); time.sleep(60)")
    above = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], cwd=desktop.CODE, stdout=subprocess.PIPE,
                             env={**os.environ, "PYTHONPATH": str(desktop.CODE)})
    pid = int(above.stdout.readline())
    above.kill()
    above.wait()
    for _ in range(50):
        stat = f"/proc/{pid}/stat"
        if not os.path.exists(stat) or open(stat).read().split(") ")[1][0] == "Z":
            return
        time.sleep(0.1)
    raise AssertionError("it is still running")


def test_a_part_ends_when_the_program_that_started_it_does(tmp_path):
    (tmp_path / "waits.py").write_text("import time\nprint('on', flush=True)\ntime.sleep(60)\n")
    part = subprocess.Popen([sys.executable, "-m", "api.desktop", "part", "waits"], cwd=desktop.CODE,
                            env={**os.environ, "PYTHONPATH": f"{desktop.CODE}{os.pathsep}{tmp_path}"},
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert part.stdout.readline().strip() == b"on"
    began = time.monotonic()
    part.stdin.close()
    part.wait(10)
    assert time.monotonic() - began < 5


def test_a_part_that_keeps_failing_is_not_started_for_ever(tmp_path):
    part = desktop.Part("worker", ["no_such_module"], {**os.environ, "PYTHONPATH": str(desktop.CODE)}, tmp_path)
    part.start()
    part.started = [time.monotonic()] * 5
    part.process.wait(30)
    try:
        part.check()
    except RuntimeError as error:
        assert "worker.log" in str(error)
    else:
        raise AssertionError("it was started again")


def test_names_windows_cannot_store_are_changed_the_same_way_every_time(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    store = LocalStorageBackend()

    class Windows:
        name = "nt"

        def __getattr__(self, name):
            return getattr(os, name)

    monkeypatch.setattr("api.core.storage_backends.os", Windows())
    store.save("workspaces/7/12-What is RAG? a:b.md", b"hello", "text/markdown")
    assert store.read("workspaces/7/12-What is RAG? a:b.md") == b"hello"
    kept = list(store.list_prefix("workspaces/7/12-"))
    assert kept == ["workspaces/7/12-What is RAG_ a_b.md"]
    store.delete(kept[0])
    assert not store.exists("workspaces/7/12-What is RAG? a:b.md")


def test_a_note_left_by_a_power_cut_is_not_taken_for_a_running_syntext(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNTEXT_DATA", str(tmp_path))
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    (tmp_path / "running").write_text(f"{port} http://localhost:{port}")
    assert desktop.running_at(tmp_path) is None
    assert desktop.stop() == 0
    assert not (tmp_path / "running").exists() and not (tmp_path / "stop").exists()


def test_a_watched_folder_and_speech_are_passed_on(tmp_path, monkeypatch):
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    settings = desktop.Settings(tmp_path)
    settings.keep(database_password="secret")
    assert desktop.environment(tmp_path, 1, 2, settings)["WATCH_DIR"] == str(tmp_path / "watched")
    # As some editors save it, with a mark first; and a $ in the name stays as it is.
    (tmp_path / ".env").write_text("WATCH_FOLDER=/home/me/OneDrive - A $mall Company\n", "utf-8-sig")
    env = desktop.environment(tmp_path, 1, 2, settings, speech_port=7)
    assert env["WATCH_DIR"] == "/home/me/OneDrive - A $mall Company"
    assert env["SPEECH_URL"] == "http://127.0.0.1:7"
    # The app's models come with it; speech has to be able to fetch its own.
    speech = desktop.speech_environment(tmp_path, {**env, "HF_HUB_OFFLINE": "1"})
    assert "HF_HUB_OFFLINE" not in speech and speech["HF_HOME"] == str(tmp_path / "speech")


def _files_tar(path, names):
    with tarfile.open(path, "w") as tar:
        for name in names:
            info = tarfile.TarInfo(name)
            info.size = 2
            tar.addfile(info, io.BytesIO(b"hi"))


def test_a_backup_from_docker_is_unpacked_without_what_is_not_a_document(tmp_path):
    _files_tar(tmp_path / "files.tar", ["./files/workspaces/7/12-What is RAG?.md", "./worker_heartbeat"])
    (tmp_path / "out").mkdir()
    desktop.unpack(tmp_path / "files.tar", tmp_path / "out")
    assert [p.relative_to(tmp_path / "out").as_posix() for p in (tmp_path / "out").rglob("*") if p.is_file()] == [
        "workspaces/7/12-What is RAG?.md"]


def test_a_backup_cannot_write_outside_its_folder(tmp_path):
    _files_tar(tmp_path / "files.tar", ["./files/../../escaped"])
    (tmp_path / "out").mkdir()
    with pytest.raises(RuntimeError):
        desktop.unpack(tmp_path / "files.tar", tmp_path / "out")
    assert not (tmp_path.parent / "escaped").exists() and not (tmp_path / "escaped").exists()


@pytest.mark.parametrize("manifest, reason", [
    ("schema_revision=ffff0000ffff\n", "newer version"), (None, "not a Syntext backup")])
def test_a_backup_it_cannot_use_changes_nothing(tmp_path, monkeypatch, manifest, reason):
    monkeypatch.setenv("SYNTEXT_DATA", str(tmp_path / "data"))
    kept = tmp_path / "data" / "files" / "a.txt"
    kept.parent.mkdir(parents=True)
    kept.write_text("mine")
    with tarfile.open(tmp_path / "b.tar.gz", "w:gz") as tar:
        for name, text in (("./database.dump", "x"), ("./manifest.txt", manifest)):
            if text:
                info = tarfile.TarInfo(name)
                info.size = len(text)
                tar.addfile(info, io.BytesIO(text.encode()))
    with pytest.raises(RuntimeError, match=reason):
        desktop.restore(tmp_path / "b.tar.gz", sure=True)
    assert kept.read_text() == "mine"
    assert not (tmp_path / "data" / "backups" / "unfinished-restore").exists()


def test_every_line_of_the_list_has_a_test():
    code = open(check.__file__, encoding="utf-8").read().split('if __name__ == "__main__":', 1)[1]
    assert not [line for line in check.LIST if f'"{line}"' not in code]


def test_every_kind_of_document_is_on_the_list():
    """A new reader has to be proven on every platform too."""
    from api.ingestion import SUPPORTED_EXTENSIONS

    code = open(check.__file__, encoding="utf-8").read()
    # Read by the same code as the one beside it.
    same = {"htm": "html", "jpg": "png", "jpeg": "png", "webp": "png", "tif": "png", "tiff": "png",
            "mp3": "mp4", "m4a": "mp4", "wav": "mp4", "mov": "mp4", "webm": "mp4"}
    assert not [e for e in SUPPORTED_EXTENSIONS if f".{same.get(e, e)}\"" not in code]


def test_an_update_keeps_the_installer_of_the_version_before(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNTEXT_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(desktop, "installers", lambda: tmp_path / "installer")
    (tmp_path / "data").mkdir()
    (tmp_path / "installer" / "now").mkdir(parents=True)
    (tmp_path / "installer" / "now" / "Syntext-1").write_text("one")
    desktop.make_way()
    assert (tmp_path / "installer" / "before" / "Syntext-1").exists()
    # While going back, the one being installed is the one in before/, so it stays.
    (tmp_path / "installer" / "now").mkdir()
    (tmp_path / "installer" / "now" / "Syntext-2").write_text("two")
    (tmp_path / "data" / "go-back").write_text("a dump")
    desktop.make_way()
    assert (tmp_path / "installer" / "before" / "Syntext-1").exists()


def test_the_version_that_failed_does_not_start_while_the_one_before_is_installed(tmp_path, monkeypatch):
    """A service starts again by itself; the database is by then the older version's."""
    monkeypatch.setenv("SYNTEXT_DATA", str(tmp_path))
    monkeypatch.setattr(desktop, "version", lambda: "new")
    monkeypatch.setattr(desktop.Database, "start", lambda self: pytest.fail("it started"))
    (tmp_path / "go-back").write_text("a dump\nnew")
    assert desktop.start() == desktop.GOING_BACK
    assert (tmp_path / "go-back").exists()


def test_the_setup_link_is_told_only_while_syntext_runs(tmp_path, monkeypatch, capsys):
    # frontend/public/install.sh prints this on a server, which has no browser.
    monkeypatch.setenv("SYNTEXT_DATA", str(tmp_path))
    monkeypatch.delenv("APP_URL", raising=False)
    assert desktop.tell_link() == 1
    (tmp_path / "running").write_text("3000 https://203.0.113.5")
    (tmp_path / ".env").write_text("APP_URL=https://203.0.113.5\n")
    (tmp_path / "database").mkdir()
    (tmp_path / "database" / "syntext.conf").write_text("port = 5000\n")
    desktop.Settings(tmp_path).keep(database_password="x")
    monkeypatch.setattr(desktop, "answers", lambda port: port == 3000)
    monkeypatch.setattr(desktop, "link", lambda env: f"{env['APP_URL']} {env['DATABASE_PORT']}")
    capsys.readouterr()
    assert desktop.tell_link() == 0
    assert capsys.readouterr().out.strip() == "https://203.0.113.5 5000"
