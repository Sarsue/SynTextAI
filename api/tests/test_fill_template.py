"""Fill in a template: what reaches a person's own document, whatever the model writes.

The models here say wrong things on purpose: each was seen on 2026-12-30, or would be
believed because it sits in the company's own form.
"""
import io
import json
import re

import pytest
from docx import Document

import api.builtin  # noqa: F401  declares the built-in tools, as the app and the worker do
from api import addon
from api.addon import jobs
from api.builtin import fill_template as ft
from api.services import llm_service, word_template as wt

PUMP = {"file_id": 1, "file_name": "pump.pdf", "page": 4, "place": "page 4", "text": "The P-200 seal is rated to 8 bar and is replaced every 500 hours."}
OTHER = {"file_id": 2, "file_name": "other.pdf", "page": 1, "place": "page 1", "text": "The Q-9 is rated to 12 bar."}


def blank(kind="text", **more):
    return wt.Blank(1, kind, "Rated pressure", **more)


@pytest.mark.parametrize("given, value", [
    ({"value": "8 bar", "from": 1, "quote": "rated to 8 bar"}, "8 bar"),
    ({"value": "8 bar", "from": 2, "quote": "rated to 8 bar"}, "8 bar"),            # the wrong passage, the right words
    ({"value": "8 bar", "from": 1, "quote": "rated for 8 bar of pressure"}, "8 bar"),   # its own words, but the answer is there
    ({"value": "9 bar", "from": 1, "quote": "rated to 8 bar"}, None),               # a figure nobody wrote
    ({"value": "80 bar", "from": 1, "quote": "rated to 80 bar"}, None),             # nor quoted
    ({"value": "Acme Ltd", "from": 1, "quote": "The P-200 seal, of Acme Ltd"}, None),
    ({"value": "Pump Makers Inc", "from": 1, "quote": "The P-200 seal"}, None),      # a real quote, and a name from nowhere
    ({"value": "3", "from": 1, "quote": "for three years"}, None),
    ({"value": None}, None), ({"value": "Not stated in the passages"}, None), ({"value": "[[1]]"}, None), ({}, None),
])
def test_an_answer_needs_words_and_figures_that_are_there(given, value):
    found, _ = ft.check(blank(), given, [PUMP, OTHER], "", "30 December 2026")
    assert (found.value if found else None) == value


def test_choices_tables_dates_and_what_was_typed():
    pick = blank("choice", options=["Yes", "No"])
    assert ft.check(pick, {"value": "yes", "from": 1, "quote": "rated to 8 bar"}, [PUMP], "", "")[0].value == "Yes"
    assert ft.check(pick, {"value": "Maybe", "from": 1, "quote": "rated to 8 bar"}, [PUMP], "", "")[0] is None
    assert ft.check(pick, {"value": "Yes; No", "from": 1, "quote": "rated to 8 bar"}, [PUMP], "", "")[0] is None
    rows = blank("rows", columns=["Part", "Hours"])
    assert ft.check(rows, {"value": [["Seal", "500"], [None, ""], ["Seal"]], "from": 1, "quote": "every 500 hours"}, [PUMP], "", "")[0].value == [["Seal", "500"], ["Seal", ""]]
    assert ft.check(rows, {"value": [["Seal", "600"]], "from": 1, "quote": "every 500 hours"}, [PUMP], "", "")[0] is None
    assert ft.check(blank("date"), {"value": "30 December 2026", "from": 0}, [PUMP], "", "30 December 2026 (2026-12-30)")[0]
    assert ft.check(blank("date"), {"value": "29 December 2026", "from": 0}, [PUMP], "", "30 December 2026 (2026-12-30)")[0] is None
    typed = ft.check(blank(), {"value": "Acme Ltd", "from": 0, "quote": "Client = Acme Ltd"}, [PUMP], "Client = Acme Ltd", "")[0]
    assert typed.value == "Acme Ltd" and not typed.source


def test_a_number_may_be_written_out_in_the_document():
    kept = {**PUMP, "text": "Results are retained for three years."}
    assert ft.check(blank(), {"value": "3", "from": 1, "quote": "for three years"}, [kept], "", "")[0].value == "3"
    assert ft.check(blank(), {"value": "4", "from": 1, "quote": "for three years"}, [kept], "", "")[0] is None


def test_an_answer_does_not_repeat_what_the_template_says_beside_it():
    hours = blank(before="Cancel at least ", behind=" hours before your visit")
    assert addon.template.beside(hours, "24 hours") == "24"
    assert addon.template.beside(blank(before="Fee: $"), "$75") == "75"
    assert addon.template.beside(blank(before="Dear ", behind=","), "Ana Diaz") == "Ana Diaz"
    assert addon.template.beside(hours, "hours") == "hours"


def test_a_long_template_is_shown_around_its_blanks():
    text = "Title\n" + "\n".join(f"Line {n} {'word ' * 20}" for n in range(300)) + "\nPressure: [[7]]\n" + "\n".join(f"After {n}" for n in range(300))
    near = ft.around(text, [7])
    assert len(near) <= ft.AROUND + 600 and "[[7]]" in near and near.startswith("Title") and "After 0" in near and "…" in near


pages = pytest.mark.asyncio(loop_scope="session")


@pytest.fixture
async def filled(store, tenant, monkeypatch):
    """Runs the tool on a template made here, with a model that reads answers from a list."""
    from api.ingestion import base_processor
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    ws = await tenant.workspace("Templates")
    ctx = addon.Context(user_id=tenant.owner, language=None, device=addon.Device(kind="desktop"), store=store)

    async def embed(texts, batch_size=50):
        return [[0.01] * 1024 for _ in texts]
    monkeypatch.setattr(base_processor, "get_text_embeddings_in_batches", embed)

    async def search(ctx_, workspace_id, query, *, limit=8):
        return [PUMP, OTHER]
    monkeypatch.setattr(ft.addon.search, "search", search)

    async def run(document, says, refuses=(), **inputs):
        out = io.BytesIO()
        document.save(out)
        file_id = await addon.results.save_file(ctx, ws, filename=f"Report {len(asked)}.docx", data=out.getvalue())

        async def chat(prompt, max_tokens=800, reasoning_effort=None, model=None):
            asked.append(prompt)
            wanted = [int(n) for n in re.findall(r"\d+", re.findall(r"(?:blanks|BLANK) ([\d, ]+)", prompt)[-1])]
            if "You check a filled-in" in prompt:
                return json.dumps({"checks": [{"blank": n, "ok": n not in refuses, "why": "another product"} for n in wanted]})
            if "write the question" in prompt:
                return "I would rather not."
            return "Here you are: " + json.dumps({"answers": [{"blank": n, **says[n]} for n in wanted if n in says]})
        monkeypatch.setattr(llm_service, "gradient_chat", chat)
        job_id = await addon.tools.run(ctx, ws, "syntext", "fill_template", {"template": file_id, **inputs})
        await jobs.run_job(store, job_id)
        job = await jobs.get(ctx, job_id)
        return job, (await store.draft_repo.get(job["outputs"][0]["id"]) if job["outputs"] else None)
    asked = []
    run.asked, run.ws = asked, ws
    return run


def template():
    d = Document()
    d.add_heading("Service report", 0)
    d.add_paragraph("Customer: {{customer}}")
    d.add_paragraph("Rated pressure: ____ bar")
    d.add_paragraph("Service interval: {{interval}}")
    d.add_paragraph("Signature: ______")
    return d


@pages
async def test_the_draft_the_download_and_the_approved_document(filled, tenant, client, store):
    job, draft = await filled(template(), {
        1: {"value": "Pump Makers Inc", "from": 1, "quote": "The P-200"},                 # a name from nowhere
        2: {"value": "8 bar", "from": 1, "quote": "rated to 8 bar"},
        3: {"value": "every 500 hours", "from": 1, "quote": "replaced every 500 hours"}}, about="P-200 at Acme")
    assert job["status"] == "done", job
    text = draft["content"]
    assert "2 of 3 blanks" in text and "Left for a person to sign: Signature" in text
    assert text.index("## Fill these in") < text.index("**1. customer**") < text.index("## Filled in") < text.index("**2. Rated pressure**")
    assert "> pump.pdf, page 4: “rated to 8 bar”" in text and "Pump Makers" not in text
    assert [s["file_name"] for s in draft["sources"]] == ["pump.pdf"]

    http = client.as_(tenant.owner)
    assert (await http.get(f"/api/v1/drafts/{draft['id']}")).json()["template"] is True
    fixed = text.replace("**1. customer**\n\n____", "**1. customer**\n\nAcme Ltd")
    assert (await http.patch(f"/api/v1/drafts/{draft['id']}", json={"content": fixed})).status_code == 200
    word = await http.get(f"/api/v1/drafts/{draft['id']}/export?format=docx")
    lines = [p.text for p in Document(io.BytesIO(word.content)).paragraphs]
    assert lines == ["Service report", "Customer: Acme Ltd", "Rated pressure: 8 bar", "Service interval: every 500 hours", "Signature: ______"]
    assert (await http.get(f"/api/v1/drafts/{draft['id']}/export?format=pdf")).status_code == 400

    kept = await http.post(f"/api/v1/drafts/{draft['id']}/ingest")
    assert kept.status_code == 202, kept.text
    record = await store.file_repo.get_file_by_id(kept.json()["file_id"])
    assert record["file_name"].endswith(".docx")
    ctx = addon.Context(user_id=tenant.owner, language=None, device=addon.Device(kind="desktop"), store=store)
    assert "Acme Ltd" in Document(io.BytesIO(await addon.documents.original(ctx, record["id"]))).paragraphs[1].text


@pages
async def test_a_second_look_refuses_and_is_told_why(filled):
    job, draft = await filled(template(), {2: {"value": "12 bar", "from": 2, "quote": "The Q-9 is rated to 12 bar"}}, refuses={2}, about="P-200")
    assert "0 of 3 blanks" in draft["content"] and "12" not in draft["content"].split("## Fill these in")[1]
    assert any("Last time blank 2 was refused: another product." in p for p in filled.asked)


@pages
async def test_no_blanks_is_said_in_plain_words(filled):
    d = Document()
    d.add_paragraph("Just words.")
    job, draft = await filled(d, {})
    assert job["status"] == "failed" and draft is None and "Mark each blank" in job["error"]


@pages
async def test_every_language_a_draft_can_be_in():
    template_ = wt.Template([blank()], "", ["code", "pictures", "more"])
    for language, words in ft.WORDS.items():
        assert len(words) == len(ft.WORDS["English"]) and all(words)
        text = ft.draft(template_, {1: ft.Answer("8 bar", PUMP, "rated to 8 bar")}, "T", language)
        assert "{done}" not in text and "{what}" not in text and wt.values(text) == {1: "8 bar"}
