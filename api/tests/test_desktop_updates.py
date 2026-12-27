"""How the Linux Syntext without Docker finds, checks and installs a release
(api/desktop_updates.py). A whole update is proven by desktop/check.py.
"""
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

pytest.importorskip("fcntl")
from api import desktop, desktop_updates as updates

INSTALLER = b"#!/bin/sh\n" + bytes(range(256)) * 9000


class Registry(BaseHTTPRequestHandler):
    """Answers as ghcr.io does: a pass, the release, and its file from another address."""
    asked, cut, content = [], 0, INSTALLER

    def do_GET(self):
        me = type(self)
        me.asked.append((self.path.split("?")[0], self.headers.get("Range"), self.headers.get("Authorization")))
        body, status = b"", 200
        if self.path.startswith("/token"):
            body = b'{"token": "pass"}'
        elif "/manifests/linux" in self.path:
            body = json.dumps({"annotations": {updates.COMMIT: "new"}, "layers": [
                {"digest": "sha256:" + hashlib.sha256(INSTALLER).hexdigest(), "size": len(INSTALLER)}]}).encode()
        elif "/blobs/" in self.path:
            self.send_response(307)
            self.send_header("Location", "/storage")
            self.end_headers()
            return
        else:
            start = int((self.headers.get("Range") or "bytes=0-")[6:-1])
            body, status = me.content[start:me.cut or None], 206 if start else 200
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *words):
        pass


@pytest.fixture
def install(tmp_path, monkeypatch):
    """An installed version "old", beside a registry that has "new"."""
    Registry.asked, Registry.cut, Registry.content = [], 0, INSTALLER
    server = HTTPServer(("127.0.0.1", 0), Registry)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (tmp_path / "program").mkdir()
    monkeypatch.setenv("SYNTEXT_REGISTRY", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("SYNTEXT_DATA", str(tmp_path))
    monkeypatch.setattr(updates, "CODE", tmp_path / "program")
    monkeypatch.setattr(updates, "installers", lambda: tmp_path / "installer")
    monkeypatch.setattr(updates, "version", lambda: "old")
    ran = []
    monkeypatch.setattr(updates.os, "execvp", lambda program, words: ran.append(words))
    yield tmp_path, ran
    server.shutdown()


def test_a_newer_release_is_checked_and_handed_to_its_installer(install):
    folder, ran = install
    updates.update()
    assert ran == [["sh", str(folder / "installer" / "next" / "Syntext-linux.run")]]
    assert open(ran[0][1], "rb").read() == INSTALLER
    # The storage the registry points to refuses a pass that is not its own.
    assert [a for a in Registry.asked if a[0] == "/storage"] == [("/storage", None, None)]
    assert Registry.asked[1][2] == "Bearer pass"


def test_nothing_is_installed_when_it_is_already_here(install, monkeypatch):
    _, ran = install
    monkeypatch.setattr(updates, "version", lambda: "new")
    assert updates.update(quiet=True) == 0 and not ran


def test_a_download_cut_short_goes_on_from_there(install):
    folder, ran = install
    Registry.cut = 1_000_000
    with pytest.raises(RuntimeError, match="cut short"):
        updates.update()
    Registry.cut = 0
    updates.update()
    assert Registry.asked[-1][1] == "bytes=1000000-"
    assert open(ran[0][1], "rb").read() == INSTALLER


def test_a_file_that_is_not_the_release_never_runs(install):
    folder, ran = install
    Registry.content = INSTALLER[:-1] + b"x"
    with pytest.raises(RuntimeError, match="damaged"):
        updates.update()
    assert not ran and not list((folder / "installer" / "next").glob("*.part"))


def test_a_release_that_failed_here_waits_for_a_newer_one(install):
    folder, ran = install
    desktop.Settings(folder).keep(failed="new")
    assert updates.update() == 0 and not ran
    updates.update(again=True)
    assert ran
