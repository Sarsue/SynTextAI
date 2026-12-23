"""Serving a stored document to the viewer's iframe, on the local backend.

The iframe cannot send a login header, so the link that opens a document carries
its own proof: an expiry and an HMAC over the object path. These tests pin the
two halves of that bargain. The link has to actually open the file and render it
inline, or citations are dead; and nothing but a link this app signed, still
in date, for that exact path, may open anything, or the signature is theatre.
"""
import time
from urllib.parse import urlparse, parse_qs

import pytest

from api.core.utils import generate_signed_url, canonical_document_url
from api.core.storage_backends import get_backend, SIGNED_URL_TTL


def _store(object_path: str, data: bytes = b"%PDF-1.4 body", content_type="application/pdf") -> str:
    """Put an object on the backend and return its stable file_url."""
    get_backend().save(object_path, data, content_type)
    return canonical_document_url(object_path)


def _path_and_query(signed_url: str):
    parsed = urlparse(signed_url)
    q = parse_qs(parsed.query)
    return parsed.path, int(q["e"][0]), q["s"][0]


@pytest.mark.asyncio
async def test_a_signed_link_opens_the_document_inline(client):
    """The whole point: a valid link streams the real bytes, and tells the
    browser to render rather than download, so #page=N lands on a page."""
    file_url = _store("workspaces/7/12-manual.pdf", b"%PDF-1.4 hello")
    signed = generate_signed_url(file_url)
    assert signed, "a stored file must sign"
    path, e, s = _path_and_query(signed)
    # The path ends in the real extension, which is what the viewer and Chrome's
    # PDF plugin key off.
    assert path.endswith("/workspaces/7/12-manual.pdf")

    r = await client.as_(None).get(path, params={"e": e, "s": s})
    assert r.status_code == 200
    assert r.content == b"%PDF-1.4 hello"
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.headers["content-disposition"] == "inline"


@pytest.mark.asyncio
async def test_a_download_link_saves_the_file_under_its_own_name(client):
    """Not under the row id storage puts in front of it."""
    signed = generate_signed_url(_store("workspaces/7/12-Prüf-liste.xlsx", b"PK"), download=True)
    path, e, s = _path_and_query(signed)
    assert "download=true" in signed
    r = await client.as_(None).get(path, params={"e": e, "s": s, "download": "true"})
    assert r.status_code == 200 and r.content == b"PK"
    assert r.headers["content-disposition"] == "attachment; filename*=UTF-8''Pr%C3%BCf-liste.xlsx"


@pytest.mark.asyncio
async def test_a_tampered_path_is_refused(client):
    """A signature is for one exact path. Point it at another object and it must
    fail, or anyone could read any file by editing the path."""
    _store("workspaces/7/12-manual.pdf")
    other_url = _store("workspaces/7/99-secret.pdf", b"%PDF other tenant")
    signed = generate_signed_url(_store("workspaces/7/12-manual.pdf"))
    _, e, s = _path_and_query(signed)

    # Reuse the signature from the first file against the second file's path.
    r = await client.as_(None).get(
        "/api/v1/files/raw/workspaces/7/99-secret.pdf", params={"e": e, "s": s}
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_an_expired_link_is_refused(client):
    """The link is short-lived on purpose; past its expiry it is just text."""
    file_url = _store("workspaces/7/12-manual.pdf")
    signed = generate_signed_url(file_url)
    path, _, s = _path_and_query(signed)

    # A plausible but past expiry. The signature does not even need to match:
    # the expiry is checked and the HMAC covers the expiry, so a changed expiry
    # also invalidates the signature. Either way, refused.
    r = await client.as_(None).get(path, params={"e": int(time.time()) - 5, "s": s})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_a_missing_signature_is_refused(client):
    """No signature, no file. The route has no other way in."""
    _store("workspaces/7/12-manual.pdf")
    r = await client.as_(None).get("/api/v1/files/raw/workspaces/7/12-manual.pdf")
    assert r.status_code == 422  # the query params are required


@pytest.mark.asyncio
async def test_a_valid_link_to_a_missing_file_is_a_plain_404(client):
    """A correctly signed link whose object is gone returns the same 404 as a
    bad signature, so a probe cannot tell 'wrong signature' from 'no such file'
    and cannot map what exists."""
    # Sign for a path we never store.
    signed = generate_signed_url(canonical_document_url("workspaces/7/404-gone.pdf"))
    path, e, s = _path_and_query(signed)
    r = await client.as_(None).get(path, params={"e": e, "s": s})
    assert r.status_code == 404


def test_the_backend_moves_and_lists_and_deletes_by_prefix():
    """The workspace-keyed layout the delete and move paths rely on."""
    backend = get_backend()
    backend.save("workspaces/3/1-a.pdf", b"a", "application/pdf")
    backend.save("workspaces/3/2-b.pdf", b"b", "application/pdf")

    assert set(backend.list_prefix("workspaces/3/")) == {
        "workspaces/3/1-a.pdf",
        "workspaces/3/2-b.pdf",
    }

    assert backend.move("workspaces/3/1-a.pdf", "workspaces/9/1-a.pdf") is True
    assert backend.read("workspaces/3/1-a.pdf") is None
    assert backend.read("workspaces/9/1-a.pdf") == b"a"
    # Moving something that is not there fails rather than inventing an empty file.
    assert backend.move("workspaces/3/nope.pdf", "workspaces/9/nope.pdf") is False

    backend.delete("workspaces/3/2-b.pdf")
    assert backend.read("workspaces/3/2-b.pdf") is None


def test_a_path_that_escapes_the_root_reads_nothing():
    """An object path ending in a crafted filename cannot climb out of the
    storage directory. The signature already binds the path, but the backend
    refuses traversal on its own too."""
    backend = get_backend()
    assert backend.read("../../../../etc/passwd") is None
    assert backend.exists("../../secret") is False


@pytest.mark.asyncio
async def test_a_recording_seeks_by_range(client):
    """A citation into a recording opens the player at #t=; the player seeks by
    asking for byte ranges, so the link must answer them."""
    file_url = _store("workspaces/7/13-call.mp3", bytes(range(256)) * 4, "audio/mpeg")
    path, e, s = _path_and_query(generate_signed_url(file_url))
    r = await client.as_(None).get(path, params={"e": e, "s": s}, headers={"Range": "bytes=10-19"})
    assert r.status_code == 206
    assert r.content == bytes(range(10, 20))
    assert r.headers["content-type"].startswith("audio/mpeg")
    assert r.headers["content-disposition"] == "inline"


def test_a_stream_is_saved_without_reading_it_whole():
    import io
    backend = get_backend()
    backend.save_stream("workspaces/7/14-long.mp4", io.BytesIO(b"x" * 3_000_000), "video/mp4")
    path = backend.local_path("workspaces/7/14-long.mp4")
    assert path is not None and path.stat().st_size == 3_000_000
    assert backend.local_path("workspaces/7/none.mp4") is None
