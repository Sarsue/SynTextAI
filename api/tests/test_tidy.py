"""Tidy a spreadsheet, the second built-in tool.

The model decides; these tests hold the rules that apply whatever it says:
nothing dropped without a reason, always keep and always drop win, card and
ID numbers go, unsure rows are marked Check and come first.
"""
import io
import json

import openpyxl
import pytest
from fastapi import HTTPException

import api.builtin  # noqa: F401  declares the built-in tools, as the app and the worker do
from api import addon
from api.addon import jobs
from api.builtin import tidy
from api.services import llm_service

pytestmark = pytest.mark.asyncio(loop_scope="session")

EXPENSES = (
    "Date,Payee,Amount,Card number,Internal note,Cardholder phone\n"
    "2026-01-03,Delta Air Lines,412.50,4111 1111 1111 1111,ok,555 0100\n"
    "2026-01-09,Figma,15.00,4111 1111 1111 1111,,555 0100\n"
    "2026-01-12,Joe's Diner,38.20,4111 1111 1111 1111,client lunch,555 0100\n"
    "2026-01-20,Mystery Co,99.99,4111 1111 1111 1111,?,555 0100\n"
).encode()


def test_names_are_split_on_commas_and_deduplicated():
    assert tidy.names(" Travel, software,,Software ; Meals\n") == ["Travel", "software", "Meals"]
    assert tidy.names(None) == []


def test_card_bank_and_id_numbers_are_recognised_but_amounts_and_dates_are_not():
    assert tidy.looks_like_numbers_to_protect(["4111 1111 1111 1111", "5500-0000-0000-0004", ""])
    assert tidy.looks_like_numbers_to_protect(["GB82 WEST 1234 5698 7654 32"])
    assert tidy.looks_like_numbers_to_protect(["123-45-6789", "987-65-4321"])
    for values in (["412.50", "1,250.00"], ["2026-01-03"], ["555 0100"], ["Figma"], [""]):
        assert not tidy.looks_like_numbers_to_protect(values), values


def test_a_column_is_dropped_only_with_a_reason_and_people_overrule_the_model():
    headers = ["Date", "Payee", "Amount", "Card", "Note", "Ref"]
    rows = [["2026-01-03", "Delta", "412.50", "4111111111111111", "x", "A1"]]
    answer = {"columns": [
        {"n": 1, "keep": False, "why": "Not needed."},     # overruled by Always keep
        {"n": 2, "keep": True, "why": "Who was paid."},
        {"n": 3, "keep": False},                            # no reason: kept
        {"n": 4, "keep": True, "why": "Useful."},           # card number: dropped anyway
        {"n": 5, "keep": False, "why": "Internal remark."},
        # 6 not answered: kept
    ]}
    got = {c["name"]: c for c in tidy.choose_columns(headers, rows, answer, keep=["date"], drop=["payee"])}
    assert got["Date"]["keep"] and got["Date"]["why"] == "You said always keep."
    assert not got["Payee"]["keep"] and got["Payee"]["why"] == "You said always drop."
    assert got["Amount"]["keep"]
    assert not got["Card"]["keep"] and "card" in got["Card"]["why"]
    assert not got["Note"]["keep"] and got["Note"]["why"] == "Internal remark."
    assert got["Ref"]["keep"]
    # With no answer at all, everything not protected is kept.
    assert [c["keep"] for c in tidy.choose_columns(headers, rows, None, [], [])] == [True, True, True, False, True, True]
    # Always keep beats the card rule.
    assert tidy.choose_columns(headers, rows, None, ["card"], [])[3]["keep"]


def test_unsure_unknown_and_missing_rows_are_marked_check():
    answer = {"rows": [
        {"row": 2, "group": "travel", "why": "Airline", "sure": True},
        {"row": 3, "group": "Software", "why": "Design tool", "sure": False},
        {"row": 4, "group": "Gifts", "why": "Shop", "sure": True},
    ]}
    got = tidy.read_groups(answer, ["Travel", "Software"], [2, 3, 4, 5])
    assert got[2] == ("Travel", "Airline", False)
    assert got[3] == ("Software", "Design tool", True)
    assert got[4][0] == "" and got[4][2] is True
    assert got[5][2] is True


def test_column_names_are_found_below_a_statements_title_and_totals():
    """A 2025 card statement: title, holder, account number and a totals block,
    then the column names on row 12. Read for Tidy, the table starts there."""
    from api.ingestion.spreadsheet import read_tables
    statement = (
        ",Transaction Details:,Platinum Card\n,A Person,01 Jan. 2025 - 31 Dec. 2025\n"
        ",Account Number: XXX-12345\n\n\nSummary,,,Total\nCharges,,,\"$12,088.24\"\n"
        "Payments,,,\"$11,824.80\"\n\n"
        "Date,Date Processed,Description,Amount,Merchant\n"
        "31 Dec. 2025,31 Dec. 2025,BURGER KING,$16.37,\n"
        "13 Jan. 2025,13 Jan. 2025,Payment received,-$62.65,\n"
    ).encode()
    sheet = read_tables(statement, "statement.csv")[0]
    assert sheet["headers"] == ["Date", "Date Processed", "Description", "Amount", "Merchant"]
    assert [r[2] for r in sheet["rows"]] == ["BURGER KING", "Payment received"]
    assert sheet["skipped"] == 6
    # The usual sheet, column names on the first row, is unchanged.
    plain = read_tables(b"Date,Amount\n2026-01-01,5\n2026-01-02,6\n", "plain.csv")[0]
    assert plain["headers"] == ["Date", "Amount"] and plain["skipped"] == 0 and len(plain["rows"]) == 2


def test_amounts_are_saved_as_numbers_but_codes_and_card_numbers_are_not():
    from api.addon.results import _cell
    assert _cell("$16.37") == (16.37, "#,##0.00")
    assert _cell("-$62.65") == (-62.65, "#,##0.00")
    assert _cell("$-62.65") == (-62.65, "#,##0.00")
    assert _cell("$12,088.24") == (12088.24, "#,##0.00")
    assert _cell("412.50") == (412.5, "#,##0.00")
    assert _cell("7") == (7, None)
    for text in ("00123", "4111111111111111", "1.234,56", "31 Dec. 2025", "TX100001", ""):
        assert _cell(text) == (text, None), text


def test_json_is_found_inside_fences_and_sentences():
    assert tidy.parse_json('Sure:\n```json\n{"columns": []}\n```') == {"columns": []}
    assert tidy.parse_json("no json here") is None
    assert tidy.parse_json("") is None


def _ctx(store, user_id, language=None):
    return addon.Context(user_id=user_id, language=language, device=addon.Device(kind="desktop"), store=store)


async def _run(store, ctx, ws, inputs):
    job_id = await jobs.start(ctx, "syntext", "tidy", ws, inputs)
    state = await jobs.run_job(store, job_id)
    return state, await jobs.get(ctx, job_id)


def _book(data):
    book = openpyxl.load_workbook(io.BytesIO(data))
    return {ws.title: [tuple(row) for row in ws.iter_rows(values_only=True)] for ws in book.worksheets}


async def test_a_whole_tidy_keeps_what_matters_sorts_rows_and_never_touches_the_original(store, tenant, monkeypatch):
    ws = await tenant.workspace("Tidy")
    ctx = _ctx(store, tenant.owner)
    source = await addon.results.save_file(ctx, ws, filename="expenses.csv", data=EXPENSES)
    prompts = []

    async def fake_chat(prompt, max_tokens=800, reasoning_effort=None, model=None):
        prompts.append(prompt)
        if "COLUMNS (number, name" in prompt:
            return "```json\n" + json.dumps({"columns": [
                {"n": 1, "keep": True, "why": "When it was spent."},
                {"n": 2, "keep": True, "why": "Who was paid."},
                {"n": 3, "keep": True, "why": "How much."},
                {"n": 4, "keep": True, "why": "Might help."},
                {"n": 5, "keep": False, "why": "Internal remarks."},
                {"n": 6, "keep": False, "why": "Personal detail not needed."},
            ]}) + "\n```"
        return json.dumps({"rows": [
            {"row": 2, "group": "Travel", "why": "Airline", "sure": True},
            {"row": 3, "group": "Software", "why": "Design tool", "sure": True},
            {"row": 4, "group": "Meals", "why": "Diner", "sure": True},
            {"row": 5, "group": "Travel", "why": "Unclear payee", "sure": False},
        ]})

    monkeypatch.setattr(llm_service, "gradient_chat", fake_chat)
    state, job = await _run(store, ctx, ws, {
        "sheet": source, "purpose": "Expenses for my accountant", "groups": "Travel, Software, Meals"})
    assert state == "succeeded", job

    # The card number column never reaches the grouping prompts.
    assert not any("4111" in p for p in prompts if "GROUPS" in p)
    out_id = job["outputs"][0]["id"]
    out = await store.file_repo.get_file_by_id(out_id)
    assert out["file_name"] == "expenses tidied.xlsx"
    book = _book(await addon.documents.original(ctx, out_id))
    tidied = book["Tidied"]
    assert "first pass" in tidied[0][0].lower()
    assert tidied[1] == ("Row", "Check", "Group", "Why", "Date", "Payee", "Amount")
    assert tidied[2][:3] == (5, "Check", "Travel")        # the unsure row comes first
    assert tidied[3][:3] == (2, None, "Travel") and tidied[3][6] == 412.5   # amounts stay numbers
    assert [r[0] for r in tidied[3:]] == [2, 3, 4]
    columns = {r[0]: r for r in book["Columns"][1:]}
    assert columns["Card number"][1] == "No" and "card" in columns["Card number"][2]
    assert columns["Internal note"][1:] == ("No", "Internal remarks.")
    assert await addon.documents.original(ctx, source) == EXPENSES

    # A second run saves alongside, never over, the first.
    state, again = await _run(store, ctx, ws, {"sheet": source, "purpose": "Expenses for my accountant"})
    assert state == "succeeded"
    second = await store.file_repo.get_file_by_id(again["outputs"][0]["id"])
    assert second["file_name"] == "expenses tidied (2).xlsx"
    assert _book(await addon.documents.original(ctx, second["id"]))["Tidied"][1] == ("Row", "Date", "Payee", "Amount")


async def test_tidy_refuses_what_it_cannot_do_well(store, tenant, monkeypatch):
    ws = await tenant.workspace("Tidy refusals")
    ctx = _ctx(store, tenant.owner)

    async def silent(prompt, max_tokens=800, reasoning_effort=None, model=None):
        return ""

    monkeypatch.setattr(llm_service, "gradient_chat", silent)
    small = await addon.results.save_file(ctx, ws, filename="small.csv", data=EXPENSES)
    # A silent model is a passing problem: the job is queued for one more try,
    # and nothing is saved.
    job_id = await jobs.start(ctx, "syntext", "tidy", ws, {"sheet": small, "purpose": "Expenses for my accountant"})
    assert await jobs.run_job(store, job_id) == "queued"
    assert await jobs.run_job(store, job_id) == "failed"
    job = await jobs.get(ctx, job_id)
    assert "did not answer" in job["error"] and not job["outputs"]

    big = b"Date,Amount\n" + b"".join(b"2026-01-01,%d\n" % i for i in range(tidy.MAX_ROWS + 1))
    large = await addon.results.save_file(ctx, ws, filename="large.csv", data=big)
    state, job = await _run(store, ctx, ws, {"sheet": large, "purpose": "Expenses"})
    assert state == "failed" and "5,000" in job["error"]

    text_file = await addon.results.save_file(ctx, ws, filename="notes.txt", data=b"hello there")
    with pytest.raises(HTTPException) as wrong_type:
        # Through the Tools menu's own path, which checks the form.
        await addon.tools.run(ctx, ws, "syntext", "tidy", {"sheet": text_file, "purpose": "Expenses"})
    assert wrong_type.value.status_code in (400, 422)


async def test_tidy_is_in_the_tools_menu_on_desktop_but_not_on_phones(store, tenant):
    ws = await tenant.workspace("Tidy menu")
    desktop = [t["name"] for t in await addon.tools.available(_ctx(store, tenant.owner), ws) if t["addon"] == "syntext"]
    phone_ctx = addon.Context(user_id=tenant.owner, language=None, device=addon.Device(kind="phone"), store=store)
    phone = [t["name"] for t in await addon.tools.available(phone_ctx, ws) if t["addon"] == "syntext"]
    assert desktop == ["tidy"] and phone == []
