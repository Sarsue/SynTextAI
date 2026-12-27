"""Opening an app page directly (refresh, bookmark, invite or reset link) loads the app.

Until 2026-12-09 every path but / was 404 "Not Found" on production: the
pages are browser routes, not files.
"""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.app import SPAStaticFiles, _is_app_page


def _client(tmp_path):
    (tmp_path / "index.html").write_text("<html>app</html>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "a.js").write_text("js")
    app = FastAPI()
    app.mount("/", SPAStaticFiles(directory=tmp_path, html=True))
    return TestClient(app)


def test_app_pages_get_the_app(tmp_path):
    c = _client(tmp_path)
    for path in ("/login", "/setup", "/invite/abc_DEF-123", "/doc/12/4", "/settings/team"):
        r = c.get(path)
        assert r.status_code == 200 and "app" in r.text, path
        assert r.headers["Cache-Control"] == "no-cache, must-revalidate"


def test_files_and_api_still_404(tmp_path):
    c = _client(tmp_path)
    assert c.get("/assets/a.js").status_code == 200
    for path in ("/assets/missing.js", "/favicon-missing.png", "/api/v1/nope", "/health/x"):
        assert c.get(path).status_code == 404, path


def test_is_app_page():
    assert _is_app_page("chat") and _is_app_page("doc/3/2")
    assert not _is_app_page("api/v1/files") and not _is_app_page("robots.txt")


def test_the_installable_app_files_always_revalidate(tmp_path):
    # These keep their names across builds, so a cached copy would pin an
    # installed app, or the docs, to an old version.
    (tmp_path / "service-worker.js").write_text("// sw")
    (tmp_path / "manifest.json").write_text("{}")
    (tmp_path / "theme.js").write_text("//")
    (tmp_path / "docs.css").write_text("")
    (tmp_path / "addon.js").write_text("//")
    (tmp_path / "install.sh").write_text("#!/bin/bash")
    c = _client(tmp_path)
    for path in ("/service-worker.js", "/manifest.json", "/theme.js", "/docs.css", "/addon.js", "/install.sh"):
        r = c.get(path)
        assert r.status_code == 200, path
        assert r.headers["Cache-Control"] == "no-cache, must-revalidate", path


def test_a_missing_file_is_not_remembered(tmp_path):
    # During a release the old version is asked for files only the new one has.
    r = _client(tmp_path).get("/theme.js")
    assert r.status_code == 404 and r.headers["Cache-Control"] == "no-store"
