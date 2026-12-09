"""Guard: a language is supported only when every component covers it.

See api/language/languages.py for why. These tests check the registry against the
installed packages, so a version bump that drops a model or a config fails here
instead of quietly in somebody's documents.
"""
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from api.language import languages as L
from api.language.answer_language import SUPPORTED_LANGUAGES

BENCHMARK = Path(__file__).resolve().parents[1] / "evals" / "multilingual_benchmark.yaml"


def _routes(kind):
    """(language, component, coverage) for every route of the form 'kind:value'."""
    for lang in L.LANGUAGES.values():
        for comp in L.COMPONENTS:
            cov = getattr(lang, comp)
            if cov.route and cov.route.startswith(kind + ":"):
                yield lang, comp, cov


def test_every_supported_language_is_ready_in_every_component():
    gaps = {code: L.LANGUAGES[code].gaps() for code in L.SUPPORTED}
    assert not any(gaps.values()), f"supported but not covered: {gaps}"


def test_lists_are_consistent():
    assert set(L.SUPPORTED) <= set(L.TARGET) <= set(L.LANGUAGES)
    for lang in L.LANGUAGES.values():
        for comp in L.COMPONENTS:
            cov = getattr(lang, comp)
            assert cov.status in (L.READY, L.CLAIMED, L.MISSING), (lang.code, comp)
            assert cov.evidence, f"{lang.code}.{comp} says {cov.status} with no evidence"


def test_every_language_is_offered_as_an_answer_language():
    names = {l.name for l in L.LANGUAGES.values()}
    assert names <= set(SUPPORTED_LANGUAGES), names - set(SUPPORTED_LANGUAGES)


def test_every_supported_language_has_benchmark_questions():
    questions = yaml.safe_load(BENCHMARK.read_text())["questions"]
    asked = {q["language"] for q in questions}
    missing = set(L.SUPPORTED) - asked
    assert not missing, f"no multilingual_benchmark questions asked in {missing}"


def test_postgres_routes_name_a_real_config():
    for lang, comp, cov in _routes("postgres"):
        assert cov.route.split(":", 1)[1] in L.POSTGRES_CONFIGS, (lang.code, cov.route)


def test_postgres_config_list_matches_the_database():
    """POSTGRES_CONFIGS is a snapshot; check it when a database is reachable."""
    import asyncio
    import os

    async def fetch():
        import asyncpg
        conn = await asyncpg.connect(
            host=os.getenv("DATABASE_HOST", "localhost"),
            port=int(os.getenv("DATABASE_PORT", "5432")),
            user=os.getenv("DATABASE_USER", "postgres"),
            password=os.getenv("DATABASE_PASSWORD", ""),
            database=os.getenv("DATABASE_NAME", "syntextai"),
            timeout=3,
        )
        try:
            return {r[0] for r in await conn.fetch("select cfgname from pg_ts_config")}
        finally:
            await conn.close()

    try:
        live = asyncio.run(fetch())
    except Exception as exc:  # no database in this environment
        pytest.skip(f"no database: {exc}")
    assert L.POSTGRES_CONFIGS <= live, L.POSTGRES_CONFIGS - live


def test_rapidocr_routes_name_a_real_language_model():
    from rapidocr import LangRec
    available = {m.value for m in LangRec} | {"default"}
    for lang, comp, cov in _routes("rapidocr"):
        assert cov.route.split(":", 1)[1] in available, (lang.code, cov.route)


def test_ready_tesseract_routes_have_their_language_pack_installed():
    ready = [(l, c) for l, _, c in _routes("tesseract") if c.status == L.READY]
    if not ready:
        return
    if not shutil.which("tesseract"):
        pytest.skip("tesseract not installed here")
    out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True)
    installed = set((out.stdout + out.stderr).split())
    for lang, cov in ready:
        assert cov.route.split(":", 1)[1] in installed, (lang.code, cov.route)


def test_every_config_keyword_search_can_use_exists():
    """Search parses the question with each of these; a missing one is an error
    on every search, not just on documents in that language."""
    assert set(L.all_postgres_configs()) <= L.POSTGRES_CONFIGS


def test_a_language_without_a_route_is_indexed_without_stemming():
    assert L.postgres_config("zh") == "simple"
    assert L.postgres_config(None) == L.DEFAULT_POSTGRES_CONFIG == "english"
    assert L.postgres_config("xx") == "simple"


DOCKERFILE = Path(__file__).resolve().parents[2] / "Dockerfile"


def test_every_ocr_route_is_a_real_model():
    from rapidocr import LangRec
    available = {m.value for m in LangRec} | {"default"}
    for route in L.all_ocr_routes():
        engine, _, name = route.partition(":")
        assert engine in ("rapidocr", "tesseract"), route
        if engine == "rapidocr":
            assert name in available, route


def test_the_image_bakes_in_every_ocr_route():
    """Production runs offline: a route whose model is not in the image fails
    the document it was chosen for."""
    if not DOCKERFILE.exists():
        pytest.skip("Dockerfile not mounted here")
    text = DOCKERFILE.read_text()
    for route in L.all_ocr_routes():
        engine, _, name = route.partition(":")
        if engine == "rapidocr":
            code = "ch" if name == "default" else name
            assert f"--rapidocr-backend-lang onnxruntime:{code}" in text, route
        else:
            assert f"tesseract-ocr-{name}" in text or name in ("eng", "osd"), route
