"""Add-ons load from a folder, and a broken one never stops the app (core/addons.py)."""
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.core import addons


def _write(root, name, body):
    pkg = root / name
    pkg.mkdir()
    (pkg / "__init__.py").write_text(body)


def test_addons_register_routes_and_home_assets(tmp_path, monkeypatch):
    _write(tmp_path, "addon_hello", (
        "HOME_ASSETS = [{'script': '/addons/hello/home.js', 'style': '/addons/hello/home.css', 'other': 'x'}]\n"
        "def register(app):\n"
        "    @app.get('/addons/hello/ping')\n"
        "    def ping():\n"
        "        return {'ok': True}\n"
    ))
    _write(tmp_path, "addon_broken", "raise RuntimeError('boom')\n")
    (tmp_path / "not_a_package").mkdir()
    monkeypatch.setenv("SYNTEXT_ADDONS_DIR", str(tmp_path))
    monkeypatch.setattr(addons, "_home_assets", [])
    app = FastAPI()
    try:
        assert addons.load(app) == ["addon_hello"]
        assert TestClient(app).get("/addons/hello/ping").json() == {"ok": True}
        assert addons.home_assets() == [{"script": "/addons/hello/home.js", "style": "/addons/hello/home.css"}]
    finally:
        sys.path.remove(str(tmp_path))
        for name in ("addon_hello", "addon_broken"):
            sys.modules.pop(name, None)


def test_no_folder_means_no_addons(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNTEXT_ADDONS_DIR", str(tmp_path / "missing"))
    assert addons.load(FastAPI()) == []
