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

A recipe of steps (step 6 part 3, 2026-12-12). Osas: "a tool that cleans a csv
of transactions not business or not bills etc, there must be a generalized
way". Every step is something a person says, saved as a recipe and run again:
- Columns: what it is for, plus always keep and always drop.
- Rows to remove, in plain words ("payments, and anything that is not a
  business expense"). Removed rows go to a Removed sheet with the reason;
  nothing is silently deleted.
- Groups, sorted by BUSINESS, not by row, when a column names one: about 70
  businesses instead of 164 rows on a card statement, one decision each, the
  same for all its rows. A business the model does not recognise is marked
  Check (a workspace setting): on Osas's statement the model filed a local
  shop's 16 rows under Meals, sure every time, because it guessed from the name.
- Exact rules where words are not enough, run as code with no AI:
  "Amount below 0 means remove", "Description contains PRIME means Software".
"""
from __future__ import annotations

import json
import os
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
        "remove": {"type": "string", "title": "Rows to remove", "maxLength": 1000,
                   "description": "Optional. In your words: payments, and anything that is not a business expense."},
        "rules": {"type": "array", "title": "Exact rules", "items": {"type": "string", "maxLength": 200},
                  "maxItems": 20,
                  "description": "Optional, one per line. Amount below 0 means remove. "
                                 "Description contains PRIME means Software."},
    },
    "required": ["sheet", "purpose"],
}

# AI sorting and AI row removal are off until they meet their bar: at least 9
# in 10 of the rows not marked Check in the right place. Measured 2026-12-12 on
# Osas's 2025 card statement (164 rows, 7 groups, by business, labels fixed
# before the runs): 83% and 79%. One local shop, 17 rows, went to Meals, sure,
# every run; without it 94% and 90%. The model does not know local businesses
# and says it does. Exact rules are code and do what they say, so they stay,
# and may name any group. TIDY_AI_SORTING=1 turns the AI steps on to measure.
AI_SORTING = os.getenv("TIDY_AI_SORTING", "").strip() == "1"
if not AI_SORTING:
    for _field in ("groups", "remove"):
        FORM["properties"].pop(_field)
    FORM["properties"]["rules"]["description"] = (
        "Optional, one per line. Amount below 0 means remove. "
        "Description contains PRIME means Software. A group in a rule becomes a Group column.")

SETTINGS = {
    "type": "object",
    "properties": {
        **({"unknown_is_check": {"type": "boolean", "title": "Mark businesses the AI does not recognise as Check",
                                 "default": True}} if AI_SORTING else {}),
        "always_drop": {"type": "array", "title": "Columns to drop in every tidy here",
                        "items": {"type": "string", "maxLength": 100}, "maxItems": 50, "default": []},
    },
}

TRANSLATIONS = {
    "fr": {"title": "Ranger un tableur",
           "description": "Garde les colonnes utiles à votre objectif et applique vos règles aux lignes."},
    "es": {"title": "Ordenar una hoja de cálculo",
           "description": "Conserva las columnas útiles para su objetivo y aplica sus reglas a las filas."},
    "de": {"title": "Tabelle aufräumen",
           "description": "Behält die Spalten, die für Ihren Zweck zählen, und wendet Ihre Regeln auf die Zeilen an."},
    "nl": {"title": "Spreadsheet opschonen",
           "description": "Houdt de kolommen die voor uw doel tellen en past uw regels toe op de rijen."},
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
        f"{say} One short sentence each.\n"
        "Also say which column names the business, payee, merchant or customer of each row, "
        "by its number, or 0 if none does.\n\n"
        "Answer with JSON only, no other text:\n"
        '{"columns": [{"n": 1, "keep": true, "why": "..."}, ...], "business": 3}'
    )


def _say(language: Optional[str]) -> str:
    return (f"Write each reason in {language}." if language else
            "Write each reason in the same language as the words under PURPOSE. If those words are English, write in English.")


def _asks(groups: List[str], remove: str) -> Tuple[str, str]:
    """The task and the JSON fields, for groups, removal or both."""
    parts, fields = [], []
    if remove:
        parts.append("decide whether it is one of the ROWS TO REMOVE")
        fields.append('"remove": false')
    if groups:
        parts.append("pick its group from GROUPS (those exact words, nothing else)")
        fields.append('"group": "..."')
    return " and ".join(parts), ", ".join(fields)


def _preamble(purpose: str, groups: List[str], remove: str) -> str:
    out = f"PURPOSE:\n{purpose}\n\n"
    if remove:
        out += f"ROWS TO REMOVE:\n{remove}\n\n"
    if groups:
        out += "GROUPS:\n" + "\n".join(f"- {g}" for g in groups) + "\n\n"
    return out


def groups_prompt(purpose: str, groups: List[str], headers: List[str],
                  batch: List[Tuple[int, List[str]]], language: Optional[str], remove: str = "") -> str:
    """Rows one by one: when no column names a business."""
    lines = []
    for number, cells in batch:
        pairs = "; ".join(f"{h}: {c[:CELL_CHARS]}" for h, c in zip(headers, cells) if c.strip())
        lines.append(f"Row {number}: {pairs}")
    task, fields = _asks(groups, remove)
    return (
        "A person is tidying a spreadsheet.\n\n" + _preamble(purpose, groups, remove) +
        "ROWS:\n" + "\n".join(lines) + "\n\n"
        f"For every row, {task}. Give a reason of a few words, and whether you are sure. "
        "Say sure only when it is plain; if it could go either way, or nothing fits, give your "
        f"closest answer and say not sure.\n{_say(language)}\n\n"
        "Answer with JSON only, no other text:\n"
        f'{{"rows": [{{"row": 2, {fields}, "why": "...", "sure": true}}, ...]}}'
    )


def business_key(value: str) -> str:
    """The business in a statement's description, without its store number,
    order code or city: "MCDONALD'S #40391", "AMAZON.CA*N421X9JM1",
    "WAL-MART 3065 3065" and "VIA RAIL/E8W3HW   MONT" become MCDONALD'S,
    AMAZON.CA, WAL-MART and VIA RAIL."""
    text = re.split(r"\s{2,}|\n", (value or "").strip())[0]
    # "PAID TO FLEXIBLE PAYMENT OPTION:-$1,044.00": every payment its own
    # "business" until the amount is cut (Osas's statement, 2026-12-12).
    text = re.sub(r"[:\s]*-?[$€£¥₦]-?[\d,]+(?:\.\d+)?.*$", "", text)
    text = text.split("*")[0]
    text = re.sub(r"#.*$", "", text)
    text = re.sub(r"/[A-Za-z0-9]*\d[A-Za-z0-9]*$", "", text.strip())
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"[\s-]+[A-Za-z]{0,2}\d[\d-]*$", "", text.strip())
    text = text.strip(" -.,").upper()
    return text or (value or "").strip().upper()[:40]


def businesses_prompt(purpose: str, groups: List[str], remove: str, headers: List[str],
                      batch: List[Tuple[int, str, List[List[str]]]], language: Optional[str]) -> str:
    """Businesses, each once, with a couple of its rows as examples."""
    lines = []
    for number, name, examples in batch:
        shown = " | ".join("; ".join(f"{h}: {c[:CELL_CHARS]}" for h, c in zip(headers, cells) if c.strip())
                           for cells in examples)
        lines.append(f"{number}. {name} ({len(examples)} of its rows: {shown})")
    task, fields = _asks(groups, remove)
    return (
        "A person is tidying a spreadsheet. Its rows are listed by the business each one is with.\n\n"
        + _preamble(purpose, groups, remove) +
        "BUSINESSES:\n" + "\n".join(lines) + "\n\n"
        f"For every business, {task}. Say whether you know what this business is: a real company or "
        "kind of place you recognise from its name, not a guess from words in the name. Give a reason "
        "of a few words, and whether you are sure.\n"
        f"{_say(language)}\n\n"
        "Answer with JSON only, no other text:\n"
        f'{{"businesses": [{{"n": 1, "known": true, {fields}, "why": "...", "sure": true}}, ...]}}'
    )


def read_decisions(answer: Optional[dict], listing: str, key: str, ids: List[int], groups: List[str],
                   remove: str, unknown_is_check: bool) -> Dict[int, Tuple[str, str, bool, bool]]:
    """{id: (group, why, check, remove)} for every id asked about.

    Never removes on a guess: an unsure "remove" keeps the row, marked Check.
    """
    by_lower = {g.lower(): g for g in groups}
    got: Dict[int, Tuple[str, str, bool, bool]] = {}
    for item in (answer or {}).get(listing) or []:
        if not isinstance(item, dict) or not isinstance(item.get(key), int):
            continue
        why = str(item.get("why") or "").strip()[:200]
        sure = item.get("sure") is True
        check = not sure
        group = ""
        removing = bool(remove) and item.get("remove") is True
        if groups and not (removing and sure):  # a row going to Removed needs no group
            group = by_lower.get(str(item.get("group") or "").strip().lower(), "")
            if not group:
                check, why = True, why or "No group fitted."
        if removing and not sure:
            removing, check = False, True
            why = f"Might be a row to remove: {why}" if why else "Might be a row to remove."
        if unknown_is_check and item.get("known") is False:
            check = True
            why = f"Not a business the AI recognises. {why}".strip()
        got[item[key]] = (group, why, check, removing)
    return {n: got.get(n, ("", "Not sorted. Check this row.", True, False)) for n in ids}


_OPS = (("starts with", "starts"), ("less than", "<"), ("more than", ">"), ("greater than", ">"),
        ("contains", "contains"), ("below", "<"), ("under", "<"), ("above", ">"), ("over", ">"),
        ("equals", "="), ("is", "="), ("<", "<"), (">", ">"), ("=", "="))


def _number(value: str) -> Optional[float]:
    v = (value or "").strip().replace(" ", "")
    negative = v.startswith("(") and v.endswith(")")
    v = v.strip("()")
    found = re.fullmatch(r"(-)?[$€£¥₦]?(-)?(\d[\d,]*)(\.\d+)?", v)
    if not found:
        return None
    number = float(found.group(3).replace(",", "") + (found.group(4) or ""))
    return -number if (negative or found.group(1) or found.group(2)) else number


def parse_rule(text: str, headers: List[str], groups: List[str]) -> Tuple[int, str, str, str]:
    """"Amount below 0 means remove" -> (column, op, value, action).

    action is "remove", "keep" or a group's name. Refused with a plain message
    when it names a column or a group the sheet does not have."""
    rule = (text or "").strip()
    if " means " not in rule.lower():
        raise ValueError(f'"{rule}": write it as: Amount below 0 means remove')
    at = rule.lower().rindex(" means ")
    condition, action = rule[:at].strip(), rule[at + 7:].strip().rstrip(".")
    for header in sorted(headers, key=len, reverse=True):
        if condition.lower().startswith(header.lower() + " "):
            rest = condition[len(header):].strip()
            for word, op in _OPS:
                if rest.lower().startswith(word + " ") or (len(word) == 1 and rest.startswith(word)):
                    value = rest[len(word):].strip().strip('"\'')
                    if op in "<>" and _number(value) is None:
                        raise ValueError(f'"{rule}": {value} is not a number')
                    if action.lower() in ("remove", "keep"):
                        action = action.lower()
                    elif groups:
                        match = next((g for g in groups if g.lower() == action.lower()), None)
                        if match is None:
                            raise ValueError(f'"{rule}": {action} is not one of your groups')
                        action = match
                    elif not action:
                        raise ValueError(f'"{rule}": say remove, keep or a group after means')
                    return headers.index(header), op, value, action
            raise ValueError(f'"{rule}": use below, above, is, contains or starts with')
    raise ValueError(f'"{rule}": there is no column by that name')


def rule_matches(op: str, value: str, cell: str) -> bool:
    if op in "<>":
        number = _number(cell)
        return number is not None and (number < _number(value) if op == "<" else number > _number(value))
    if op == "=":
        return cell.strip().lower() == value.lower()
    if op == "contains":
        return value.lower() in cell.lower()
    return cell.strip().lower().startswith(value.lower())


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


# 15, not 30: at 30 a whole reply sometimes came back cut off or unreadable
# and every business in it was marked Check (67 of 164 rows in one run).
BUSINESS_BATCH = 15
# "medium" was tried for businesses (2026-12-12) and was worse: gpt-oss-20b
# spent the whole allowance thinking and returned nothing for whole batches,
# so 51 to 88 of 164 rows came back Check. "low", with one retry.
BUSINESS_EFFORT = EFFORT
EXAMPLES = 2


async def tidy_table(ask: Callable[..., Awaitable[str]], progress: Callable[..., Awaitable[None]],
                     headers: List[str], rows: List[List[str]], purpose: str, groups: List[str],
                     keep: List[str], drop: List[str], language: Optional[str], *,
                     remove: str = "", rules: Sequence[str] = (), unknown_is_check: bool = True) -> Dict:
    """The whole tidy of one table, every step in order.

    Returns {"columns", "tidied": (headers, rows), "removed": (headers, rows)}.
    Separate from the job so it can be measured as it runs, with the real
    model, outside a workspace. ask(prompt, max_tokens, effort=EFFORT) -> reply text.
    """
    try:
        parsed = [parse_rule(r, headers, groups) + (r.strip().rstrip("."),) for r in rules if r.strip()]
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Check your rule {exc}")
    remove = (remove or "").strip()
    sorting = bool(groups or remove)
    ruled_groups = any(a not in ("remove", "keep") for _, _, _, a, _ in parsed)
    show_group = bool(groups) or ruled_groups
    show_why = sorting or bool(parsed)

    await progress(1, None, "Choosing columns")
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
    business = (answer or {}).get("business")
    business = business - 1 if isinstance(business, int) and 1 <= business <= len(headers) else None

    # Row numbers are the spreadsheet's own (the header is row 1) so a person
    # can find the original line. Approximate when the file has blank rows.
    numbered = list(enumerate(rows, start=2))
    total = 2
    decided: Dict[int, Tuple[str, str, bool, bool]] = {}
    by_rule: Dict[int, Tuple[str, str]] = {}
    for number, cells in numbered:
        for column, op, value, action, written in parsed:
            if rule_matches(op, value, cells[column] if column < len(cells) else ""):
                by_rule[number] = (action, f"Your rule: {written}.")
                break
    # Rows a rule removed or grouped need no AI; "keep" rows still get a group.
    open_rows = [(n, c) for n, c in numbered if by_rule.get(n, ("keep",))[0] == "keep"]

    if sorting and business is not None:
        names_seen: Dict[str, List[int]] = {}
        for number, cells in open_rows:
            names_seen.setdefault(business_key(cells[business] if business < len(cells) else ""), []).append(number)
        listing = list(names_seen.items())
        by_number = dict(numbered)
        batches = [listing[i:i + BUSINESS_BATCH] for i in range(0, len(listing), BUSINESS_BATCH)]
        total = 2 + len(batches)
        for n, batch in enumerate(batches, start=1):
            await progress(1 + n, total,
                           f"Sorting businesses {(n - 1) * BUSINESS_BATCH + 1:,} to "
                           f"{(n - 1) * BUSINESS_BATCH + len(batch):,} of {len(listing):,}")
            start = (n - 1) * BUSINESS_BATCH + 1
            shown = [(start + i, name, [[by_number[r][k] for k in kept] for r in numbers[:EXAMPLES]])
                     for i, (name, numbers) in enumerate(batch)]
            prompt = businesses_prompt(purpose, groups, remove, kept_headers, shown, language)
            answer = parse_json(await ask(prompt, 4000, BUSINESS_EFFORT))
            if len((answer or {}).get("businesses") or []) < len(shown):
                # One more try for a reply cut off or unreadable; what is still
                # missing after it is marked Check, never guessed.
                answer = parse_json(await ask(prompt, 4000, BUSINESS_EFFORT)) or answer
            said = read_decisions(answer, "businesses", "n", [x[0] for x in shown],
                                  groups, remove, unknown_is_check)
            for (number_in_list, _, _), (_, numbers) in zip(shown, batch):
                for row in numbers:
                    decided[row] = said[number_in_list]
    elif sorting:
        batches = [open_rows[i:i + BATCH] for i in range(0, len(open_rows), BATCH)]
        total = 2 + len(batches)
        for n, batch in enumerate(batches, start=1):
            await progress(1 + n, total,
                           f"Sorting rows {batch[0][0] - 1:,} to {batch[-1][0] - 1:,} of {len(rows):,}")
            trimmed = [(number, [cells[i] for i in kept]) for number, cells in batch]
            reply = await ask(groups_prompt(purpose, groups, kept_headers, trimmed, language, remove), 3000)
            decided.update(read_decisions(parse_json(reply), "rows", "row", [x[0] for x in batch],
                                          groups, remove, False))

    await progress(total, total, "Saving")
    tidied, removed = [], []
    for number, cells in numbered:
        row = [cells[i] for i in kept]
        group, why, check, removing = decided.get(number, ("", "", False, False))
        if number in by_rule:
            action, rule_why = by_rule[number]
            if action == "remove":
                group, why, check, removing = "", rule_why, False, True
            elif action != "keep":
                group, why, check, removing = action, rule_why, False, False
            else:
                removing = False
                why = f"{rule_why} {why}".strip()
        if removing:
            removed.append([number, why] + row)
        else:
            tidied.append([number] + (["Check" if check else ""] if sorting else []) +
                          ([group] if show_group else []) + ([why] if show_why else []) + row)
    if sorting:
        tidied.sort(key=lambda r: r[1] != "Check")  # stable: Check first, then file order
    tidied_headers = (["Row"] + (["Check"] if sorting else []) + (["Group"] if show_group else []) +
                      (["Why"] if show_why else []) + kept_headers)
    return {"columns": columns, "tidied": (tidied_headers, tidied),
            "removed": (["Row", "Why"] + kept_headers, removed)}


@addon.tool("syntext", "tidy", title="Tidy a spreadsheet",
            description="Keeps the columns that matter for what you need and applies your own rules to the rows.",
            form=FORM, needs=addon.UPLOAD, produces="file", devices=("desktop", "tablet"),
            time_limit=1800, translations=TRANSLATIONS, settings=SETTINGS)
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

    settings = job.settings or {}
    drop = drop + [d for d in settings.get("always_drop", []) if d.lower() not in (x.lower() for x in drop)]
    done = await tidy_table(
        lambda prompt, max_tokens, effort=EFFORT: addon.models.ask(job, prompt, max_tokens=max_tokens, effort=effort),
        job.progress, headers, rows, purpose, groups, keep, drop, job.language,
        remove=inputs.get("remove") or "", rules=inputs.get("rules") or [],
        unknown_is_check=settings.get("unknown_is_check", True))
    columns = done["columns"]
    out_headers, out_rows = done["tidied"]
    removed_headers, removed_rows = done["removed"]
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
        *([{"name": "Removed", "headers": removed_headers, "rows": removed_rows}] if removed_rows else []),
        {"name": "Columns", "headers": ["Column", "Kept", "Why"],
         "rows": [[c["name"], "Yes" if c["keep"] else "No", c["why"]] for c in columns]},
    ])
