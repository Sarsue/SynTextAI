"""Syntext without Docker (api/desktop.py): what can be tested without its own
database. The whole of it is used on a real Windows machine by windows/check.py.
"""
import os
import socket
import subprocess
import sys
import time

from api import desktop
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
