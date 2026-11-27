"""The invite email has to carry the link intact, over SMTP.

The link is the entire payload of the mail: if it is not in both the plain-text
and HTML parts exactly as built, there is nothing for the recipient to do.
Email is optional, so a send attempted without SMTP configured must raise
rather than look like it worked.
"""
import pytest

from api.services import email_service


class _FakeSMTP:
    """Stands in for smtplib.SMTP and keeps the message it was asked to send."""

    sent = None

    def __init__(self, host, port):
        self.host = host
        self.port = port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        pass

    def login(self, username, password):
        pass

    def send_message(self, message):
        _FakeSMTP.sent = message


@pytest.fixture
def sent_message(monkeypatch):
    """Send one invite and hand back the EmailMessage that reached SMTP."""
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "invites@syntextai.com")
    monkeypatch.setenv("APP_URL", "https://syntextai.com")
    monkeypatch.setattr(email_service.smtplib, "SMTP", _FakeSMTP)
    _FakeSMTP.sent = None

    email_service.send_workspace_invite(
        to_email="someone@example.com",
        workspace_name="Operations",
        token="846253ed-6986-491d-a58f-56bf2ce1faed",
        inviter_name="Osas",
    )

    assert _FakeSMTP.sent is not None, "nothing was sent"
    return _FakeSMTP.sent


def _parts(message):
    """The plain-text and HTML bodies, keyed by content type."""
    bodies = {}
    for part in message.walk():
        ctype = part.get_content_type()
        if ctype in ("text/plain", "text/html"):
            bodies[ctype] = part.get_content()
    return bodies


def test_the_invite_link_reaches_the_recipient_intact(sent_message):
    expected = "https://syntextai.com/#/invite/846253ed-6986-491d-a58f-56bf2ce1faed"
    bodies = _parts(sent_message)
    assert set(bodies) == {"text/plain", "text/html"}, (
        f"expected both parts, got {sorted(bodies)}"
    )
    for content_type, body in bodies.items():
        assert expected in body, f"the invite link is missing from {content_type}"


def test_the_invite_link_is_https(sent_message):
    """An http link would be upgraded by the app's HSTS header, so it has to be
    https at the point we write it."""
    assert email_service.app_url().startswith("https://")
    for body in _parts(sent_message).values():
        assert "http://syntextai.com" not in body


def test_the_envelope_names_the_sender_and_recipient(sent_message):
    assert sent_message["To"] == "someone@example.com"
    assert sent_message["From"] == "invites@syntextai.com"
    assert "Syntext" in sent_message["Subject"]


def test_a_send_without_smtp_configured_raises(monkeypatch):
    """No mail server means no silent success: the invite routes rely on this to
    fall back to a copyable link."""
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setenv("APP_URL", "https://syntextai.com")
    with pytest.raises(email_service.EmailNotConfigured):
        email_service.send_workspace_invite(
            to_email="someone@example.com",
            workspace_name="Operations",
            token="tok",
        )
