"""What was read from a document is kept beside it, and goes where it goes.

Reading takes minutes for a manual, and a run stopped by an outage used to
start it again. And a document's pictures used to stay in storage after it was
deleted, and in the old workspace after it was moved (found 2026-12-23).
"""
import gzip
import json

import pytest

from api.core import utils
from api.core.storage_backends import get_backend
from api.ingestion import base_processor, docling_processor
from api.ingestion.docling_processor import READER_VERSION, DoclingProcessor
from api.services.llm_service import ProviderUnavailable

DIM = 1024


@pytest.fixture
def reads(monkeypatch):
    """Docling stood in for, counting how often it is asked."""
    calls = []

    def read(data, filename):
        calls.append(filename)
        return {"units": [{"page_num": n, "text": f"Page {n} torque {n * 5} Nm", "page_text": f"## Page {n}\n\nTorque"}
                          for n in (1, 2)],
                "pictures": {2: b"PNG"}, "paged": True, "document": {"name": filename, "texts": ["Torque é"]}}

    monkeypatch.setattr(docling_processor, "read_document", read)
    return calls


@pytest.fixture
def service(monkeypatch):
    state = {"down": False}

    async def embed(texts, batch_size=50):
        if state["down"]:
            raise ProviderUnavailable("down")
        return [[0.01] * DIM for _ in texts]

    monkeypatch.setattr(base_processor, "get_text_embeddings_in_batches", embed)
    return state


async def _document(store, tenant, name="manual.pdf"):
    ws = await tenant.workspace("Readings")
    file_id = await store.file_repo.add_file(
        user_id=tenant.owner, file_name=name, file_url="", file_size_bytes=1, workspace_id=ws)
    url = await utils.store_document_bytes(b"%PDF", ws, file_id, name)
    await store.file_repo.set_file_url(file_id, url)
    return ws, file_id


async def _process(store, tenant, file_id):
    return await DoclingProcessor(store).process(b"%PDF", file_id, tenant.owner, "manual.pdf")


def _stored(ws):
    return sorted(p.rsplit("/", 1)[-1] for p in get_backend().list_prefix(f"workspaces/{ws}/"))


async def test_a_run_stopped_by_an_outage_does_not_read_the_document_again(store, tenant, reads, service):
    ws, file_id = await _document(store, tenant)
    service["down"] = True
    with pytest.raises(ProviderUnavailable):
        await _process(store, tenant, file_id)
    service["down"] = False
    assert (await _process(store, tenant, file_id))["success"]
    assert len(reads) == 1, "the slow part was done twice"
    pages = await store.file_repo.get_file_pages(file_id)
    assert [p["content"] for p in pages] == ["## Page 1\n\nTorque", "## Page 2\n\nTorque"]
    assert (await store.file_repo.get_page_figure(file_id, 2)).endswith(f"{file_id}-figure-p2.png")

    kept = json.loads(gzip.decompress(get_backend().read(f"workspaces/{ws}/{file_id}-reading.json.gz")))
    assert kept["document"]["texts"] == ["Torque é"], "Docling's own structure was not kept"


async def test_a_reading_by_another_version_is_not_used(store, tenant, reads, service, monkeypatch):
    _, file_id = await _document(store, tenant)
    await _process(store, tenant, file_id)
    monkeypatch.setattr(docling_processor, "READER_VERSION", READER_VERSION + "-next")
    await _process(store, tenant, file_id)
    assert len(reads) == 2


async def test_a_damaged_reading_is_only_read_again(store, tenant, reads, service):
    ws, file_id = await _document(store, tenant)
    get_backend().save(f"workspaces/{ws}/{file_id}-reading.json.gz", b"not gzip", "application/gzip")
    assert (await _process(store, tenant, file_id))["success"]
    assert len(reads) == 1


async def test_deleting_a_document_leaves_nothing_of_it(store, tenant, reads, service, client):
    ws, file_id = await _document(store, tenant)
    await _process(store, tenant, file_id)
    assert len(_stored(ws)) == 3
    # Another document whose id only starts the same way.
    get_backend().save(f"workspaces/{ws}/{file_id}0-other.pdf", b"%PDF", "application/pdf")
    res = await client.as_(tenant.owner).delete(f"/api/v1/files/{file_id}")
    assert res.status_code == 204, res.text
    assert _stored(ws) == [f"{file_id}0-other.pdf"]


async def test_a_moved_document_takes_everything_with_it(store, tenant, reads, service, client):
    ws, file_id = await _document(store, tenant)
    await _process(store, tenant, file_id)
    target = await tenant.workspace("Elsewhere")
    res = await client.as_(tenant.owner).patch(f"/api/v1/files/{file_id}/workspace", json={"workspace_id": target})
    assert res.status_code == 200, res.text
    assert _stored(ws) == []
    assert _stored(target) == [f"{file_id}-figure-p2.png", f"{file_id}-manual.pdf", f"{file_id}-reading.json.gz"]
    figure = await store.file_repo.get_page_figure(file_id, 2)
    assert figure.endswith(f"workspaces/{target}/{file_id}-figure-p2.png")


async def test_pictures_an_earlier_move_left_behind_go_too(store, tenant, reads, service, client):
    """Before this, a move took only the upload."""
    ws, file_id = await _document(store, tenant)
    await _process(store, tenant, file_id)
    target = await tenant.workspace("Moved before")
    record = await store.file_repo.get_file_by_id(file_id)
    moved = utils.move_object_to_workspace(record["file_url"], target)
    async with store.file_repo.get_async_session() as session:
        from sqlalchemy import text
        await session.execute(text("UPDATE files SET workspace_id = :w, file_url = :u WHERE id = :i"),
                              {"w": target, "u": moved, "i": file_id})
        await session.commit()
    assert (await client.as_(tenant.owner).delete(f"/api/v1/files/{file_id}")).status_code == 204
    assert _stored(target) == []
    assert f"{file_id}-figure-p2.png" not in _stored(ws)
