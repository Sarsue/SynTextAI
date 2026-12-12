"""Tidy a spreadsheet: Syntext's second built-in tool, open source, in the Tools menu.

Give it a spreadsheet and say what it is for, in any language. It keeps the
columns that matter for that purpose, drops the rest, and can sort each row
into groups you name. A new spreadsheet comes back; the original is never
changed. Built 2026-12-12 (step 5 part 2 of add-on contract v1), with the
add-on toolbox only, so it is also the example the developer guide points to.

Rules that hold whatever the model says:
- A column is dropped only when the model says drop, with a reason. No answer,
  or an answer that does not parse, keeps it: losing a column someone needed is
  the costly mistake, an extra column is a click to delete.
- "Always keep" beats everything; "always drop" beats the model.
- A column whose values look like card, bank or ID numbers is dropped unless
  someone said always keep, whatever the model thinks.
- A row whose group the model was unsure of, gave outside the named groups, or
  did not answer at all is marked Check, and Check rows come first.
"""
from __future__ import annotations

import json
import re
from typing import Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from fastapi import HTTPException, status

from api import addon

# Up to 5,000 rows to start (the plan Osas approved). Past it the job refuses
# rather than tidying the top of a file and handing back something that looks
# whole.
MAX_ROWS = 5000
# Rows per model call when sorting into groups. Small enough that a reply fits
# comfortably in the token budget with a reason per row.
BATCH = 40
SAMPLES = 5            # sample values per column shown when choosing columns
SAMPLE_CHARS = 60
CELL_CHARS = 120       # each cell's share of a row sent for grouping
EFFORT = "low"         # instructions to follow, not a problem to think through

FORM = {
    "type": "object",
    "properties": {
        "sheet": {"type": "integer", "format": "document", "title": "Spreadsheet",
                  "accept": [".xlsx", ".csv"]},
        "purpose": {"type": "string", "title": "What it is for", "minLength": 3, "maxLength": 500,
                    "description": "Expenses for my accountant. Patient visits for a billing review."},
        "groups": {"type": "string", "title": "Groups to sort rows into", "maxLength": 1000,
                   "description": "Optional. Separate them with commas: Travel, Software, Meals"},
        "keep": {"type": "string", "title": "Always keep these columns", "maxLength": 1000,
                 "description": "Optional. Column names, separated by commas."},
        "drop": {"type": "string", "title": "Always drop these columns", "maxLength": 1000,
                 "description": "Optional. Column names, separated by commas."},
    },
    "required": ["sheet", "purpose"],
}

TRANSLATIONS = {
    "fr": {"title": "Ranger un tableur",
           "description": "Garde les colonnes utiles à votre objectif et peut classer chaque ligne."},
    "es": {"title": "Ordenar una hoja de cálculo",
           "description": "Conserva las columnas útiles para su objetivo y puede clasificar cada fila."},
    "de": {"title": "Tabelle aufräumen",
           "description": "Behält die Spalten, die für Ihren Zweck zählen, und kann jede Zeile einordnen."},
    "nl": {"title": "Spreadsheet opschonen",
           "description": "Houdt de kolommen die voor uw doel tellen en kan elke rij indelen."},
}

NOTE = ("A first pass by SyntextAI, for: {purpose}. Check it before anyone relies on it. "
        "It is not tax, medical or legal advice.")


def names(text: Optional[str]) -> List[str]:
    """'Travel, Software,, Meals ' -> ['Travel', 'Software', 'Meals'], first spelling kept."""
    out: List[str] = []
    for part in (text or "").replace("\n", ",").replace(";", ",").split(","):
        part = part.strip()
        if part and part.lower() not in (o.lower() for o in out):
            out.append(part)
    return out


_DIGITS = re.compile(r"[\s\-./]")


def looks_like_numbers_to_protect(values: Sequence[str]) -> bool:
    """Card, bank account (IBAN) or ID numbers: most non-empty values are 9 or
    more digits once spaces and dashes are gone, or an IBAN.

    Amounts, dates and phone-length codes are below that or have a decimal
    point; a 9-digit run in most rows is a number that identifies someone.
    """
    filled = [v.strip() for v in values if v and v.strip()]
    if not filled:
        return False

    def protected(v: str) -> bool:
        compact = _DIGITS.sub("", v)
        if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", compact.upper()):
            return True  # IBAN
        if "." in v and re.fullmatch(r"-?\d[\d,]*\.\d{1,2}", v.replace(" ", "")):
            return False  # an amount
        return compact.isdigit() and len(compact) >= 9

    return sum(protected(v) for v in filled) * 2 > len(filled)


def column_samples(headers: List[str], rows: List[List[str]]) -> List[Tuple[str, List[str]]]:
    out = []
    for i, header in enumerate(headers):
        seen: List[str] = []
        for row in rows:
            value = row[i].strip() if i < len(row) else ""
            if value and value not in seen:
                seen.append(value[:SAMPLE_CHARS])
            if len(seen) >= SAMPLES:
                break
        out.append((header, seen))
    return out


# "The same language as the words under PURPOSE" alone gave Spanish reasons
# for "Expenses for my accountant" on gpt-oss-20b (a 2025 card statement, 2 of
# 2 runs, 2026-12-12), the same quirk Write had; naming English fixed it there.
def columns_prompt(purpose: str, samples: List[Tuple[str, List[str]]], language: Optional[str]) -> str:
    listing = "\n".join(
        f"{n}. {h!r}: " + (", ".join(repr(v) for v in vals) if vals else "(empty)")
        for n, (h, vals) in enumerate(samples, start=1))
    say = f"Write each reason in {language}." if language else \
        "Write each reason in the same language as the words under PURPOSE. If those words are English, write in English."
    return (
        "A person wants a copy of a spreadsheet with only the columns that matter for a purpose.\n\n"
        f"PURPOSE:\n{purpose}\n\n"
        f"COLUMNS (number, name, a few values):\n{listing}\n\n"
        "For every column, decide keep or drop for that purpose. Keep a column when someone "
        "doing this job could need it, including what identifies a row (a date, a reference, "
        "a name of a payee or customer) when the purpose needs rows told apart. Drop a column "
        "only when it clearly does not matter for the purpose, or holds personal details the "
        "purpose does not need. When unsure, keep it.\n"
        f"{say} One short sentence each.\n\n"
        "Answer with JSON only, no other text:\n"
        '{"columns": [{"n": 1, "keep": true, "why": "..."}, ...]}'
    )


def groups_prompt(purpose: str, groups: List[str], headers: List[str],
                  batch: List[Tuple[int, List[str]]], language: Optional[str]) -> str:
    lines = []
    for number, cells in batch:
        pairs = "; ".join(f"{h}: {c[:CELL_CHARS]}" for h, c in zip(headers, cells) if c.strip())
        lines.append(f"Row {number}: {pairs}")
    say = f"Write each reason in {language}." if language else \
        "Write each reason in the same language as the words under PURPOSE. If those words are English, write in English."
    return (
        "Sort each row of a spreadsheet into one of the groups a person named.\n\n"
        f"PURPOSE:\n{purpose}\n\n"
        "GROUPS (use these exact words, nothing else):\n" + "\n".join(f"- {g}" for g in groups) + "\n\n"
        "ROWS:\n" + "\n".join(lines) + "\n\n"
        "For every row give the group, a reason of a few words, and whether you are sure. "
        "Say sure only when the row plainly belongs there; if it could be two groups, or none "
        "fits, pick the closest and say not sure.\n"
        f"{say}\n\n"
        "Answer with JSON only, no other text:\n"
        '{"rows": [{"row": 2, "group": "...", "why": "...", "sure": true}, ...]}'
    )


def parse_json(reply: str) -> Optional[dict]:
    """The JSON object in a model reply, or None. Models wrap it in ```json
    fences or a sentence often enough that a plain json.loads fails."""
    if not reply:
        return None
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        found = json.loads(reply[start:end + 1])
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def choose_columns(headers: List[str], rows: List[List[str]], answer: Optional[dict],
                   keep: List[str], drop: List[str]) -> List[Dict]:
    """[{"name", "keep", "why"}] for every column, with the rules in the module
    docstring applied over the model's answer."""
    said: Dict[int, dict] = {}
    for item in (answer or {}).get("columns") or []:
        if isinstance(item, dict) and isinstance(item.get("n"), int):
            said[item["n"]] = item
    keep_l, drop_l = {k.lower() for k in keep}, {d.lower() for d in drop}
    out = []
    for i, header in enumerate(headers):
        name = header.strip().lower()
        column = [r[i] if i < len(r) else "" for r in rows]
        if name in keep_l:
            decision = (True, "You said always keep.")
        elif name in drop_l:
            decision = (False, "You said always drop.")
        elif looks_like_numbers_to_protect(column):
            decision = (False, "Looks like card, bank or ID numbers. Add it to Always keep if you need it.")
        else:
            item = said.get(i + 1)
            why = str((item or {}).get("why") or "").strip()[:300]
            if item is not None and item.get("keep") is False and why:
                decision = (False, why)
            elif item is not None and item.get("keep") is True:
                decision = (True, why or "Needed for this purpose.")
            else:
                decision = (True, "Kept: no clear reason to drop it.")
        out.append({"name": header, "keep": decision[0], "why": decision[1]})
    return out


def read_groups(answer: Optional[dict], groups: List[str], numbers: List[int]) -> Dict[int, Tuple[str, str, bool]]:
    """{row number: (group, why, check)} for every row asked about."""
    by_lower = {g.lower(): g for g in groups}
    got: Dict[int, Tuple[str, str, bool]] = {}
    for item in (answer or {}).get("rows") or []:
        if not isinstance(item, dict) or not isinstance(item.get("row"), int):
            continue
        group = by_lower.get(str(item.get("group") or "").strip().lower())
        why = str(item.get("why") or "").strip()[:200]
        if group is None:
            got[item["row"]] = ("", why or "No group fitted.", True)
        else:
            got[item["row"]] = (group, why, item.get("sure") is not True)
    return {n: got.get(n, ("", "Not sorted. Check this row.", True)) for n in numbers}


async def tidy_table(ask: Callable[[str, int], Awaitable[str]], progress: Callable[..., Awaitable[None]],
                     headers: List[str], rows: List[List[str]], purpose: str, groups: List[str],
                     keep: List[str], drop: List[str], language: Optional[str]):
    """The whole tidy of one table: (columns, out_headers, out_rows).

    Separate from the job so it can be measured as it runs, with the real
    model, outside a workspace. ask(prompt, max_tokens) -> reply text.
    """
    batches = [list(enumerate(rows, start=2))[i:i + BATCH] for i in range(0, len(rows), BATCH)] if groups else []
    total = 2 + len(batches)
    await progress(1, total, "Choosing columns")
    answer = parse_json(await ask(columns_prompt(purpose, column_samples(headers, rows), language), 2500))
    if answer is None and not keep and not drop:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The AI model did not answer. Try again.")
    columns = choose_columns(headers, rows, answer, keep, drop)
    kept = [i for i, c in enumerate(columns) if c["keep"]]
    if not kept:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Nothing in this spreadsheet matters for that purpose. Try saying it another way.")
    kept_headers = [headers[i] for i in kept]

    # Row numbers are the spreadsheet's own (the header is row 1) so a person
    # can find the original line. Approximate when the file has blank rows.
    sorted_rows: Dict[int, Tuple[str, str, bool]] = {}
    for n, batch in enumerate(batches, start=1):
        await progress(1 + n, total, f"Sorting rows {batch[0][0] - 1:,} to {batch[-1][0] - 1:,} of {len(rows):,}")
        trimmed = [(number, [cells[i] for i in kept]) for number, cells in batch]
        reply = await ask(groups_prompt(purpose, groups, kept_headers, trimmed, language), 3000)
        sorted_rows.update(read_groups(parse_json(reply), groups, [number for number, _ in batch]))

    await progress(total, total, "Saving")
    out_rows = []
    for number, cells in enumerate(rows, start=2):
        row = [cells[i] for i in kept]
        if groups:
            group, why, check = sorted_rows[number]
            row = ["Check" if check else "", group, why] + row
        out_rows.append([number] + row)
    if groups:
        out_rows.sort(key=lambda r: r[1] != "Check")  # stable: Check first, then file order
    out_headers = ["Row"] + (["Check", "Group", "Why"] if groups else []) + kept_headers
    return columns, out_headers, out_rows


@addon.tool("syntext", "tidy", title="Tidy a spreadsheet",
            description="Keeps the columns that matter for what you need and can sort each row into groups.",
            form=FORM, needs=addon.UPLOAD, produces="file", devices=("desktop", "tablet"),
            time_limit=1800, translations=TRANSLATIONS)
async def tidy(job: addon.Job, inputs: Dict) -> None:
    purpose = inputs["purpose"].strip()
    groups = names(inputs.get("groups"))
    keep, drop = names(inputs.get("keep")), names(inputs.get("drop"))

    await job.progress(0, None, "Reading the spreadsheet")
    document = await addon.documents.get(job, inputs["sheet"])
    sheets = [s for s in await addon.documents.table(job, inputs["sheet"]) if s["rows"]]
    if not sheets:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"{document['name']} has no rows to tidy.")
    sheet = sheets[0]
    headers, rows = sheet["headers"], sheet["rows"]
    if len(rows) > MAX_ROWS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"{document['name']} has {len(rows):,} rows. Tidy takes up to {MAX_ROWS:,} for now.")

    columns, out_headers, out_rows = await tidy_table(
        lambda prompt, max_tokens: addon.models.ask(job, prompt, max_tokens=max_tokens, effort=EFFORT),
        job.progress, headers, rows, purpose, groups, keep, drop, job.language)
    notes = [NOTE.format(purpose=purpose)]
    if len(sheets) > 1:
        notes.append(f"Tidied the sheet {sheet['name']!r}. The other sheets were left out.")
    if sheet.get("skipped"):
        # A card statement's title, account holder and totals sit above the
        # table. They are left out of the copy, which also keeps the account
        # number out of it; say so, so nobody wonders where the totals went.
        notes.append(f"The {sheet['skipped']} rows above the column names were left out.")

    stem = document["name"].rsplit(".", 1)[0]
    await addon.results.save_table(job, job.workspace_id, filename=f"{stem} tidied", sheets=[
        {"name": "Tidied", "headers": out_headers, "rows": out_rows, "note_lines": notes},
        {"name": "Columns", "headers": ["Column", "Kept", "Why"],
         "rows": [[c["name"], "Yes" if c["keep"] else "No", c["why"]] for c in columns]},
    ])
