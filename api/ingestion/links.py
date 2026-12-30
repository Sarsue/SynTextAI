"""A link, read like an upload: YouTube videos and web pages.

    kind_of(url)              "youtube", "web", or raises LinkRefused
    read_web_page(url)        (title, markdown): the page's main text
    youtube_info(url)         {"id", "title", "duration", "filesize"}
    fetch_youtube_audio(url, object_path)   the audio track, into storage

WHAT HAPPENS TO EACH

A web page is fetched and cut down to its main text (trafilatura drops the
menus, footers and adverts) at the moment it is added, stored as "<title>.md",
and read by the ordinary Markdown path. What is stored is the page as it was
when added; a later edit to the page is not seen.

A YouTube video is checked at once (it exists, it is not too long) and named
"<title>.m4a"; the worker then downloads only its audio track into storage
and the media reader transcribes it (media.py), so it is cited by the minute
and plays in the app like an uploaded recording.

SAFETY

The server fetches what a person pastes, so a link must not reach the
server's own network: only http and https, and every address a host resolves
to, on the first request and on every redirect, must be public (not loopback,
private, link-local or reserved). The connection is then made to the address
that was checked, not to the name again, so a host cannot answer with a public
address for the check and a private one for the connection.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Tuple
from urllib.parse import urljoin, urlparse

import httpcore
import httpx

logger = logging.getLogger(__name__)

MAX_PAGE_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5
FETCH_TIMEOUT_S = 20.0
# yt-dlp is asked for audio no bigger than the media limit; this caps length
# too, so a 12-hour livestream is refused rather than transcribed for an hour.
MAX_VIDEO_SECONDS = int(os.getenv("MAX_VIDEO_SECONDS", str(4 * 3600)))
USER_AGENT = "SyntextLinkReader/1.0 (+https://github.com/Sarsue/SynTextAI)"

_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}


class LinkRefused(ValueError):
    """A link that cannot be read; the message is shown to the person."""


def kind_of(url: str) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise LinkRefused("Paste a full link that starts with http:// or https://")
    host = parsed.hostname.lower()
    if host in _YOUTUBE_HOSTS:
        if host == "youtu.be" or parsed.path.startswith(("/watch", "/shorts/", "/live/", "/embed/")):
            return "youtube"
        raise LinkRefused("That YouTube link is not a single video")
    return "web"


def _public_address(host: str, port: int) -> str:
    """An address for `host` that is safe to connect to; all of them must be."""
    try:
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise LinkRefused(f"Could not find {host}")
    for *_, sockaddr in answers:
        ip = ipaddress.ip_address(sockaddr[0].split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise LinkRefused("That link points inside a private network")
    # IPv4 first: a container often has no IPv6 route out.
    return sorted((a[4][0] for a in answers), key=lambda a: ":" in a)[0]


class _CheckedConnections(httpcore.SyncBackend):
    """Looks a host up once, checks the answer, and connects to that answer."""

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        return super().connect_tcp(_public_address(host, port), port, timeout=timeout,
                                   local_address=local_address, socket_options=socket_options)


def _transport() -> httpx.HTTPTransport:
    transport = httpx.HTTPTransport()
    # httpx has no argument for this. test_links.py fails if the attribute moves.
    transport._pool._network_backend = _CheckedConnections()
    return transport


def safe_get(url: str) -> Tuple[str, bytes, str]:
    """GET a public URL, following redirects one at a time and checking each.

    Returns (final url, body, content type). Blocking; call off the loop.
    """
    current = url
    with httpx.Client(timeout=FETCH_TIMEOUT_S, follow_redirects=False, transport=_transport(), trust_env=False,
                      headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain;q=0.9,*/*;q=0.1"}) as client:
        for _ in range(MAX_REDIRECTS + 1):
            parsed = urlparse(current)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise LinkRefused("That link redirects somewhere that cannot be read")
            with client.stream("GET", current) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    current = urljoin(current, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    raise LinkRefused(f"The page answered {r.status_code}")
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_PAGE_BYTES:
                        raise LinkRefused("That page is too large to read")
                return current, bytes(body), r.headers.get("content-type", "")
    raise LinkRefused("That link redirects too many times")


def _safe_name(title: str, fallback: str) -> str:
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", title or "").strip()
    name = re.sub(r"\s+", " ", name)[:120].strip(" .")
    return name or fallback


def read_web_page(url: str) -> Tuple[str, str]:
    """(file name, Markdown) for a web page's main text. Blocking."""
    import trafilatura

    final_url, body, content_type = safe_get(url)
    if "html" not in content_type and "text/plain" not in content_type:
        raise LinkRefused("That link is not a web page. Download the file and upload it instead.")
    html = body.decode("utf-8", errors="replace")
    if "text/plain" in content_type:
        text, title = html, ""
    else:
        text = trafilatura.extract(html, url=final_url, output_format="markdown",
                                   include_tables=True, include_links=False, favor_recall=True)
        meta = trafilatura.extract_metadata(html, default_url=final_url)
        title = (meta.title if meta else "") or ""
        # "disease.<sup>\\[12\\]</sup>": footnote marks, noise to search and to a reader.
        text = re.sub(r"<sup>\s*\\?\[[^<\]]*\]\s*</sup>", "", text or "")
    if not text or len(text.strip()) < 40:
        raise LinkRefused("No readable text was found on that page")
    host = urlparse(final_url).hostname or "page"
    name = _safe_name(title, host)
    # The source goes at the top of the stored text, so the page says where
    # it came from wherever it is cited or opened.
    heading = title or name
    body = text.strip()
    if body.lstrip("# ").startswith(heading):
        body = body.split("\n", 1)[1].strip() if "\n" in body else ""
    markdown = f"# {heading}\n\nSource: {final_url}\n\n{body}\n"
    return f"{name}.md", markdown


def youtube_info(url: str) -> Dict[str, Any]:
    """Title, length and audio size, without downloading. Blocking."""
    import yt_dlp

    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True,
            "format": "bestaudio[ext=m4a]"}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        logger.warning(f"YouTube lookup failed for {url}: {e}")
        raise LinkRefused("That video could not be found, or it is private")
    if info.get("is_live"):
        raise LinkRefused("Live streams cannot be added until they have ended")
    duration = int(info.get("duration") or 0)
    if duration > MAX_VIDEO_SECONDS:
        raise LinkRefused(f"That video is longer than {MAX_VIDEO_SECONDS // 3600} hours")
    return {
        "id": info.get("id"),
        "title": info.get("title") or "",
        "duration": duration,
        "filesize": int(info.get("filesize") or info.get("filesize_approx") or 0),
        "file_name": f"{_safe_name(info.get('title') or '', 'YouTube ' + str(info.get('id')))}.m4a",
    }


# YouTube turns away a request now and then ("403", 2026-12-30: the same video came a minute
# later). Waited for and asked again, twice. When it asks whether this is a person, it is
# not, so nothing here tries again or gets around that.
YOUTUBE_WAITS = (10, 40)
YOUTUBE_REFUSED = "YouTube refused to send this video. Try again in a few minutes, or add the video file itself."


def fetch_youtube_audio(url: str, object_path: str) -> int:
    """Download the video's audio track and store it at object_path.

    Bytes stored. Blocking; the worker calls it before the media reader.
    """
    import yt_dlp
    from api.core.storage_backends import content_type_for, get_backend

    with tempfile.TemporaryDirectory(prefix="syntext-yt-") as tmp:
        opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "noprogress": True,
                "format": "bestaudio[ext=m4a]",
                "outtmpl": str(Path(tmp) / "audio.%(ext)s")}
        for wait in (*YOUTUBE_WAITS, None):
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
                break
            except yt_dlp.utils.DownloadError as e:
                logger.warning(f"YouTube refused {url}: {e}")
                if wait is None or "403" not in str(e):
                    raise LinkRefused(YOUTUBE_REFUSED) from e
            time.sleep(wait)
        files = list(Path(tmp).glob("audio.*"))
        if not files:
            raise RuntimeError("yt-dlp produced no audio file")
        with open(files[0], "rb") as fh:
            get_backend().save_stream(object_path, fh, content_type_for(object_path))
        return files[0].stat().st_size
