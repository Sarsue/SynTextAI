"""Where the app lives decides every link it hands a browser (api/core/urls.py)."""
from api.core.install import setup_url
from api.core.urls import public_app_url


def test_an_empty_app_url_falls_back_to_the_real_origin(monkeypatch):
    # docker-compose.selfhost.yml passes APP_URL empty when .env has none.
    # Production then signed file links for localhost and nothing would play.
    monkeypatch.setenv("APP_URL", "")
    monkeypatch.setenv("CORS_ORIGINS", "https://syntextai.com,https://www.syntextai.com")
    assert public_app_url() == "https://syntextai.com"
    assert setup_url("abc") == "https://syntextai.com/#/setup?code=abc"


def test_app_url_wins_when_set(monkeypatch):
    monkeypatch.setenv("APP_URL", "https://docs.example.com/")
    monkeypatch.setenv("CORS_ORIGINS", "https://other.example.com")
    assert public_app_url() == "https://docs.example.com"


def test_localhost_only_when_nothing_is_set(monkeypatch):
    monkeypatch.setenv("APP_URL", "")
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert public_app_url() == "http://localhost:3000"
