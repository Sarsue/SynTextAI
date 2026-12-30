"""Fill in a template: your own Word document, filled from the workspace's documents.

Give it a Word template and say what it is for. What comes back is a draft with every
blank, what goes in it, and the words of the document that say so. A person corrects it
there; Word then downloads the template itself, filled in as the draft reads. Built
2026-12-30 with the add-on toolbox only.

What a blank is, and writing in it, is code (addon.template). A model does two things:
turns a blank into a question to search with, and reads the answer out of the passages.
Then code checks it, because a wrong figure in a company's own form looks right:

    the quote           must be in the passage it names
    every number        in the answer must be in what was quoted from, or typed by the person
    a choice            must be one the template offers

and a second question to the model asks only whether each quote proves its answer for this
template: a maker is not the customer, another model's rating is not this one's, and a rule
about two methods does not say which one the business uses.

An answer that fails is asked for once more with other passages, and then left out. A
blank without an answer stays empty and highlighted, first in the draft. Nobody's
signature is ever filled in.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from fastapi import HTTPException, status

from api import addon

logger = logging.getLogger(__name__)

AT_ONCE = 6                 # blanks in one question
TURNS = asyncio.Semaphore(4)
SEARCHES = asyncio.Semaphore(3)     # more at once and the reranker runs out of time
WAITS = (5, 20)
PASSAGES = 5                # for each blank
MOST_PASSAGES = 18          # in one question
WHOLE = 40_000              # letters of one document that are read whole instead of searched
AROUND = 9_000              # letters of the template shown around the blanks asked about
EFFORT = os.getenv("TEMPLATE_REASONING_EFFORT", "low").strip().lower() or None

# In the draft, in the language the person reads answers in: how much was filled; what is left
# to fill; what was filled; left to sign; program code, pictures and more blanks left alone; the person's own words.
WORDS = {
    "English": ("{done} of {all} blanks filled in. Correct anything below, then press Word: you get your own template, filled in as this page reads.",
        "Fill these in", "Filled in", "Left for a person to sign: {what}", "This template has program code in it ({% … %}), which was left as it was.",
        "It has places for pictures, which were left as they were.", "It has more blanks than can be filled at once. The rest were left as they were.", "What you typed"),
    "French": ("{done} champs remplis sur {all}. Corrigez ci-dessous, puis appuyez sur Word : vous obtenez votre propre modèle, rempli comme sur cette page.",
        "À remplir", "Rempli", "À signer par une personne : {what}", "Ce modèle contient du code ({% … %}), laissé tel quel.",
        "Il contient des emplacements d’images, laissés tels quels.", "Il a plus de champs que ce qui peut être rempli en une fois. Les autres sont restés tels quels.", "Ce que vous avez saisi"),
    "Spanish": ("{done} de {all} campos rellenados. Corrija lo que haga falta y pulse Word: obtendrá su propia plantilla, rellenada como en esta página.",
        "Por rellenar", "Rellenado", "Para que lo firme una persona: {what}", "Esta plantilla contiene código ({% … %}), que se dejó como estaba.",
        "Tiene espacios para imágenes, que se dejaron como estaban.", "Tiene más campos de los que se pueden rellenar a la vez. Los demás se dejaron como estaban.", "Lo que usted escribió"),
    "Portuguese": ("{done} de {all} campos preenchidos. Corrija o que for preciso e clique em Word: você recebe o seu próprio modelo, preenchido como nesta página.",
        "Para preencher", "Preenchido", "Para uma pessoa assinar: {what}", "Este modelo contém código ({% … %}), que ficou como estava.",
        "Ele tem lugares para imagens, que ficaram como estavam.", "Ele tem mais campos do que se pode preencher de uma vez. Os demais ficaram como estavam.", "O que você digitou"),
    "German": ("{done} von {all} Feldern ausgefüllt. Korrigieren Sie unten und klicken Sie auf Word: Sie erhalten Ihre eigene Vorlage, ausgefüllt wie auf dieser Seite.",
        "Bitte ausfüllen", "Ausgefüllt", "Von einer Person zu unterschreiben: {what}", "Diese Vorlage enthält Programmcode ({% … %}), der unverändert blieb.",
        "Sie enthält Plätze für Bilder, die unverändert blieben.", "Sie hat mehr Felder, als auf einmal ausgefüllt werden können. Die übrigen blieben unverändert.", "Was Sie eingegeben haben"),
    "Italian": ("{done} campi compilati su {all}. Corregga qui sotto, poi prema Word: riceverà il suo modello, compilato come in questa pagina.",
        "Da compilare", "Compilato", "Da firmare a cura di una persona: {what}", "Questo modello contiene codice ({% … %}), lasciato com’era.",
        "Contiene spazi per immagini, lasciati com’erano.", "Ha più campi di quanti se ne possano compilare in una volta. Gli altri sono rimasti com’erano.", "Ciò che ha scritto lei"),
    "Dutch": ("{done} van {all} velden ingevuld. Verbeter hieronder wat nodig is en druk op Word: u krijgt uw eigen sjabloon, ingevuld zoals op deze pagina.",
        "Nog in te vullen", "Ingevuld", "Door een persoon te ondertekenen: {what}", "Dit sjabloon bevat programmacode ({% … %}), die ongewijzigd is gebleven.",
        "Het heeft plaatsen voor afbeeldingen, die ongewijzigd zijn gebleven.", "Het heeft meer velden dan in één keer ingevuld kunnen worden. De rest is ongewijzigd gebleven.", "Wat u hebt getypt"),
    "Russian": ("Заполнено полей: {done} из {all}. Исправьте ниже, что нужно, и нажмите Word: вы получите свой шаблон, заполненный как на этой странице.",
        "Заполните сами", "Заполнено", "Должен подписать человек: {what}", "В этом шаблоне есть программный код ({% … %}), он оставлен как был.",
        "В нём есть места для изображений, они оставлены как были.", "Полей больше, чем можно заполнить за один раз. Остальные оставлены как были.", "Что вы ввели"),
    "Vietnamese": ("Đã điền {done} trên {all} chỗ trống. Hãy sửa bên dưới rồi nhấn Word: bạn nhận được chính mẫu của mình, điền đúng như trang này.",
        "Cần điền", "Đã điền", "Để người ký: {what}", "Mẫu này có mã lập trình ({% … %}), được giữ nguyên.",
        "Mẫu có chỗ cho hình ảnh, được giữ nguyên.", "Mẫu có nhiều chỗ trống hơn mức điền được một lần. Phần còn lại được giữ nguyên.", "Điều bạn đã nhập"),
    "Chinese": ("已填写 {done} 处，共 {all} 处。请在下方更正，然后点击 Word：您会得到自己的模板，内容与本页一致。",
        "请填写", "已填写", "需由本人签名：{what}", "此模板含有程序代码（{% … %}），已保持原样。",
        "模板中有图片位置，已保持原样。", "空白处超过一次可填写的数量，其余保持原样。", "您输入的内容"),
    "Korean": ("빈칸 {all}개 중 {done}개를 채웠습니다. 아래에서 고친 뒤 Word를 누르면 이 페이지대로 채워진 원래 서식을 받습니다.",
        "직접 채워 주세요", "채운 항목", "사람이 서명할 곳: {what}", "이 서식에는 프로그램 코드({% … %})가 있어 그대로 두었습니다.",
        "그림 자리가 있어 그대로 두었습니다.", "한 번에 채울 수 있는 것보다 빈칸이 많아 나머지는 그대로 두었습니다.", "입력하신 내용"),
}


@dataclass
class Answer:
    value: Any
    source: Dict[str, Any] = field(default_factory=dict)
    quote: str = ""


def _refuse(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=message)


# --- Checking: code, not the model --------------------------------------------------------------

def _flat(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def quoted(quote: str, text: str) -> bool:
    """Whether the passage has these words. A quote with "..." in it is several."""
    parts = [_flat(p) for p in re.split(r"\.{3,}|…|\[\.*\]", quote or "")]
    parts = [p for p in parts if p]
    return bool(parts) and all(f" {p} " in f" {_flat(text)} " for p in parts)


# "three years" says 3: small numbers in the languages people write them out in.
_SMALL = [w.split() for w in """one un une uno una um uma ein eine een один một 一 한|two deux dos due dois duas zwei twee два hai 二 两 두|
three trois tres tre três drei drie три ba 三 세|four quatre cuatro quattro quatro vier четыре bốn 四 네|five cinq cinco cinque fünf vijf пять năm 五 다섯|
six seis sei sechs zes шесть sáu 六 여섯|seven sept siete sette sete sieben zeven семь bảy 七 일곱|eight huit ocho otto oito acht восемь tám 八 여덟|
nine neuf nueve nove neun negen девять chín 九 아홉|ten dix diez dieci dez zehn tien десять mười 十 열|eleven onze once undici elf одиннадцать|
twelve douze doce dodici doze zwölf twaalf двенадцать""".replace("\n", "").split("|")]


def written_out(text: str) -> str:
    """The figures for the small numbers a text has as words."""
    have = set(_flat(text).split())
    return " ".join(str(n) for n, words in enumerate(_SMALL, 1) if have & set(words))


def strangers(value: str, seen: str) -> List[str]:
    """Names in an answer that are nowhere in what it was read from. Names are not translated, so
    this holds across languages, except in German, where every noun has a capital."""
    have = set(_flat(seen).split())
    names = re.findall(r"(?<=[\w,;:’'\-/&] )[A-ZÀ-ÖØ-ÞА-Я][\w’'\-]{2,}", value)
    return [n for n in names if not set(_flat(n).split()) <= have]


def check(blank, given: Dict[str, Any], passages: Sequence[Dict[str, Any]], typed: str, today: str,
          language: Optional[str] = None) -> Tuple[Optional[Answer], str]:
    """The answer, or None and why it cannot be used."""
    value = given.get("value")
    if blank.kind == "rows":
        rows = [[" ".join(str(c if c is not None else "").split()) for c in r][:len(blank.columns)] for r in value if isinstance(r, list)] \
            if isinstance(value, list) else []
        value = [r + [""] * (len(blank.columns) - len(r)) for r in rows if any(r)][:60]
        words = "\n".join(" ".join(r) for r in value)
    else:
        if isinstance(value, list):
            value = "; ".join(str(v) for v in value) if blank.kind == "choice" else "\n".join(str(v) for v in value)
        value = words = str(value if value is not None else "").strip()
        if re.fullmatch(r"(?i)(null|none|unknown|n/?a|not (?:found|stated|specified|available|provided|given|mentioned)\W*|to be completed.*|_+|\[\[.*\]\]|)", value) \
                and not (blank.kind == "choice" and value):
            return None, ""
    if not value:
        return None, ""
    if blank.kind == "choice":
        found = [o for o in blank.options if addon.template.chosen(o, value, blank.options)]
        if not found or (len(found) > 1 and not blank.many):
            return None, "it is not one of the choices"
        value = "; ".join(found)
    elif isinstance(value, str) and blank.kind in ("text", "date"):
        value = addon.template.beside(blank, value)
    quote = " ".join(str(given.get("quote") or "").split())
    numbers = [n for n in (given.get("from") if isinstance(given.get("from"), list) else [given.get("from")]) if isinstance(n, int)]
    named = [p for n, p in enumerate(passages, 1) if n in numbers]
    where = next((p for p in [*named, *passages] if quoted(quote, p["text"])), None)
    if where is None and typed and (quoted(quote, typed) or blank.kind != "section" and quoted(words, typed)):
        lost = addon.translation.missing(words, f"{typed} {today}")
        return (Answer(value), "") if not lost else (None, f"{', '.join(lost)} is not in what was typed")
    if where is None and blank.kind == "date" and 0 in numbers and _flat(words) and not addon.translation.missing(words, today):
        return Answer(value), ""                            # the day the document is made
    if where is None and blank.kind not in ("rows", "section", "choice"):
        where = next((p for p in named if quoted(words, p["text"])), None)     # the answer is its own quote
        quote = words if where else quote
    if where is None:
        return None, "its quote is not in the passages"
    seen = " ".join([p["text"] for p in named] + [where["text"], typed, today])
    seen += f" {written_out(seen)}"
    lost = [] if blank.kind == "choice" else addon.translation.missing(words, seen)
    if lost:
        return None, f"{', '.join(lost)} is not in the passages"
    unknown = strangers(value, seen) if blank.kind == "text" and language != "German" else []
    if unknown:
        return None, f"{', '.join(unknown)} is not in the passages"
    return Answer(value, where, quote), ""


# --- Asking -------------------------------------------------------------------------------------

def _json(reply: str) -> Any:
    start, end = reply.find("{"), reply.rfind("}")
    try:
        return json.loads(reply[start:end + 1], strict=False) if end > start >= 0 else {}
    except ValueError:
        return {}


def around(text: str, numbers: Sequence[int], most: int = AROUND) -> str:
    """The template's words near these blanks, and how it opens."""
    if len(text) <= most:
        return text
    lines = text.split("\n")
    near = [i for i, line in enumerate(lines) if any(re.search(rf"\[\[{n}[\]:]", line) for n in numbers)]
    kept = {i for i in range(min(6, len(lines)))} | set(near)
    size = sum(len(lines[i]) + 1 for i in kept)
    for far in range(1, len(lines)):
        for i in [n + d for n in near for d in (-far, far)]:
            if 0 <= i < len(lines) and i not in kept:
                if size + len(lines[i]) > most:
                    far = None
                    break
                kept.add(i)
                size += len(lines[i]) + 1
        if far is None:
            break
    out, last = [], -1
    for i in sorted(kept):
        out += (["…"] if i > last + 1 else []) + [lines[i]]
        last = i
    return "\n".join(out)


def question_prompt(text: str, about: str, blanks) -> str:
    return f"""A business is filling in this template. A number in [[ ]] marks a blank.

TEMPLATE:
{text}

WHAT IT IS FOR: {about or "not said"}

For each of the blanks {', '.join(str(b.number) for b in blanks)}, write the question somebody would ask the business's own documents to find what goes
there. Each question stands on its own: name the subject (from WHAT IT IS FOR, or from the template), never "this" or "the blank".
Write JSON only, with all {len(blanks)} of them: {json.dumps({str(b.number): "a question" for b in blanks})}"""


def wants(blank) -> str:
    """What the model is told about one blank."""
    if blank.kind == "choice":
        return f"[[{blank.number}]] {blank.label}: {'any of, with ; between them' if blank.many else 'exactly one of'}: {' | '.join(blank.options)}"
    if blank.kind == "rows":
        return f"[[{blank.number}]] {blank.label}: a table. value is a list of rows, each a list of {len(blank.columns)} cells: {' | '.join(blank.columns)}"
    if blank.kind == "section":
        return f"[[{blank.number}]] {blank.label}: what goes under this heading, one to four short paragraphs or a list, in Markdown"
    return f"[[{blank.number}]] {blank.label}{': a date' if blank.kind == 'date' else ''}: only the words that go in the blank, not a sentence about them"


def proof_prompt(text: str, about: str, blanks, answers: Dict[int, "Answer"]) -> str:
    def near(a: Answer) -> str:
        flat = " ".join(a.source["text"].split())
        at = max(0, flat.lower().find(a.quote.lower()[:40]))
        return flat[max(0, at - 250):at + len(a.quote) + 250]
    asked = "\n\n".join(
        f"BLANK {b.number}: {b.label}\nANSWER: {answers[b.number].value}\nFROM: {answers[b.number].source['file_name']}\n"
        f"QUOTE: {answers[b.number].quote}\nAROUND IT: {near(answers[b.number])}" for b in blanks)
    return f"""You check a filled-in document before a business relies on it. A number in [[ ]] marks a blank.

TEMPLATE:
{text}

WHAT IT IS FOR: {about or "not said"}

{asked}

For each blank: does its quote, in that file, show that the answer is right for this blank of this template? The answer may be in another language
than the quote, and may be worded differently. Say false only for a reason like these:
- it is about another product, model, brand, person or company than the template is for, or the file is that other one's manual
- a maker, publisher or example is given as the customer, the client or the business itself
- a general rule, a list of possibilities or advice is given as what this business chose, did or has
- it answers another question than the blank asks
Write JSON only, with an entry for each of the blanks {', '.join(str(b.number) for b in blanks)}: {{"checks": [{{"blank": {blanks[0].number}, "ok": true or false, "why": "a few words, when false"}}]}}"""


def answer_prompt(text: str, about: str, blanks, passages: Sequence[Dict[str, Any]], typed: str, today: str, why: Dict[int, str],
                  language: Optional[str] = None) -> str:
    numbered = "\n\n".join(f"[{n}] {p['file_name']}{', ' + p['place'] if p.get('place') else ''}\n{p['text'].strip()}" for n, p in enumerate(passages, 1))
    again = "".join(f"\nLast time blank {n} was refused: {reason}." for n, reason in why.items() if reason)
    return f"""You fill in a business's own template, using ONLY what the numbered passages and WHAT THE PERSON SAID say.

TEMPLATE, where a number in [[ ]] marks a blank:
{text}

WHAT THE PERSON SAID (passage 0):
What it is for: {about or "not said"}
{typed}
Today is {today}.

PASSAGES from the business's documents:
{numbered or "none"}

FILL IN THESE BLANKS:
{chr(10).join(wants(b) for b in blanks)}

Rules:
- Take each value from a passage about the right thing: the same product, client, person or period the template is for. A figure for another
  model or another year is wrong, however close it looks.
- If nothing says what goes in a blank, its value is null. An empty blank is useful; a plausible guess is dangerous, because people will rely on it.
- Every value needs its "quote", a table or a section too: the words that prove most of it. "quote" is copied word for word from the passage, the shortest part that proves the value, in the passage's own language. "from" is the passage's number.
- Copy names, numbers, units and dates as they are written. Never add up, convert or round.
- Read the words around the blank: do not repeat a unit, a title or a currency sign the template already has there.
- Write the values in {language or 'the language of the template'}, whatever language the passages are in. Names stay as they are. Today's date is only for the date of this document itself.
Write JSON only, one entry for each of the blanks {', '.join(str(b.number) for b in blanks)}:
{{"answers": [{{"blank": {blanks[0].number}, "value": "what goes in it, or null", "from": the passage's number, "quote": "the passage's words"}}]}}{again}"""


class _Filling:
    def __init__(self, job: addon.Job, template, document: Dict, inputs: Dict[str, Any]):
        self.job, self.template, self.document = job, template, document
        self.about = (inputs.get("about") or "").strip()
        self.typed = "\n".join(inputs.get("answers") or [])
        self.source = inputs.get("source")
        self.today = dt.date.today().strftime("%d %B %Y (%Y-%m-%d)")
        self.questions: Dict[int, str] = {}
        self.whole: Optional[List[Dict[str, Any]]] = None
        self.done = 0

    async def ask(self, prompt: str, room: int) -> Any:
        for wait in (*WAITS, None):
            try:
                async with TURNS:
                    await self.job.check_stopped()
                    return _json(await addon.models.ask(self.job, prompt, max_tokens=room, effort=EFFORT, task="facts"))
            except HTTPException as e:                      # a busy service must not cost the blanks already filled
                if e.status_code != status.HTTP_503_SERVICE_UNAVAILABLE or wait is None:
                    raise
            await asyncio.sleep(wait)

    async def read_source(self) -> None:
        """One document to fill from: read whole when it is short enough."""
        if not self.source:
            return
        record = await addon.documents.get(self.job, self.source)
        pages = [p for p in await addon.documents.pages(self.job, self.source) if (p["text"] or "").strip()]
        if not pages:
            raise _refuse(f"Syntext found no words in {record['name']}. It may still be reading it.")
        if sum(len(p["text"]) for p in pages) <= WHOLE:
            self.whole = [{"file_id": record["id"], "file_name": record["name"], "page": p["page"],
                           "place": f"page {p['page']}" if len(pages) > 1 else None, "text": p["text"]} for p in pages]

    async def plan(self, blanks) -> None:
        if self.whole is not None:
            return

        async def some(part):
            said = await self.ask(question_prompt(around(self.template.text, [b.number for b in part]), self.about, part), 3000)
            for b in part:
                q = said.get(str(b.number)) if isinstance(said, dict) else None
                self.questions[b.number] = q.strip()[:400] if isinstance(q, str) and q.strip() else f"{self.about} {b.label}".strip()
        await asyncio.gather(*(some(blanks[i:i + 25]) for i in range(0, len(blanks), 25)))

    async def find(self, blank, again: bool) -> List[Dict[str, Any]]:
        words = f"{blank.label} {' '.join(blank.columns)} {self.about}".strip() if again else self.questions[blank.number]
        async with SEARCHES:
            await self.job.check_stopped()
            found = await addon.search.search(self.job, self.job.workspace_id, words, limit=50 if self.source else 2 * PASSAGES + 2)
        found = [p for p in found if p["file_id"] != self.document["id"] and (p["text"] or "").strip()
                 and (not self.source or p["file_id"] == self.source)]
        return found[:PASSAGES * (2 if again or blank.kind in ("rows", "section") else 1)]

    async def passages(self, blanks, again: bool) -> List[Dict[str, Any]]:
        if self.whole is not None:
            return self.whole
        found = await asyncio.gather(*(self.find(b, again) for b in blanks))
        out, seen = [], set()
        for turn in range(max(map(len, found), default=0)):         # each blank's best first
            for mine in found:
                if turn < len(mine) and len(out) < MOST_PASSAGES:
                    key = (mine[turn]["file_id"], mine[turn]["page"], mine[turn]["text"][:200])
                    if key not in seen:
                        seen.add(key)
                        out.append(mine[turn])
        return out

    async def answer(self, blanks, why: Optional[Dict[int, str]] = None) -> Tuple[Dict[int, Answer], Dict[int, str]]:
        passages = await self.passages(blanks, again=why is not None)
        said = await self.ask(answer_prompt(around(self.template.text, [b.number for b in blanks]), self.about, blanks, passages,
                                            self.typed, self.today, why or {}, self.template.language), 6000)
        given = {a.get("blank"): a for a in (said.get("answers") if isinstance(said, dict) else None) or [] if isinstance(a, dict)}
        good, bad = {}, {}
        for b in blanks:
            found, reason = check(b, given.get(b.number) or {}, passages, f"{self.about}\n{self.typed}".strip(), self.today, self.template.language)
            if found:
                good[b.number] = found
            else:
                bad[b.number] = reason
        proof = [b for b in blanks if b.number in good and good[b.number].source]
        if proof:
            for _ in range(2):
                said = await self.ask(proof_prompt(around(self.template.text, [b.number for b in proof]), self.about, proof, good), 4000)
                for c in (said.get("checks") if isinstance(said, dict) else None) or []:
                    if isinstance(c, dict) and c.get("ok") is False and c.get("blank") in good:
                        bad[c["blank"]] = str(c.get("why") or "its quote does not prove it")[:200]
                        good.pop(c["blank"])
                    if isinstance(c, dict):
                        proof = [b for b in proof if b.number != c.get("blank")]
                if not proof:
                    break
            for b in proof:                                 # nobody checked it, so nobody relies on it
                bad[b.number] = "it could not be checked"
                good.pop(b.number, None)
        if bad:
            logger.info("fill_template: %s", {n: r for n, r in bad.items() if r})
        return good, bad

    async def fill(self, blanks) -> Dict[int, Answer]:
        await self.job.progress(0, len(blanks), "Finding what your documents say")
        await self.read_source()
        await self.plan(blanks)
        out: Dict[int, Answer] = {}

        async def part(some):
            good, bad = await self.answer(some)
            left = [b for b in some if b.number in bad]
            if left and (self.whole is None or any(bad.values())):
                more, _ = await self.answer(left, bad)
                good.update(more)
            out.update(good)
            self.done += len(some)
            await self.job.progress(self.done, len(blanks), "Filling in the template")
        await asyncio.gather(*(part(blanks[i:i + AT_ONCE]) for i in range(0, len(blanks), AT_ONCE)))
        return out


def draft(template, answers: Dict[int, Answer], title: str, language: Optional[str]) -> str:
    """What a person reads, corrects and approves."""
    w = WORDS.get(language or "", WORDS["English"])
    mine = [b for b in template.blanks if not b.signature]
    signed = list(dict.fromkeys(b.label for b in template.blanks if b.signature))
    out = [f"# {title}", "", w[0].replace("{done}", str(len(answers))).replace("{all}", str(len(mine))), ""]
    for note, says in (("code", w[4]), ("pictures", w[5]), ("more", w[6])):
        if note in template.notes:
            out += [says, ""]
    if signed:
        out += [w[3].replace("{what}", ", ".join(signed)), ""]
    left = [b for b in mine if b.number not in answers]
    if left:
        out += [f"## {w[1]}", "", *(addon.template.entry(b, "") for b in left)]
    if answers:
        out += [f"## {w[2]}", ""]
        for b in mine:
            if b.number in answers:
                a = answers[b.number]
                place = ", ".join(x for x in (a.source.get("file_name"), a.source.get("place")) if x) or w[7]
                quote = a.quote if len(a.quote) <= 300 else a.quote[:300].rsplit(" ", 1)[0] + "…"
                out.append(addon.template.entry(b, a.value, f"{place}: “{quote}”" if quote and a.source else place))
    return "\n".join(out).strip() + "\n"


FORM = {
    "type": "object",
    "properties": {
        "template": {"type": "integer", "format": "document", "title": "Your Word template", "accept": [".docx"]},
        "about": {"type": "string", "title": "What it is for", "maxLength": 500,
                  "description": "The client, product or job it is about. A service report for the P-200 pump at Acme."},
        "source": {"type": "integer", "format": "document", "title": "Fill it from one document",
                   "description": "Optional. Leave it empty to use every document here."},
        "answers": {"type": "array", "title": "What you already know", "items": {"type": "string", "maxLength": 500}, "maxItems": 50,
                    "description": "Optional, one per line. Client = Acme Ltd"},
    },
    "required": ["template"],
}

TRANSLATIONS = {
    "de": {"title": "Eine Vorlage ausfüllen", "description": "Füllt Ihre eigene Word-Vorlage aus Ihren Dokumenten aus und zeigt zu jeder Angabe die Quelle.", "fields": {
        "template": {"title": "Ihre Word-Vorlage"}, "about": {"title": "Wofür sie ist", "description": "Der Kunde, das Produkt oder der Auftrag, um den es geht. Ein Servicebericht für die Pumpe P-200 bei Acme."},
        "source": {"title": "Aus einem Dokument ausfüllen", "description": "Optional. Leer lassen, um alle Dokumente hier zu verwenden."},
        "answers": {"title": "Was Sie schon wissen", "description": "Optional, eines pro Zeile. Kunde = Acme Ltd"}}},
    "es": {"title": "Rellenar una plantilla", "description": "Rellena su propia plantilla de Word con sus documentos y muestra la fuente de cada dato.", "fields": {
        "template": {"title": "Su plantilla de Word"}, "about": {"title": "Para qué es", "description": "El cliente, el producto o el trabajo del que trata. Un informe de servicio de la bomba P-200 en Acme."},
        "source": {"title": "Rellenar con un solo documento", "description": "Opcional. Déjelo vacío para usar todos los documentos de aquí."},
        "answers": {"title": "Lo que ya sabe", "description": "Opcional, uno por línea. Cliente = Acme Ltd"}}},
    "fr": {"title": "Remplir un modèle", "description": "Remplit votre propre modèle Word à partir de vos documents et montre la source de chaque information.", "fields": {
        "template": {"title": "Votre modèle Word"}, "about": {"title": "À quoi il sert", "description": "Le client, le produit ou le travail concerné. Un rapport d’entretien de la pompe P-200 chez Acme."},
        "source": {"title": "Remplir à partir d’un seul document", "description": "Facultatif. Laissez vide pour utiliser tous les documents d’ici."},
        "answers": {"title": "Ce que vous savez déjà", "description": "Facultatif, un par ligne. Client = Acme Ltd"}}},
    "it": {"title": "Compilare un modello", "description": "Compila il suo modello Word con i suoi documenti e mostra la fonte di ogni dato.", "fields": {
        "template": {"title": "Il suo modello Word"}, "about": {"title": "A cosa serve", "description": "Il cliente, il prodotto o il lavoro di cui tratta. Un rapporto di assistenza per la pompa P-200 presso Acme."},
        "source": {"title": "Compilare da un solo documento", "description": "Facoltativo. Lasci vuoto per usare tutti i documenti qui."},
        "answers": {"title": "Ciò che sa già", "description": "Facoltativo, uno per riga. Cliente = Acme Ltd"}}},
    "ko": {"title": "서식 채우기", "description": "가지고 있는 Word 서식을 문서 내용으로 채우고 항목마다 출처를 보여 줍니다.", "fields": {
        "template": {"title": "Word 서식"}, "about": {"title": "용도", "description": "대상 고객, 제품 또는 작업입니다. Acme의 P-200 펌프 정비 보고서."},
        "source": {"title": "한 문서로만 채우기", "description": "선택 사항입니다. 비워 두면 여기 있는 모든 문서를 사용합니다."},
        "answers": {"title": "이미 아는 내용", "description": "선택 사항이며 한 줄에 하나씩 입력합니다. 고객 = Acme Ltd"}}},
    "nl": {"title": "Een sjabloon invullen", "description": "Vult uw eigen Word-sjabloon in met uw documenten en toont bij elk gegeven de bron.", "fields": {
        "template": {"title": "Uw Word-sjabloon"}, "about": {"title": "Waar het voor is", "description": "De klant, het product of de klus waar het om gaat. Een servicerapport voor de P-200-pomp bij Acme."},
        "source": {"title": "Uit één document invullen", "description": "Optioneel. Laat leeg om alle documenten hier te gebruiken."},
        "answers": {"title": "Wat u al weet", "description": "Optioneel, één per regel. Klant = Acme Ltd"}}},
    "pt": {"title": "Preencher um modelo", "description": "Preenche o seu próprio modelo do Word com os seus documentos e mostra a fonte de cada dado.", "fields": {
        "template": {"title": "Seu modelo do Word"}, "about": {"title": "Para que serve", "description": "O cliente, o produto ou o trabalho de que trata. Um relatório de serviço da bomba P-200 na Acme."},
        "source": {"title": "Preencher com um só documento", "description": "Opcional. Deixe vazio para usar todos os documentos daqui."},
        "answers": {"title": "O que você já sabe", "description": "Opcional, um por linha. Cliente = Acme Ltd"}}},
    "ru": {"title": "Заполнить шаблон", "description": "Заполняет ваш шаблон Word по вашим документам и показывает источник каждого значения.", "fields": {
        "template": {"title": "Ваш шаблон Word"}, "about": {"title": "Для чего он", "description": "Клиент, изделие или работа, о которых идёт речь. Отчёт об обслуживании насоса P-200 в Acme."},
        "source": {"title": "Заполнить по одному документу", "description": "Необязательно. Оставьте пустым, чтобы использовать все документы здесь."},
        "answers": {"title": "Что вы уже знаете", "description": "Необязательно, по одному в строке. Клиент = Acme Ltd"}}},
    "vi": {"title": "Điền vào mẫu", "description": "Điền mẫu Word của bạn từ tài liệu của bạn và cho biết nguồn của từng mục.", "fields": {
        "template": {"title": "Mẫu Word của bạn"}, "about": {"title": "Dùng để làm gì", "description": "Khách hàng, sản phẩm hoặc công việc liên quan. Báo cáo bảo trì bơm P-200 tại Acme."},
        "source": {"title": "Điền từ một tài liệu", "description": "Không bắt buộc. Để trống để dùng mọi tài liệu ở đây."},
        "answers": {"title": "Điều bạn đã biết", "description": "Không bắt buộc, mỗi dòng một mục. Khách hàng = Acme Ltd"}}},
    "zh": {"title": "填写模板", "description": "用您的文档填写您自己的 Word 模板，并注明每项内容的出处。", "fields": {
        "template": {"title": "您的 Word 模板"}, "about": {"title": "用途", "description": "涉及的客户、产品或工作。Acme 的 P-200 水泵维修报告。"},
        "source": {"title": "只用一份文档填写", "description": "可选。留空则使用这里的所有文档。"},
        "answers": {"title": "您已知道的内容", "description": "可选，每行一项。客户 = Acme Ltd"}}},
}


@addon.tool("syntext", "fill_template", title="Fill in a template",
            description="Fills in your own Word template from your documents, and shows where each answer came from.",
            form=FORM, needs="upload", produces="draft", time_limit=1800, translations=TRANSLATIONS, group="create")
async def fill_template(job: addon.Job, inputs: Dict[str, Any]) -> None:
    if inputs.get("source") == inputs["template"]:
        raise _refuse("Pick a different document to fill it from than the template itself.")
    document = await addon.documents.get(job, inputs["template"])
    await job.progress(0, None, "Reading the template")
    template = await addon.template.read(job, inputs["template"])
    blanks = [b for b in template.blanks if not b.signature]
    if not blanks:
        raise _refuse("Syntext found nothing to fill in. Mark each blank in the template like {{client name}} or [Client name], "
                      "or leave a line, an empty table cell or a Word form box.")
    filling = _Filling(job, template, document, inputs)
    answers = await filling.fill(blanks)
    name = document["name"].rsplit(".", 1)[0]
    title = f"{name} ({filling.about[:80]})" if filling.about else name
    used: Dict[Tuple, Dict[str, Any]] = {}
    for a in answers.values():
        if a.source:
            used.setdefault((a.source["file_id"], a.source["page"]), a.source)
    await addon.results.save_draft(
        job, job.workspace_id, title=title, made_by="Fill in a template",
        request=f"Fill in {document['name']}" + (f": {filling.about}" if filling.about else ""),
        content=draft(template, answers, title, job.language), files={addon.template.KEPT: template.file}, sources=list(used.values()))
