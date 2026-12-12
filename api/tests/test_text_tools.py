"""Tools that answer with text: Summarize (no AI model) and Chat."""
import pytest
from fastapi import HTTPException

import api.builtin  # noqa: F401
from api import addon
from api.addon import jobs
from api.addon.context import Context, Device
from api.builtin.summarize import _mend, overview, summarize
from api.services import llm_service

pytestmark = pytest.mark.asyncio

LEASE = [
    {"page": 1, "text": "# Office lease\n\nThis lease is between Maple Property and the tenant for the office at 12 Elm Street. "
                        "The term of the lease is five years from 1 March 2026.\n\nConfidential copy for the tenant only, do not share it."},
    {"page": 2, "text": "The tenant pays the rent of 4,200 dollars on the first day of each month. "
                        "Late rent is charged a fee of two percent for each week it is late.\n\n"
                        "| Month | Rent |\n|---|---|\n| March | 4,200 |\n\n"
                        "Confidential copy for the tenant only, do not share it."},
    {"page": 3, "text": "Either the landlord or the tenant may end the lease with six months of written notice. "
                        "The deposit is returned to the tenant within thirty days of the end of the lease.\n\n"
                        "Confidential copy for the tenant only, do not share it."},
]


def _ctx(store, person):
    return Context(user_id=person, language=None, device=Device(), store=store)


async def test_every_sentence_is_the_documents_own_with_its_page():
    found = summarize(LEASE)
    pages = {p["page"]: p["text"] for p in LEASE}
    assert 3 <= len(found["sentences"]) <= 5
    for s in found["sentences"]:
        assert s["text"] in pages[s["page"]]
        assert "Confidential copy" not in s["text"]      # on every page: a footer, not a point
        assert "|" not in s["text"]
    assert [s["page"] for s in found["sentences"]] == sorted(s["page"] for s in found["sentences"])


async def test_forms_diagrams_and_codes_are_not_sentences():
    junk = [{"page": 1, "text": "❑ Yes ❑ No C. At least one individual trained in infection prevention is assigned here.\n\n"
                                "HIGH VOLTAGE LOW VOLTAGE FIELD RELAY THERMOSTAT WIRING NOTE CONTROL BOARD SEE NOTES HERE.\n\n"
                                "Page 8 0 10 20 30 40 50 60 70 80 90 Central Bank Gold Share of the total reserves held.\n\n"
                                "Contents ........ 4 Introduction ........ 7 Safety ........ 12 Wiring ........ 19."}]
    assert summarize(junk)["sentences"] == []
    assert summarize([])["sentences"] == []


async def test_broken_words_are_mended_only_as_the_document_spells_them():
    blocks = [(1, "Supplemental wages are taxed."), (2, "The supple- mental wages, and Haupt- und Nebenkosten.")]
    assert _mend(blocks)[1] == (2, "The supplemental wages, and Haupt- und Nebenkosten.")


async def test_a_heading_above_its_text_is_not_part_of_the_sentence():
    page = [{"page": 1, "text": "Cancellation policy\nPatients who cancel less than 24 hours before their visit pay a fee of 50 dollars."}]
    assert summarize(page)["sentences"][0]["text"].startswith("Patients who cancel")


async def test_footnote_marks_and_tags_are_left_out():
    page = [{"page": None, "text": "Fluoride helps prevent decay by binding to the crystals in enamel.<sup>\\[123\\]</sup> "
                                   "Bacteria in <i>plaque</i> turn sugar into acid that wears the enamel away.\n\n"
                                   "↑ Oral health topics about the enamel and decay, archived at the Wayback Machine, by the association."}]
    assert [s["text"] for s in summarize(page)["sentences"]] == [
        "Fluoride helps prevent decay by binding to the crystals in enamel.",
        "Bacteria in plaque turn sugar into acid that wears the enamel away."]


async def test_chinese_is_split_and_joined_without_spaces():
    pages = [{"page": 1, "text": "本出版物阐述了纳税人的权利，以及税务审查、上诉、征收和退税的流程。"
                                 "纳税人有权要求国税局进行任何合法且必要的调查或执法 行动。纳税人有权将他们的案件提交至法院。"}]
    found = summarize(pages)["sentences"]
    assert len(found) == 3
    assert all(" " not in s["text"] for s in found)


async def test_a_spreadsheet_shows_its_columns_and_first_rows():
    rows = [[str(i), "x"] for i in range(40)]
    assert overview([{"name": "Jan", "headers": ["Id", "Name"], "rows": rows}, {"name": "Empty", "headers": [], "rows": []}]) == [
        {"name": "Jan", "headers": ["Id", "Name"], "columns": 2, "row_count": 40, "rows": rows[:5]}]


async def test_summarize_runs_without_the_model(store, tenant, monkeypatch):
    async def no_model(*a, **k):
        raise AssertionError("Summarize asked the AI model")
    monkeypatch.setattr(llm_service, "gradient_chat", no_model)

    ws = await tenant.workspace("Summaries")
    ctx = _ctx(store, tenant.owner)
    file_id = await addon.results.save_file(ctx, ws, filename="lease.md", data=b"x")

    async def pages(c, fid):
        assert fid == file_id
        return LEASE
    monkeypatch.setattr(addon.documents, "pages", pages)
    job_id = await addon.tools.run(ctx, ws, "syntext", "summarize", {"document": file_id})
    assert await jobs.run_job(store, job_id) == "succeeded"
    text = (await jobs.get(ctx, job_id))["text"]
    assert text["title"] == "lease.md" and text["passages"]
    assert all(p["file_id"] == file_id and p["page"] in (1, 2, 3) for p in text["passages"])
    listed = {t["name"]: t for t in await addon.tools.available(ctx, ws)}
    assert listed["summarize"]["uses_model"] is False and listed["tidy"]["uses_model"] is True
    assert "chat" not in listed  # its own place in the app


async def test_a_tool_that_promised_no_model_cannot_ask_one(store, tenant):
    ctx = addon.Job(user_id=tenant.owner, language=None, device=Device(), store=store, uses_model=False)
    with pytest.raises(ValueError, match="uses_model=False"):
        await addon.models.ask(ctx, "hello")
    with pytest.raises(ValueError, match="uses_model=False"):
        await addon.answers.ask(ctx, 1, "hello")


async def test_chat_is_a_tool_and_its_answer_is_the_askers_alone(store, tenant, monkeypatch):
    from api.workflows import tasks
    asked = {}

    async def pipeline(**kw):
        asked.update(kw)
        return {"response": "Two percent a week. [lease.md, page 2](/d/1)",
                "context_chunks": [{"file_id": 1, "file_name": "lease.md", "page_number": 2}] * 2}
    monkeypatch.setattr(tasks, "run_query_pipeline", pipeline)
    ws = await tenant.workspace("Chat tool")
    ctx = _ctx(store, tenant.owner)
    job_id = await addon.tools.run(ctx, ws, "syntext", "chat", {"question": "What is the late fee?"})
    assert await jobs.run_job(store, job_id) == "succeeded"
    assert asked["workspace_id"] == ws and asked["message"] == "What is the late fee?"
    text = (await jobs.get(ctx, job_id))["text"]
    assert text["text"].startswith("Two percent") and text["sources"] == [
        {"file_id": 1, "file_name": "lease.md", "page": 2, "place": "page 2"}]
    row = await jobs._row(store, job_id)
    assert jobs._public(row, viewer=-1)["text"] is None

    # Somebody else's conversation is not found.
    job_id = await addon.tools.run(ctx, ws, "syntext", "chat", {"question": "And then?", "conversation": 999999999})
    assert await jobs.run_job(store, job_id) == "failed"
