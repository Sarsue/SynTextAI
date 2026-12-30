"""Links added as documents (api/ingestion/links.py, POST /api/v1/files/link)."""
import socket

import pytest

from api.ingestion import links
from api.ingestion.links import LinkRefused, kind_of, read_web_page, safe_get

pytestmark = pytest.mark.asyncio(loop_scope="session")


def test_what_kind_of_link_it_is():
    assert kind_of("https://www.youtube.com/watch?v=ZA-tUyM_y7s&list=PL1") == "youtube"
    assert kind_of("https://youtu.be/ZA-tUyM_y7s") == "youtube"
    assert kind_of("https://www.youtube.com/shorts/abc") == "youtube"
    assert kind_of("https://en.wikipedia.org/wiki/Algorithm") == "web"
    for bad in ("ftp://x.com/a", "javascript:alert(1)", "not a link", ""):
        with pytest.raises(LinkRefused):
            kind_of(bad)
    with pytest.raises(LinkRefused, match="single video"):
        kind_of("https://www.youtube.com/playlist?list=PL1")


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.2.3", "192.168.0.10", "169.254.169.254", "::1"])
def test_a_link_into_a_private_network_is_never_fetched(monkeypatch, address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(family, socket.SOCK_STREAM, 6, "", (address, 80))])
    with pytest.raises(LinkRefused, match="private network"):
        safe_get("http://looks-public.example.com/")


def test_the_connection_goes_to_the_address_that_was_checked(monkeypatch):
    """A name that answers public once and private after must not get through."""
    answers = iter(["93.184.216.34", "127.0.0.1"])
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (next(answers), 80))])
    dialled = []

    def dial(address, *a, **k):
        dialled.append(address[0])
        raise OSError("not in a test")
    monkeypatch.setattr(socket, "create_connection", dial)
    with pytest.raises(Exception):
        safe_get("http://rebinds.example.com/")
    assert dialled == ["93.184.216.34"]


def test_a_web_page_is_kept_as_its_main_text_with_its_source(monkeypatch):
    html = ("<html><head><title>Leave policy</title></head><body><nav>Home | About | Login</nav>"
            "<article><h1>Leave policy</h1><p>" + "Staff get 25 days of paid leave a year. " * 8 +
            "</p></article><footer>Copyright</footer></body></html>")
    monkeypatch.setattr(links, "safe_get",
                        lambda url: ("https://example.com/leave", html.encode(), "text/html; charset=utf-8"))
    name, markdown = read_web_page("https://example.com/leave")
    assert name == "Leave policy.md"
    assert markdown.startswith("# Leave policy\n\nSource: https://example.com/leave")
    assert "25 days of paid leave" in markdown
    assert markdown.count("# Leave policy") == 1


def test_a_file_link_is_sent_back_to_uploading(monkeypatch):
    monkeypatch.setattr(links, "safe_get", lambda url: (url, b"%PDF-1.4", "application/pdf"))
    with pytest.raises(LinkRefused, match="upload it"):
        read_web_page("https://example.com/manual.pdf")


async def test_adding_a_link_needs_upload_rights(store, tenant, client):
    ws = await tenant.workspace("Finance")
    reader = await tenant.member(scope="workspace", workspaces=[ws])
    res = await client.as_(reader).post(f"/api/v1/files/link?workspace_id={ws}",
                                        json={"url": "https://example.com/"})
    assert res.status_code == 403


async def test_a_private_link_is_refused_with_the_reason(store, tenant, client):
    ws = await tenant.workspace("Finance")
    res = await client.as_(tenant.owner).post(f"/api/v1/files/link?workspace_id={ws}",
                                              json={"url": "http://localhost:3000/health"})
    assert res.status_code == 400
    assert "private network" in res.json()["detail"]
    assert await store.file_repo.file_name_exists_in_workspace(ws, "localhost.md") is False


async def test_a_web_page_becomes_a_document_and_is_queued(store, tenant, client, monkeypatch):
    ws = await tenant.workspace("Finance")
    monkeypatch.setattr(links, "read_web_page",
                        lambda url: ("Leave policy.md", "# Leave policy\n\nStaff get 25 days.\n"))
    res = await client.as_(tenant.owner).post(f"/api/v1/files/link?workspace_id={ws}",
                                              json={"url": "https://example.com/leave"})
    assert res.status_code == 202, res.text
    assert res.json()["files"][0]["file_name"] == "Leave policy.md"
    assert await store.file_repo.file_name_exists_in_workspace(ws, "Leave policy.md")
    again = await client.as_(tenant.owner).post(f"/api/v1/files/link?workspace_id={ws}",
                                                json={"url": "https://example.com/leave"})
    assert again.status_code == 409


async def test_a_refusal_by_youtube_is_waited_for_and_then_said_plainly(monkeypatch, tmp_path, store, tenant, client):
    import yt_dlp
    said = []

    class Refuses:
        def __init__(self, opts): self.opts = opts
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def download(self, urls):
            message = said.pop(0)
            if message:
                raise yt_dlp.utils.DownloadError(message)
            open(self.opts["outtmpl"].replace("%(ext)s", "m4a"), "wb").write(b"sound")
    waited = []
    monkeypatch.setattr(yt_dlp, "YoutubeDL", Refuses)
    monkeypatch.setattr(links.time, "sleep", waited.append)
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    said[:] = ["HTTP Error 403: Forbidden", None]
    assert links.fetch_youtube_audio("https://youtu.be/x", "workspaces/1/1-a.m4a") == 5 and waited == [10]
    # Asked whether it is a person, it does not try again.
    said[:] = ["Sign in to confirm you're not a bot"]
    with pytest.raises(links.LinkRefused, match="refused to send this video"):
        links.fetch_youtube_audio("https://youtu.be/x", "workspaces/1/1-b.m4a")
    assert waited == [10]

    ws = await tenant.workspace("Why")
    file_id = await store.file_repo.add_file(user_id=tenant.owner, file_name="talk.m4a", file_url="", workspace_id=ws)
    async with store.agent_run_repo.get_async_session() as session:
        from sqlalchemy import text
        await session.execute(text("UPDATE files SET processing_status = 'failed' WHERE id = :f"), {"f": file_id})
        await session.execute(text("INSERT INTO agent_runs (run_type, agent_name, agent_version, status, payload, result, user_id, workspace_id, file_id, priority, attempts, max_attempts) "
                                   "VALUES ('ingest_file', 'ingestion', '1', 'failed', '{}', CAST(:r AS jsonb), :u, :w, :f, 100, 0, 1)"),
                              {"r": '{"plain": "' + links.YOUTUBE_REFUSED + '"}', "u": tenant.owner, "w": ws, "f": file_id})
        await session.commit()
    listed = (await client.as_(tenant.owner).get(f"/api/v1/files?workspace_id={ws}")).json()["items"]
    assert listed[0]["problem"] == links.YOUTUBE_REFUSED
