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
