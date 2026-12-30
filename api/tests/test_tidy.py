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
    got = tidy.read_decisions(answer, "rows", "row", [2, 3, 4, 5], ["Travel", "Software"], "", False)
    assert got[2] == ("Travel", "Airline", False, False)
    assert got[3] == ("Software", "Design tool", True, False)
    assert got[4][0] == "" and got[4][2] is True
    assert got[5][2] is True


def test_nothing_is_removed_on_a_guess_and_unknown_businesses_are_checked():
    answer = {"businesses": [
        {"n": 1, "known": True, "remove": True, "why": "A card payment", "sure": True},
        {"n": 2, "known": True, "remove": True, "why": "Maybe personal", "sure": False},
        {"n": 3, "known": False, "group": "Meals", "remove": False, "why": "Sounds like a diner", "sure": True},
    ]}
    got = tidy.read_decisions(answer, "businesses", "n", [1, 2, 3], ["Meals"], "payments", True)
    assert got[1][3] is True and got[1][2] is False
    assert got[2][3] is False and got[2][2] is True and got[2][1].startswith("Might be a row to remove")
    assert got[3][2] is True and "recognises" in got[3][1]
    # The setting off: an unknown business is taken at its word.
    assert tidy.read_decisions(answer, "businesses", "n", [3], ["Meals"], "", False)[3][2] is False


def test_business_names_lose_their_store_numbers_and_codes():
    for raw, name in [("MCDONALD'S #40391", "MCDONALD'S"), ("AMAZON.CA*N421X9JM1", "AMAZON.CA"),
                      ("WAL-MART 3065 3065", "WAL-MART"), ("VIA RAIL/E8W3HW         MONT", "VIA RAIL"),
                      ("PETRO-CANADA 33646", "PETRO-CANADA"), ("ESSO CIRCLE K 0330", "ESSO CIRCLE K"),
                      ("TURO* NIKHIL MAR22", "TURO"), ("Paid to Flexible Payment Opt", "PAID TO FLEXIBLE PAYMENT OPT"),
                      ("BURGER KING #12978      CUMB", "BURGER KING")]:
        assert tidy.business_key(raw) == name, raw


def test_exact_rules_are_read_and_refused_plainly():
    headers = ["Date", "Description", "Amount"]
    assert tidy.parse_rule("Amount below 0 means remove", headers, []) == (2, "<", "0", "remove")
    assert tidy.parse_rule("description contains PRIME means software", headers, ["Software"]) == \
        (1, "contains", "PRIME", "Software")
    assert tidy.parse_rule("Amount > 1,000 means keep", headers, []) == (2, ">", "1,000", "keep")
    for bad, problem in [("Amount below 0", "write it as"), ("Price below 0 means remove", "no column"),
                         ("Amount below ten means remove", "not a number"),
                         ("Amount below 0 means Gifts", "not one of your groups"),
                         ("Amount around 0 means remove", "use below")]:
        with pytest.raises(ValueError, match=problem):
            tidy.parse_rule(bad, headers, ["Software"])
    assert tidy.rule_matches("<", "0", "-$62.65") and tidy.rule_matches("<", "0", "(62.65)")
    assert not tidy.rule_matches("<", "0", "$16.37") and not tidy.rule_matches("<", "0", "n/a")
    assert tidy.rule_matches("starts", "paid", "Paid to Flexible Payment")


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


async def test_a_recipe_removes_rows_sorts_by_business_and_applies_rules(store, tenant, monkeypatch):
    ws = await tenant.workspace("Tidy recipe")
    ctx = _ctx(store, tenant.owner)
    statement = (
        "Date,Description,Amount\n"
        "2025-01-03,MCDONALD'S #40391,12.50\n"
        "2025-01-04,MCDONALD'S #40596,9.10\n"
        "2025-01-05,MARY J'S - ORLEANS,40.00\n"
        "2025-01-06,Paid to Flexible Payment,-62.65\n"
        "2025-01-07,AMAZON PRIME*2N1455Y,11.29\n"
        "2025-01-08,ROGERS,80.00\n"
    ).encode()
    source = await addon.results.save_file(ctx, ws, filename="card.csv", data=statement)
    asked = []

    async def fake_chat(prompt, max_tokens=800, reasoning_effort=None, model=None):
        asked.append(prompt)
        if "COLUMNS (number, name" in prompt:
            return json.dumps({"columns": [{"n": 1, "keep": True, "why": "When."}, {"n": 2, "keep": True, "why": "Who."},
                                           {"n": 3, "keep": True, "why": "How much."}], "business": 2})
        names = [line.split(". ", 1)[1].split(" (")[0] for line in prompt.split("BUSINESSES:\n")[1].split("\n\n")[0].splitlines()]
        reply = []
        for n, name in enumerate(names, start=1):
            if name == "MCDONALD'S":
                reply.append({"n": n, "known": True, "group": "Meals", "remove": False, "why": "Fast food", "sure": True})
            elif name.startswith("MARY J"):
                reply.append({"n": n, "known": False, "group": "Meals", "remove": False, "why": "Sounds like a diner", "sure": True})
            elif name == "ROGERS":
                reply.append({"n": n, "known": True, "group": "Phone", "remove": True, "why": "Personal phone bill", "sure": True})
        return json.dumps({"businesses": reply})

    monkeypatch.setattr(llm_service, "gradient_chat", fake_chat)
    # The AI steps are off in the form until they meet their bar (tidy.AI_SORTING),
    # so this starts the job directly, as TIDY_AI_SORTING=1 would allow.
    job_id = await jobs.start(ctx, "syntext", "tidy", ws, {
        "sheet": source, "purpose": "Expenses for my accountant", "groups": "Meals, Software, Phone",
        "remove": "Personal bills", "rules": ["Amount below 0 means remove", "Description contains PRIME means Software"]},
        settings={"unknown_is_check": True})
    assert await jobs.run_job(store, job_id) == "succeeded"
    job = await jobs.get(ctx, job_id)

    business_prompts = [p for p in asked if "BUSINESSES:" in p]
    assert len(business_prompts) == 1
    listed = business_prompts[0]
    # Each business once; rows a rule decided are never sent.
    assert listed.count("MCDONALD'S") == 3 and "Paid to Flexible" not in listed and "PRIME" not in listed.split("BUSINESSES:")[1]
    book = _book(await addon.documents.original(ctx, job["outputs"][0]["id"]))
    tidied = {r[0]: r for r in book["Tidied"][2:]}
    assert book["Tidied"][1] == ("Row", "Check", "Group", "Why", "Date", "Description", "Amount")
    assert book["Tidied"][2][0] == 4 and tidied[4][1] == "Check"                 # Mary J's: unknown, first
    assert tidied[2][1:3] == (None, "Meals") and tidied[3][1:3] == (None, "Meals")  # both McDonald's rows
    assert tidied[6][2] == "Software" and "Your rule" in tidied[6][3]
    removed = {r[0]: r for r in book["Removed"][1:]}
    assert set(removed) == {5, 7}
    assert "Your rule" in removed[5][1] and removed[7][1] == "Personal phone bill"


async def test_with_ai_sorting_off_rules_still_group_and_remove(store, tenant, monkeypatch):
    assert tidy.AI_SORTING is False
    assert "groups" not in tidy.FORM["properties"] and "remove" not in tidy.FORM["properties"]
    ws = await tenant.workspace("Tidy rules only")
    ctx = _ctx(store, tenant.owner)
    source = await addon.results.save_file(ctx, ws, filename="rules-only.csv", data=(
        "Date,Description,Amount\n2025-01-03,MARY J'S - ORLEANS,40.00\n"
        "2025-01-06,Paid to Flexible Payment,-62.65\n2025-01-07,TIM HORTONS #12,3.10\n").encode())
    asked = []

    async def fake_chat(prompt, max_tokens=800, reasoning_effort=None, model=None):
        asked.append(prompt)
        return json.dumps({"columns": [{"n": 1, "keep": True, "why": "."}, {"n": 2, "keep": True, "why": "."},
                                       {"n": 3, "keep": True, "why": "."}], "business": 2})

    monkeypatch.setattr(llm_service, "gradient_chat", fake_chat)
    with pytest.raises(HTTPException):
        await addon.tools.run(ctx, ws, "syntext", "tidy", {"sheet": source, "purpose": "x", "groups": "Meals"})
    job_id = await addon.tools.run(ctx, ws, "syntext", "tidy", {
        "sheet": source, "purpose": "Expenses for my accountant",
        "rules": ["Amount below 0 means remove", "Description contains MARY J means Shopping"]})
    assert await jobs.run_job(store, job_id) == "succeeded"
    assert len(asked) == 1  # columns only: no AI sorting
    book = _book(await addon.documents.original(ctx, (await jobs.get(ctx, job_id))["outputs"][0]["id"]))
    assert book["Tidied"][1] == ("Row", "Group", "Why", "Date", "Description", "Amount")
    assert book["Tidied"][2][:2] == (2, "Shopping") and book["Tidied"][3][:2] == (4, None)
    assert [r[0] for r in book["Removed"][1:]] == [3]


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

    bad_rule = await addon.results.save_file(ctx, ws, filename="rules.csv", data=EXPENSES)
    state, job = await _run(store, ctx, ws, {"sheet": bad_rule, "purpose": "Expenses",
                                             "rules": ["Price below 0 means remove"]})
    assert state == "failed" and "no column" in job["error"]

    text_file = await addon.results.save_file(ctx, ws, filename="notes.txt", data=b"hello there")
    with pytest.raises(HTTPException) as wrong_type:
        # Through the Tools menu's own path, which checks the form.
        await addon.tools.run(ctx, ws, "syntext", "tidy", {"sheet": text_file, "purpose": "Expenses"})
    assert wrong_type.value.status_code in (400, 422)


async def test_tidy_is_in_the_tools_menu_on_desktop_but_not_on_phones(store, tenant):
    ws = await tenant.workspace("Tidy menu")
    listed = [t for t in await addon.tools.available(_ctx(store, tenant.owner), ws) if t["addon"] == "syntext"]
    desktop = [t["name"] for t in listed]
    # Each starts from one file, but a filled-in template is something new. The two Translates
    # share a name, so no file type may show both.
    assert {t["name"] for t in listed if t["group"] != "change"} == {"fill_template"}
    first, second = (set(t["form"]["properties"]["document"]["accept"]) for t in listed if t["title"] == "Translate")
    assert not first & second
    phone_ctx = addon.Context(user_id=tenant.owner, language=None, device=addon.Device(kind="phone"), store=store)
    phone = [t["name"] for t in await addon.tools.available(phone_ctx, ws) if t["addon"] == "syntext"]
    assert desktop == ["fill_template", "summarize", "tidy", "translate", "translate_video"] and phone == ["fill_template", "summarize", "translate", "translate_video"]
