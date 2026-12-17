"""Add-ons load from a folder, and a broken one never stops the app (core/addons.py)."""
import json
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.core import addons


def _write(root, name, body, label="default"):
    pkg = root / name
    pkg.mkdir()
    (pkg / "__init__.py").write_text(body)
    if label == "default":
        label = {"name": name, "version": "1.0.0", "contract": 1, "description": "A test add-on."}
    if label is not None:
        (pkg / "addon.json").write_text(label if isinstance(label, str) else json.dumps(label))


def _clean(tmp_path, *names):
    if str(tmp_path) in sys.path:
        sys.path.remove(str(tmp_path))
    for name in names:
        sys.modules.pop(name, None)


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
    monkeypatch.setattr(addons, "_installed", [])
    app = FastAPI()
    try:
        assert addons.load(app) == ["addon_hello"]
        assert TestClient(app).get("/addons/hello/ping").json() == {"ok": True}
        assert addons.home_assets() == [{"script": "/addons/hello/home.js", "style": "/addons/hello/home.css"}]
        assert addons.installed() == [{"name": "addon_hello", "version": "1.0.0", "contract": 1,
                                       "description": "A test add-on.", "requires": []}]
    finally:
        _clean(tmp_path, "addon_hello", "addon_broken")


def test_an_addon_without_a_good_label_is_refused_before_its_code_runs(tmp_path, monkeypatch, caplog):
    # Each of these would leave a marker if its code ran.
    runs = "import os\nopen(os.path.join(os.path.dirname(__file__), 'ran'), 'w').close()\ndef register(app): pass\n"
    cases = {
        "no_label": None,
        "bad_json": "{not json",
        "wrong_name": {"name": "other", "version": "1.0.0", "contract": 1, "description": "x"},
        "future_contract": {"name": "future_contract", "version": "1.0.0", "contract": 3, "description": "x"},
        "bad_version": {"name": "bad_version", "version": "one", "contract": 1, "description": "x"},
        "no_description": {"name": "no_description", "version": "1.0.0", "contract": 1},
    }
    for name, label in cases.items():
        _write(tmp_path, name, runs, label=label)
    monkeypatch.setenv("SYNTEXT_ADDONS_DIR", str(tmp_path))
    monkeypatch.setattr(addons, "_installed", [])
    try:
        assert addons.load(FastAPI()) == []
        for name in cases:
            assert not (tmp_path / name / "ran").exists(), name
        assert "built for add-on contract 3; this Syntext supports 1, 2" in caplog.text
        assert "it has no addon.json" in caplog.text
    finally:
        _clean(tmp_path, *cases)


def test_no_folder_means_no_addons(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNTEXT_ADDONS_DIR", str(tmp_path / "missing"))
    assert addons.load(FastAPI()) == []
