"""Transactional email over SMTP.

Self-hosted, so email goes through whatever SMTP server the operator configures
(their own, or a provider like Postmark or Amazon SES over SMTP), set by
environment variables. Email is optional: with no SMTP_HOST the send raises
EmailNotConfigured, and the invite routes fall back to showing a link the
admin copies and sends by hand.
"""
import os
import ssl
import smtplib
import logging
from email.message import EmailMessage

from ..core.urls import public_app_url

logger = logging.getLogger(__name__)


def _config() -> dict:
    # Read at call time, never at import: module-level os.getenv() runs before
    # load_dotenv() has populated the environment from the .env file, so a value
    # set only there would read as absent.
    return {
        "host": os.getenv("SMTP_HOST"),
        "port": int(os.getenv("SMTP_PORT", "587")),
        "username": os.getenv("SMTP_USERNAME"),
        "password": os.getenv("SMTP_PASSWORD"),
        # Falls back to the username, which for most providers is the full
        # address the mail is sent as.
        "from_email": os.getenv("SMTP_FROM") or os.getenv("SMTP_USERNAME"),
        # STARTTLS on the submission port (587) by default; set SMTP_TLS=ssl for
        # an implicit-TLS port (465), or SMTP_TLS=none for a local relay that
        # takes plain connections.
        "tls": (os.getenv("SMTP_TLS") or "starttls").lower(),
        "app_url": public_app_url(),
    }


def app_url() -> str:
    """Frontend base URL used to build links sent to users."""
    return _config()["app_url"]


class EmailNotConfigured(RuntimeError):
    """Raised when a send is attempted without the settings to make it."""


def can_send() -> bool:
    """Whether this install has a mail server, for a page that must not promise one."""
    cfg = _config()
    return bool(cfg["host"] and cfg["from_email"])


def _send(to_email: str, subject: str, html: str, text: str) -> None:
    cfg = _config()
    missing = [name for name, value in (
        ("SMTP_HOST", cfg["host"]),
        ("SMTP_FROM", cfg["from_email"]),
    ) if not value]
    if missing:
        raise EmailNotConfigured(f"Missing {', '.join(missing)}")

    message = EmailMessage()
    message["From"] = cfg["from_email"]
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(text)
    message.add_alternative(html, subtype="html")

    if cfg["tls"] == "ssl":
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(cfg["host"], cfg["port"], context=context) as server:
            if cfg["username"]:
                server.login(cfg["username"], cfg["password"] or "")
            server.send_message(message)
    else:
        with smtplib.SMTP(cfg["host"], cfg["port"]) as server:
            if cfg["tls"] == "starttls":
                server.starttls(context=ssl.create_default_context())
            if cfg["username"]:
                server.login(cfg["username"], cfg["password"] or "")
            server.send_message(message)


def send_workspace_invite(to_email: str, workspace_name: str, token: str, inviter_name: str = "Your team") -> str:
    """Send a workspace invite email.

    Returns the invite URL on success. Raises rather than returning a falsy
    value the caller can ignore: a failed send must not read as "Invite sent",
    leaving a row nobody was ever told about.
    """
    cfg = _config()
    invite_url = f"{cfg['app_url']}/#/invite/{token}"

    # The link, plainly, and nothing to press. No em dashes, per the house
    # style for anything a customer reads.
    html = f"""
        <div style="font-family: sans-serif; max-width: 480px; margin: 0 auto; padding: 32px;">
            <h2 style="color: #0062b1;">You've been invited</h2>
            <p>{inviter_name} has invited you to <strong>{workspace_name}</strong> on Syntext, your team's shared knowledge base.</p>
            <p>Open this link to accept:</p>
            <p style="word-break: break-all; font-size: 15px;">
                <a href="{invite_url}" style="color: #0062b1;">{invite_url}</a>
            </p>
            <p style="color: #888; font-size: 13px;">This invite expires in 7 days.<br>
               If you weren't expecting this, you can ignore it.</p>
        </div>
    """
    text = (
        f"{inviter_name} has invited you to {workspace_name} on Syntext, "
        "your team's shared knowledge base.\n\n"
        f"Open this link to accept:\n{invite_url}\n\n"
        "This invite expires in 7 days. If you weren't expecting this, you can ignore it.\n"
    )

    _send(
        to_email,
        f"{inviter_name} invited you to join their knowledge base on Syntext",
        html,
        text,
    )
    logger.info(f"Invite email sent to {to_email} for workspace '{workspace_name}'")
    return invite_url


def send_password_reset(to_email: str, token: str) -> str:
    """Send a password reset link. Returns the URL, or raises EmailNotConfigured.

    The caller swallows EmailNotConfigured on purpose: a reset request must
    answer the same way whether or not mail is set up and whether or not the
    address exists, so the absence of SMTP cannot be used to probe either.
    """
    cfg = _config()
    reset_url = f"{cfg['app_url']}/#/reset-password/{token}"

    html = f"""
        <div style="font-family: sans-serif; max-width: 480px; margin: 0 auto; padding: 32px;">
            <h2 style="color: #0062b1;">Reset your password</h2>
            <p>Someone asked to reset the password for this account on Syntext.
               If that was you, open this link to choose a new one:</p>
            <p style="word-break: break-all; font-size: 15px;">
                <a href="{reset_url}" style="color: #0062b1;">{reset_url}</a>
            </p>
            <p style="color: #888; font-size: 13px;">This link expires in one hour and can be used once.<br>
               If you did not ask for this, you can ignore it and nothing changes.</p>
        </div>
    """
    text = (
        "Someone asked to reset the password for this account on Syntext.\n\n"
        f"If that was you, open this link to choose a new one:\n{reset_url}\n\n"
        "This link expires in one hour and can be used once. If you did not ask "
        "for this, you can ignore it and nothing changes.\n"
    )

    _send(to_email, "Reset your Syntext password", html, text)
    logger.info(f"Password reset email sent to {to_email}")
    return reset_url
