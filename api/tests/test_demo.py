"""The homepage demo (api/demo.py): off by default, limited, and nothing kept."""
import asyncio
import io
import json
import zipfile

import pytest

from api import addon, demo
from api.core.storage_backends import get_backend
from api.routes import demo as routes

pytestmark = pytest.mark.asyncio(loop_scope="session")


class FakeRedis:
    def __init__(self):
        self.kv, self.q = {}, []

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    async def get(self, key):
        return self.kv.get(key)

    async def ttl(self, key):
        return 130

    async def delete(self, *keys):
        for k in keys:
            self.kv.pop(k, None)

    async def rpush(self, _, value):
        self.q.append(value)

    async def lpush(self, _, value):
        self.q.insert(0, value)


class FakeReader:
    """Answers in place of the reading process."""

    def __init__(self, answer=None, hang=False):
        self.answer, self.hang, self.stopped, self.items = answer, hang, 0, []

    async def read(self, item):
        self.items.append(item)
        if self.hang:
            await asyncio.sleep(60)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    async def stop(self):
        self.stopped += 1


DONE = {"result": {"title": "T", "url": None, "passages": [{"text": "A sentence.", "place": "page 1"}],
                   "tables": [], "note": None}}


@pytest.fixture
async def redis(store, monkeypatch):
    fake = FakeRedis()

    async def client():
        return fake
    monkeypatch.setattr(demo, "_redis", client)
    monkeypatch.setattr(routes, "_speech", (1e12, True))
    await demo._change_recent(store, lambda links: [])
    yield fake
    from sqlalchemy import text
    async with store.file_repo.get_async_session() as session:
        async with session.begin():
            await session.execute(text("DELETE FROM addon_settings WHERE key IN ('demo', 'demo_recent')"))


@pytest.fixture
async def on(redis, client, tenant, monkeypatch):
    # A test company is not the install's own, so say who is admin here.
    async def admin(self):
        return self.user_id == tenant.owner
    monkeypatch.setattr(addon.Context, "is_install_admin", admin)
    r = await client.as_(tenant.owner).put("/api/v1/demo/settings", json={"on": True})
    assert r.status_code == 200, r.text
    return client.as_(tenant.owner)


def _files():
    return list(get_backend().list_prefix(demo.PREFIX))


async def _send(client, name="notes.md", body=b"# Notes\n\nHello there.", visitor="8.8.8.8"):
    return await client.post("/api/v1/demo/file", content=body,
                             headers={"X-File-Name": name, "CF-Connecting-IP": visitor, "Content-Type": "text/plain"})


async def test_off_until_an_admin_turns_it_on(redis, client, tenant):
    me = client.as_(tenant.owner)
    assert (await me.get("/api/v1/demo")).json() == {"on": False}
    assert (await _send(me)).status_code == 404
    staff = await tenant.member("demo-staff")
    assert (await client.as_(staff).put("/api/v1/demo/settings", json={"on": True})).status_code == 403
    assert (await client.as_(staff).delete("/api/v1/demo/links/x")).status_code == 403


async def test_a_file_is_read_then_deleted(on, store, redis):
    job_id = (await _send(on, name="../../Offer letter.md")).json()["id"]
    assert _files() and all("Offer" not in p for p in _files())
    assert (await on.get(f"/api/v1/demo/results/{job_id}")).json()["status"] == "waiting"
    await demo.handle(store, FakeReader(DONE), job_id, lambda: False)
    found = (await on.get(f"/api/v1/demo/results/{job_id}")).json()
    assert found["status"] == "done" and found["name"] == "Offer letter.md"
    assert found["result"]["passages"][0]["place"] == "page 1"
    assert "slots" not in found and "path" not in found
    assert _files() == []
    assert await demo.recent(store) == []          # a file is never listed
    assert (await on.get("/api/v1/demo/results/guess")).status_code == 404


async def test_the_model_sums_up_what_was_read_and_its_text_is_not_kept(on, store, redis, monkeypatch):
    from api.services import llm_service
    asked = []

    async def chat(prompt, **kw):
        asked.append(prompt)
        return "  A short summary.  " if len(asked) == 1 else ""
    monkeypatch.setattr(llm_service, "gradient_chat", chat)
    read = {"result": {**DONE["result"], "source": "Every word that was read."}}
    for want in ("A short summary.", None):          # the second time the model gives nothing
        job_id = (await _send(on, name="notes.md")).json()["id"]
        await demo.handle(store, FakeReader(read), job_id, lambda: False)
        found = (await on.get(f"/api/v1/demo/results/{job_id}")).json()["result"]
        assert found["text"] == want and found["passages"] and "source" not in found
    assert "Every word that was read." in asked[0]
    job = {"id": demo.new_id(), "kind": "page", "name": "x", "url": "https://example.com/a", "slots": []}
    asked.clear()
    await demo.expect(job)
    await demo.handle(store, FakeReader({"result": {**read["result"], "url": job["url"]}}), job["id"], lambda: False)
    listed = (await demo.recent(store))[0]
    assert listed["text"] == "A short summary." and "source" not in listed
    assert "never name" not in asked[0]              # read, so a name is spelled as written
    job = {**job, "id": demo.new_id(), "kind": "video", "url": "https://www.youtube.com/watch?v=abc"}
    await demo.expect(job)
    await demo.handle(store, FakeReader(read), job["id"], lambda: False)
    assert "never name" in asked[1]                  # heard, so it may not be


async def test_the_limits_hold_across_visitors_and_for_one(on, redis):
    assert (await _send(on, "a.csv", b"a,b\n1,2", "8.8.8.8")).status_code == 202
    other = await _send(on, "b.csv", b"a,b\n1,2", "1.1.1.1")
    assert other.status_code == 429 and other.json()["detail"] == {
        "message": "Others are trying this right now. Try again in 3 min.", "minutes": 3, "mine": False}
    for _ in range(2):
        assert (await _send(on, "c.md", visitor="8.8.8.8")).status_code == 202
    mine = await _send(on, "d.md", visitor="8.8.8.8")
    assert mine.status_code == 429 and mine.json()["detail"]["mine"] is True


async def test_what_is_refused_takes_no_slot(on, redis):
    assert (await _send(on, "x.exe")).status_code == 415
    assert (await _send(on, "x.md", b"")).status_code == 400
    assert (await _send(on, "x.csv", b"x" * (demo.MAX_MB["spreadsheet"] * 1024 * 1024 + 1))).status_code == 413
    assert (await on.post("/api/v1/demo/link", json={"url": "ftp://x"})).status_code == 400
    assert redis.kv == {} and _files() == []


async def test_an_unreadable_file_frees_the_kind_but_still_counts_for_the_visitor(on, store, redis):
    job_id = (await _send(on, "a.csv", b"a")).json()["id"]
    reader = FakeReader(RuntimeError("crashed"))
    await demo.handle(store, reader, job_id, lambda: False)
    found = await demo.result(job_id)
    assert found["status"] == "failed" and found["error"] == demo.UNREADABLE and reader.stopped
    assert "demo:slot:spreadsheet:0" not in redis.kv
    assert [k for k in redis.kv if k.startswith("demo:slot:visitor")]
    assert _files() == []


async def test_a_customers_upload_takes_over_and_the_visitor_goes_back_in_line(on, store, redis):
    job_id = (await _send(on)).json()["id"]
    redis.q.clear()
    reader = FakeReader(hang=True)
    await demo.handle(store, reader, job_id, lambda: True)
    assert redis.q == [job_id] and reader.stopped and _files()
    assert (await demo.result(job_id))["status"] == "waiting"
    for _ in range(demo.MAX_INTERRUPTIONS - 1):
        await demo.handle(store, reader, job_id, lambda: True)
    assert (await demo.result(job_id))["error"] == demo.BUSY and _files() == []


async def test_public_links_are_listed_ten_at_most_and_removable(on, store, redis):
    def answer(url):
        return {"result": {**DONE["result"], "title": url, "url": url}}

    async def read(url, kind="page"):
        job = {"id": demo.new_id(), "kind": kind, "name": url, "url": url, "slots": []}
        await demo.expect(job)
        await demo.handle(store, FakeReader(answer(url)), job["id"], lambda: False)
    for n in range(12):
        await read(f"https://example.com/{n}")
    await read("https://example.com/5")                       # again: moves up, not twice
    await read("https://example.com/private?token=abc")       # may be somebody's own page
    await read("https://www.youtube.com/watch?v=abc", "video")
    links = (await on.get("/api/v1/demo")).json()["links"]
    urls = [l["url"] for l in links]
    assert len(urls) == 10 and urls[0].endswith("v=abc") and urls[1].endswith("/5") and len(set(urls)) == 10
    assert not any("token" in u for u in urls)
    assert (await on.delete(f"/api/v1/demo/links/{links[0]['id']}")).status_code == 204
    assert len(await demo.recent(store)) == 9
    await on.put("/api/v1/demo/settings", json={"on": True, "show_links": False})
    assert (await on.get("/api/v1/demo")).json()["links"] == []


async def test_leftover_files_are_swept_but_not_one_still_waiting(on, redis):
    await _send(on)
    get_backend().save("demo/gone.md", b"x", "text/markdown")
    assert await demo.sweep() == 1 and len(_files()) == 1


def test_the_reader_starts_without_the_installs_secrets(monkeypatch):
    for k in ("DATABASE_PASSWORD", "MODEL_ACCESS_KEY", "INTERNAL_API_SECRET", "REDIS_URL", "VOYAGE_API_KEY"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setenv("SPEECH_URL", "http://speech:8000")
    env = demo.Reader.environment()
    assert "SPEECH_URL" in env and "PATH" in env
    assert not {"DATABASE_PASSWORD", "MODEL_ACCESS_KEY", "INTERNAL_API_SECRET", "REDIS_URL", "VOYAGE_API_KEY"} & set(env)


def test_a_visitor_behind_the_tunnel_is_told_apart():
    a = demo.visitor_of("172.18.0.5", {"cf-connecting-ip": "8.8.8.8"})
    assert a != demo.visitor_of("172.18.0.5", {"cf-connecting-ip": "8.8.4.4"})
    assert a == demo.visitor_of("8.8.8.8", {"cf-connecting-ip": "1.1.1.1"})  # reached directly: the header is ignored
    assert "8.8.8.8" not in a


def test_a_spreadsheet_and_a_zip_bomb(monkeypatch):
    get_backend().save("demo/s.csv", b"Name,Cost\nA,1\nB,2\n", "text/csv")
    found = demo.read_item({"id": "s", "kind": "spreadsheet", "name": "costs.csv", "path": "demo/s.csv"})
    assert found["tables"][0]["headers"] == ["Name", "Cost"] and found["tables"][0]["row_count"] == 2
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a", b"0" * 2000)
    monkeypatch.setattr(demo, "MAX_UNZIPPED", 1000)
    with pytest.raises(demo.Refused, match="too large"):
        demo._check_unzipped(held.getvalue())
    with pytest.raises(demo.Refused):
        demo._check_unzipped(b"not a zip")


def test_a_long_pdf_stops_at_the_page_limit_or_the_time_limit(monkeypatch):
    import pypdfium2
    from api.ingestion import docling_processor

    made, out = pypdfium2.PdfDocument.new(), io.BytesIO()
    for _ in range(30):
        made.new_page(200, 200)
    made.save(out)

    def read(data, filename):
        n = len(pypdfium2.PdfDocument(data))
        return {"units": [{"page_num": i + 1, "page_text": f"p{i}"} for i in range(n)], "paged": True}
    monkeypatch.setattr(docling_processor, "read_document", read)
    pages, done, total = demo._read_pdf(out.getvalue())
    assert (done, total) == (demo.MAX_PAGES, 30) and [p["page"] for p in pages] == list(range(1, 21))
    ticks = iter([0, 0, 1000, 1000])
    monkeypatch.setattr(demo.time, "monotonic", lambda: next(ticks))
    assert demo._read_pdf(out.getvalue())[1] == demo.PAGES_AT_ONCE
    with pytest.raises(demo.Refused, match="password"):
        demo._read_pdf(b"not a pdf")
