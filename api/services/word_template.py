"""Somebody's own Word template: find what is left to fill in, and fill it in.

Built 2026-12-30 for Fill in a template (api/builtin/fill_template.py). The template
stays the template: its fonts, logo, tables, headers and numbering are not touched,
because the only thing written is what goes in a blank.

No AI model here. What counts as a blank is code, so the same template always has the
same blanks, numbered in the order a person reads them:

    marks       {{client}}  {client}  ${client}  <<client>>  «client»  <Client name>
                [Client name]  [●]  ____  __/__/____  ......  XXXX, and highlighted words
    controls    Word's own boxes: text, date, drop-down, tick box; the older form
                fields; mail merge fields
    ticks       ☐ Yes ☐ No, [ ] Yes [ ] No, and a row under Yes | No | N/A
    tables      an empty cell beside its label or under its heading; empty rows under
                a header row, with rows added when there is more to say
    labels      "Prepared by:" with nothing after it
    sections    a heading with nothing under it

in the page, its headers and footers, and its text boxes. A mark with a name that is
there five times is one blank, filled in five places.

A signature is found and never filled: a machine does not sign (`Blank.signature`).

What it does not do: footnotes, pictures to put in, instructions that nothing marks as
such ("Describe the scope here." in plain words), and templates with program code in
them ({% if %}).
"""
from __future__ import annotations

import copy
import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Tuple

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
MOST_BLANKS = 150
MOST_UNPACKED = 200 * 1024 * 1024
KEPT = "template.docx"          # beside a draft made from a template (draft_files.py)
GAP = "____"                    # what a blank nobody could fill shows, in the draft and in Word
HELD = "\ufffc"                 # stands in a paragraph's text for a control or a field

_NAMED = (
    r"\{\{\s*(?P<a>[^{}\n]{1,120}?)\s*\}\}", r"\$\{(?P<b>[^{}\n]{1,80})\}", r"\{(?P<c>[^\W\d_][^{}\n]{0,80})\}",
    r"<<\s*(?P<d>[^<>\n]{1,120}?)\s*>>", r"«\s*(?P<e>[^«»\n]{1,120}?)\s*»", r"<(?P<f>[^\W\d_][^<>@/\n]{1,80})>",
    r"\[\[\s*(?P<g>[^\[\]\n]{1,120}?)\s*\]\]", r"\[(?P<h>[^\W\d_][^\[\]\n]{1,300})\]",
)
_BARE = (r"\[\s*[●•_.…\s]*[●•_.…][●•_.…\s]*\]", r"_{2,}(?:\s*[/.\-–]\s*_{2,})*", r"\.{5,}|…{2,}", r"\b[Xx]{2}([/.\-])[Xx]{2}\1[Xx]{2,4}\b|\bX{3,}\b")
MARK = re.compile("|".join(_NAMED + _BARE))
CODE = re.compile(r"\{%|\{#")
BOX = re.compile(r"[☐□❏❑◻▢]|\[ {0,3}\]")
TICKED = re.compile(r"[☒☑■✓✔]|\[[xX]\]")
_WINGDINGS_EMPTY = {"F0A8", "F06F", "F071", "F072", "00A8", "006F", "0071", "0072"}
# Not things to fill in, though they are in brackets.
_NOT_MARKS = re.compile(r"^(?:sic|sic\.|end|fig(?:ure)?\.? ?\d+|table \d+|ref(?:erence)?\.? ?\d+|emphasis added|\.\.\.)$", re.I)

_SIGN = re.compile(
    r"\bsignature|\bsigned\b|\bsign here|\binitials?\b|\bfirma\b|\bfirmado|\bassinatura|\bassinado|\bunterschrift|\bunterzeichn|"
    r"\bhandtekening|\bondertekend|\bparaaf\b|\bparaphe|\bsigné|\bпод ?пис|\bподпис|chữ ký|ký tên|签名|签字|签章|簽名|서명|날인", re.I)
_DATE = re.compile(r"\bdate|\bdated\b|\bfecha|\bdatum|\bdata\b|\bдата|ngày|日期|날짜|일자", re.I)
# Column headings that are answers, so a row under them wants one of them ticked.
_ANSWERS = {w for line in """yes no n/a na n.a. ok not-ok pass fail good fair poor done
oui non s.o. conforme non-conforme sí si não nao ja nein nee entf. sì да нет có không 是 否 예 아니요 아니오 해당없음 不适用 合格 不合格
""".splitlines() for w in line.split()}


@dataclass
class Spot:
    how: str                    # mark | control | field | cell | after | under | box | rows
    at: Any
    start: int = 0
    end: int = 0
    option: str = ""            # a box's own answer
    extra: Any = None


@dataclass
class Blank:
    number: int
    kind: str                   # text | date | choice | rows | section
    label: str                  # what a person calls it
    options: List[str] = field(default_factory=list)
    columns: List[str] = field(default_factory=list)
    signature: bool = False
    many: bool = False          # several choices may be ticked
    before: str = ""            # the words right beside it, which its answer must not repeat
    behind: str = ""
    spots: List[Spot] = field(default_factory=list, repr=False)


@dataclass
class Template:
    blanks: List[Blank]
    text: str                   # the words, each blank shown as [[3]], or [[3: what it says now]]
    notes: List[str]            # "code", "pictures", "more": what was seen and left alone
    title: str = ""
    language: Optional[str] = None
    file: bytes = field(default=b"", repr=False)


class NotWord(ValueError):
    """The file is not a Word document that can be opened."""


# --- Reading XML ------------------------------------------------------------------------------

def _tag(el) -> str:
    return el.tag if isinstance(el.tag, str) else ""


def _is(el, name: str) -> bool:
    return _tag(el) == qn(name)


def _open(data: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as packed:
            if sum(i.file_size for i in packed.infolist()) > MOST_UNPACKED:
                raise NotWord("too large when unpacked")
        return Document(io.BytesIO(data))
    except NotWord:
        raise
    except Exception as exc:
        raise NotWord(str(exc)) from exc


def _roots(document) -> List[Any]:
    """The page, then each header and footer once."""
    out = [document.element.body]
    for rel in document.part.rels.values():
        if rel.reltype.endswith(("/header", "/footer")) and not rel.is_external:
            out.append(rel.target_part.element)
    return out


def _single(run) -> None:
    """One piece of content in a run, so that words can be cut out of it. Looks the same."""
    content = [c for c in run if not _is(c, "w:rPr")]
    if len(content) < 2:
        return
    look = run.find(qn("w:rPr"))
    after = run
    for child in content[1:]:
        other = OxmlElement("w:r")
        if look is not None:
            other.append(copy.deepcopy(look))
        other.append(child)
        after.addnext(other)
        after = other


def _words(el) -> str:
    """Everything a person reads in it."""
    out = []
    for node in el.iter():
        tag = _tag(node)
        if tag == qn("w:t"):
            out.append(node.text or "")
        elif tag in (qn("w:tab"), qn("w:br")) and _is(node.getparent(), "w:r"):
            out.append(" ")
        elif tag == qn("w:p") and out:
            out.append(" ")
    return " ".join("".join(out).split())


def _bare(el) -> bool:
    """Nothing in it at all: no words, picture, or control."""
    return not _words(el) and not any(_tag(n) in _SOMETHING for n in el.iter())


_SOMETHING = {qn("w:drawing"), qn("w:pict"), qn("w:object"), qn("w:sdt"), qn("w:fldChar"), qn("w:fldSimple"), qn("w:sym")}


@dataclass
class Piece:
    kind: str                   # text | control | field | tick
    el: Any                     # w:t, w:sdt, or a field's first run
    text: str
    extra: Any = None


class _Field:
    def __init__(self, run):
        self.runs, self.code, self.shown = [run], "", False
        self.form = run.find(".//" + qn("w:ffData"))
        self.depth = 1

    @property
    def blank(self) -> bool:
        return self.form is not None or bool(re.match(r"\s*MERGEFIELD\b", self.code, re.I))


def _pieces(p) -> List[Piece]:
    """A paragraph as its words and what stands between them, in order."""
    out: List[Piece] = []
    held: List[_Field] = []

    def run(r):
        for child in r:
            tag = _tag(child)
            if tag == qn("w:fldChar"):
                what = child.get(qn("w:fldCharType"))
                if what == "begin":
                    if held:
                        held[0].depth += 1
                        held[0].runs.append(r)
                    else:
                        held.append(_Field(r))
                        held[0].begun = len(out)
                elif held and what == "separate":
                    held[0].runs.append(r)
                    if held[0].depth == 1:
                        held[0].shown = True
                elif held and what == "end":
                    held[0].runs.append(r)
                    held[0].depth -= 1
                    if held[0].depth == 0:
                        found = held.pop()
                        if found.blank:
                            del out[found.begun:]
                            out.append(Piece("field", found.runs[0], HELD, found))
                continue
            if held and r not in held[0].runs:
                held[0].runs.append(r)
            if tag == qn("w:instrText"):
                if held:
                    held[0].code += child.text or ""
            elif held and not held[0].shown:
                continue
            elif tag == qn("w:t"):
                out.append(Piece("text", child, child.text or ""))
            elif tag in (qn("w:tab"), qn("w:br")):
                out.append(Piece("gap", child, "\t"))
            elif tag == qn("w:noBreakHyphen"):
                out.append(Piece("gap", child, "-"))
            elif tag == qn("w:sym") and (child.get(qn("w:char")) or "").upper() in _WINGDINGS_EMPTY \
                    and "wingdings" in (child.get(qn("w:font")) or "").lower():
                out.append(Piece("tick", child, HELD))

    def inside(parent):
        for child in parent:
            tag = _tag(child)
            if tag == qn("w:r"):
                run(child)
            elif tag == qn("w:sdt"):
                if _control(child):
                    out.append(Piece("control", child, HELD, _control(child)))
                elif child.find(qn("w:sdtContent")) is not None:
                    inside(child.find(qn("w:sdtContent")))
            elif tag == qn("w:fldSimple"):
                if re.match(r"\s*MERGEFIELD\b", child.get(qn("w:instr")) or "", re.I):
                    simple = _Field(child)
                    simple.code = child.get(qn("w:instr"))
                    out.append(Piece("field", child, HELD, simple))
                else:
                    inside(child)
            elif tag in (qn("w:hyperlink"), qn("w:ins"), qn("w:smartTag"), qn("w:moveTo")):
                inside(child)

    inside(p)
    return out


def _control(sdt) -> Optional[Dict[str, Any]]:
    """What a content control asks for, when nobody has answered it. None otherwise."""
    about, content = sdt.find(qn("w:sdtPr")), sdt.find(qn("w:sdtContent"))
    if about is None or content is None:
        return None
    if any(about.find(t) is not None for t in (qn("w:docPartObj"), qn("w:docPartList"), qn("w:picture"), qn("w:group"),
                                               W15 + "repeatingSection", W15 + "repeatingSectionItem")):
        return None
    named = next((about.find(qn(t)).get(qn("w:val")) for t in ("w:alias", "w:tag")
                  if about.find(qn(t)) is not None and about.find(qn(t)).get(qn("w:val"))), "")
    says = _words(content)
    tick = about.find(W14 + "checkbox")
    if tick is not None:
        on = tick.find(W14 + "checked")
        if on is not None and on.get(W14 + "val") in ("1", "true"):
            return {"kind": "ticked"}
        return {"kind": "tick", "name": named, "says": says}
    whole = MARK.fullmatch(says) if says else None
    if says and about.find(qn("w:showingPlcHdr")) is None and not whole:
        return None
    if content.find(".//" + qn("w:tbl")) is not None or content.find(".//" + qn("w:sdt")) is not None:
        return None
    listed = about.find(qn("w:dropDownList"))
    listed = listed if listed is not None else about.find(qn("w:comboBox"))
    options = []
    if listed is not None:
        options = [i.get(qn("w:displayText")) or i.get(qn("w:value")) or "" for i in listed.findall(qn("w:listItem")) if i.get(qn("w:value"))]
    kind = "choice" if options and _is(listed, "w:dropDownList") else "date" if about.find(qn("w:date")) is not None else "text"
    return {"kind": kind, "name": named, "says": says, "options": [o for o in options if o]}


# --- Finding ----------------------------------------------------------------------------------

def _clean(label: str, most: int = 90) -> str:
    """A label as a person would say it."""
    label = " ".join(label.replace(HELD, " ").replace("_", " ").split()).strip(" :：-–—*•·|,.;()")
    return label if len(label) <= most else label[:most].rsplit(" ", 1)[0] + "…"


def _levels(document) -> Dict[str, int]:
    """The template's heading styles by id, whatever language Word named them in."""
    out = {}
    for style in document.styles.element.findall(qn("w:style")):
        name = style.find(qn("w:name"))
        found = re.fullmatch(r"heading (\d)", (name.get(qn("w:val")) or "").lower()) if name is not None else None
        level = style.find(qn("w:pPr") + "/" + qn("w:outlineLvl"))
        if found:
            out[style.get(qn("w:styleId"))] = int(found[1])
        elif level is not None and int(level.get(qn("w:val")) or 9) < 9:
            out[style.get(qn("w:styleId"))] = int(level.get(qn("w:val"))) + 1
    return out


class _Finder:
    def __init__(self, document):
        self.levels = _levels(document)
        self.styles = {(x.find(qn("w:name")).get(qn("w:val")) or "").lower(): x.get(qn("w:styleId"))
                       for x in document.styles.element.findall(qn("w:style")) if x.find(qn("w:name")) is not None}
        self.blanks: List[Blank] = []
        self.by_key: Dict[str, Blank] = {}
        self.lines: List[str] = []
        self.notes: List[str] = []
        self.loose: Optional[Dict[str, Any]] = None         # tick boxes one under the other
        self.last_words = ""                                # the paragraph before, for a label
        for number, root in enumerate(_roots(document)):
            if number:
                self.lines.append("")
            self.blocks(root)
            self.close()

    def level(self, p) -> Optional[int]:
        """1 to 9 for a heading."""
        about = p.find(qn("w:pPr"))
        if about is None:
            return None
        own, style = about.find(qn("w:outlineLvl")), about.find(qn("w:pStyle"))
        if own is not None:
            level = int(own.get(qn("w:val")) or 9)
            return level + 1 if level < 9 else None
        return self.levels.get(style.get(qn("w:val"))) if style is not None else None

    # -- what was found

    def add(self, kind: str, label: str, spots: List[Spot], key: str = "", **more) -> Blank:
        key = key and f"{kind}:{' '.join(re.split(r'[^0-9a-zà-ɏЀ-ӿ一-鿿가-힣]+', key.lower())).strip()}"
        if key and key in self.by_key:
            self.by_key[key].spots += spots
            return self.by_key[key]
        blank = Blank(len(self.blanks) + 1, kind, _clean(label) or "?", spots=spots, **more)
        blank.signature = bool(_SIGN.search(label))
        self.blanks.append(blank)
        if key:
            self.by_key[key] = blank
        return blank

    def note(self, what: str) -> None:
        if what not in self.notes:
            self.notes.append(what)

    # -- blocks

    def blocks(self, parent) -> None:
        children = [c for c in self._flat(parent)]
        for i, child in enumerate(children):
            if _is(child, "w:tbl"):
                self.close()
                self.table(child)
            elif _is(child, "w:sdt"):
                self.close()
                self.block_control(child)
            else:
                self.paragraph(child, children[i + 1] if i + 1 < len(children) else None, parent, children[i + 1:])

    def _flat(self, parent) -> Iterator[Any]:
        for child in parent:
            if _is(child, "w:p") or _is(child, "w:tbl"):
                yield child
            elif _is(child, "w:sdt"):
                if _control(child):
                    yield child
                elif child.find(qn("w:sdtContent")) is not None:
                    yield from self._flat(child.find(qn("w:sdtContent")))
            elif _tag(child) in (qn("w:ins"), qn("w:customXml")):
                yield from self._flat(child)

    def block_control(self, sdt) -> None:
        asks = _control(sdt)
        if asks["kind"] in ("tick", "ticked"):
            self.lines.append(_words(sdt))
            return
        blank = self.from_control(sdt, asks, self.last_words)
        self.lines.append(f"[[{blank.number}{': ' + asks['says'] if asks['says'] else ''}]]")

    def from_control(self, sdt, asks, before: str) -> Blank:
        label = asks["name"] or _tail(before) or _inside(asks["says"])
        if _clean(before) and _SIGN.search(_tail(before)):
            label = _tail(before)
        return self.add(asks["kind"], label, [Spot("control", sdt)], key=asks["name"], options=asks["options"])

    def paragraph(self, p, after, parent, rest, cell: bool = False) -> List[Spot]:
        """Reads one paragraph. Gives back tick boxes for a table's row to group."""
        for run in list(p.iter(qn("w:r"))):
            _single(run)
        style = p.find(qn("w:pPr") + "/" + qn("w:pStyle"))
        if style is not None and re.match(r"(?i)(toc|verzeichnis|tm|tdc|indice)\d", style.get(qn("w:val")) or ""):
            return []
        pieces = _pieces(p)
        text = "".join(x.text for x in pieces)
        if CODE.search(text):
            self.note("code")
        shown: List[Tuple[int, int, str]] = []              # what the model sees in place of each
        ticks = self.ticks(pieces, text)
        if ticks and any(s.how == "ticked" for s in ticks):
            ticks = []                                      # somebody has answered it
        loose: List[Spot] = []
        if len(ticks) > 1 and not cell or len(ticks) > 1 and all(s.option for s in ticks):
            label = text[:ticks[0].start]
            if not _clean(label):
                label = self.last_words
            self.close()
            blank = self.choice(label, ticks)
            shown += [(s.start, s.end, f"[[{blank.number}]]" if s is ticks[0] else "☐") for s in ticks]
        elif len(ticks) == 1:
            loose = ticks
            if not cell:
                self.gather(ticks[0], p, text)
        else:
            if text.strip():
                self.close()

        at = 0
        for piece in pieces:
            here, at = at, at + len(piece.text)
            if piece.kind == "control" and piece.extra["kind"] not in ("tick", "ticked"):
                blank = self.from_control(piece.el, piece.extra, text[:here])
                says = piece.extra["says"]
                shown.append((here, at, f"[[{blank.number}{': ' + says if says else ''}]]"))
            elif piece.kind == "field" and not (piece.extra.form is not None and piece.extra.form.find(qn("w:checkBox")) is not None):
                blank = self.from_field(piece, text[:here])
                shown.append((here, at, f"[[{blank.number}: {blank.label}]]"))
        marks = [m for m in MARK.finditer(text) if not self.not_a_mark(m, text)]
        for m in marks:
            name = next((g for g in m.groupdict().values() if g), "")
            before, behind = text[:m.start()], text[m.end():]
            label = _inside(name) or self.around(before, behind)
            blank = self.add("date" if not name and re.search(r"[/.\-–]", m[0]) and "_" in m[0] or re.fullmatch(r"[Xx]{2}.[Xx]{2}.[Xx]+", m[0]) else "text",
                             label, [Spot("mark", p, m.start(), m.end())], key=name)
            if not blank.before and not blank.behind:
                blank.before, blank.behind = before[-40:], behind[:40]
            if not name and _SIGN.search(_tail(before) or behind[:40]):
                blank.signature = True
            shown.append((m.start(), m.end(), f"[[{blank.number}{': ' + name if name else ''}]]"))
        for start, end in self.lit(pieces, [(s, e) for s, e, _ in shown]):
            says = text[start:end]
            blank = self.add("text", says, [Spot("mark", p, start, end)], key=says)
            shown.append((start, end, f"[[{blank.number}: {says}]]"))

        level = None if cell else self.level(p)
        if not shown and not loose and not ticks:
            words = text.strip()
            if words and level and self.nothing_under(level, rest):
                blank = self.add("section", words, [Spot("under", p, extra=self.styles)])
                self.lines.append(f"{'#' * level} {words}\n[[{blank.number}]]")
                self.last_words = words
                self.boxes(p)
                return []
            if words[-1:] in (":", "：") and len(words.split()) <= 8 and len(words) <= 90 and self.nothing_after(after, cell):
                blank = self.add("date" if re.fullmatch(_DATE.pattern + r"\W*", words, re.I) else "text", words, [Spot("after", p)])
                shown.append((len(text), len(text), f" [[{blank.number}]]"))
        # A date beside a signature is the day somebody signed.
        numbers = [int(n) for _, _, s in shown for n in re.findall(r"^\s?\[\[(\d+)", s)]
        mine = [b for b in self.blanks if b.number in numbers]
        if any(b.signature for b in mine):
            for b in mine:
                b.signature = b.signature or b.kind == "date" or bool(_DATE.search(b.label))
        line, last = "", 0
        for start, end, says in sorted(shown):
            line += text[last:start] + says
            last = max(last, end)
        line = (line + text[last:]).replace(HELD, "☐").rstrip()
        if line.strip():
            self.lines.append(f"{'#' * level} {line.strip()}" if level else line.strip())
        if text.replace(HELD, "").strip() and not loose:
            self.last_words = text
        self.boxes(p)
        return loose

    def around(self, before: str, behind: str) -> str:
        """The label of a line to write on: what is before it, or after it, or above."""
        for other in MARK.finditer(before):
            before = " " * other.end() + before[other.end():]
        near = re.split(r"\t|\s{4,}", before.rstrip())[-1]
        if _clean(near):
            return _tail(near)
        under = re.match(r"\s*\(([^)]{2,80})\)", behind)
        if under:
            return under[1]
        return _tail(self.last_words) or _clean(re.split(r"_{2,}|\t", behind)[0], 60)

    def not_a_mark(self, m, text: str) -> bool:
        name = next((g for g in m.groupdict().values() if g), "")
        if name and _NOT_MARKS.match(name.strip()):
            return True
        if re.fullmatch(r"\.{5,}|…{2,}", m[0]) and re.match(r"\s*\d+\s*$", text[m.end():]):
            return True                                     # a contents page's dots
        return False

    def lit(self, pieces, taken) -> List[Tuple[int, int]]:
        """Highlighted words nothing else explains: the other way people mark what to replace."""
        out, at = [], 0
        for piece in pieces:
            here, at = at, at + len(piece.text)
            run = piece.el.getparent()
            colour = run.find(qn("w:rPr") + "/" + qn("w:highlight")) if piece.kind == "text" else None
            if colour is None or colour.get(qn("w:val")) in ("none", "white") or any(s < at and here < e for s, e in taken):
                continue
            if out and out[-1][1] == here:
                out[-1] = (out[-1][0], at)
            else:
                out.append((here, at))
        text = "".join(x.text for x in pieces)
        trimmed = [(s + len(text[s:e]) - len(text[s:e].lstrip()), e - len(text[s:e]) + len(text[s:e].rstrip())) for s, e in out]
        return [(s, e) for s, e in trimmed if e > s and re.search(r"\w", text[s:e])]

    def nothing_under(self, level: int, rest) -> bool:
        for other in rest:
            if _is(other, "w:p"):
                if _bare(other):
                    continue
                return bool(_words(other)) and (self.level(other) or 99) <= level
            return False
        return True

    def nothing_after(self, after, cell: bool) -> bool:
        if after is None:
            return True
        if not _is(after, "w:p"):
            return False
        words = _words(after)
        return not words and _bare(after) or words[-1:] in (":", "：") or bool(self.level(after)) or bool(MARK.search(words))

    def from_field(self, piece, before: str) -> Blank:
        found = piece.extra
        if found.form is None:
            name = re.match(r'\s*MERGEFIELD\s+("([^"]+)"|\S+)', found.code, re.I)
            name = (name[2] or name[1]) if name else ""
            return self.add("text", _inside(name), [Spot("field", piece.el, extra=found)], key=name)
        named = found.form.find(qn("w:name"))
        named = (named.get(qn("w:val")) or "") if named is not None else ""
        named = "" if re.fullmatch(r"(?i)(text|dropdown|texte|texto|kontroll)\w*?\d+", named) else named
        options = [e.get(qn("w:val")) for e in found.form.iter(qn("w:listEntry"))]
        kind = found.form.find(qn("w:textInput") + "/" + qn("w:type"))
        dated = kind is not None and kind.get(qn("w:val")) == "date"
        return self.add("choice" if options else "date" if dated else "text", self.around(before, "") or _inside(named),
                        [Spot("field", piece.el, extra=found)], options=options)

    # -- tick boxes

    def ticks(self, pieces, text: str) -> List[Spot]:
        found: List[Spot] = []
        at = 0
        for piece in pieces:
            here, at = at, at + len(piece.text)
            if piece.kind == "control" and piece.extra["kind"] in ("tick", "ticked"):
                found.append(Spot("box" if piece.extra["kind"] == "tick" else "ticked", piece.el, here, at))
            elif piece.kind == "tick":
                found.append(Spot("box", piece.el, here, at))
            elif piece.kind == "field" and piece.extra.form is not None and piece.extra.form.find(qn("w:checkBox")) is not None:
                on = piece.extra.form.find(qn("w:checkBox") + "/" + qn("w:checked"))
                found.append(Spot("ticked" if on is not None and on.get(qn("w:val")) != "0" else "box", piece.el, here, at, extra=piece.extra))
        if pieces:
            p = pieces[0].el
            while not _is(p, "w:p"):
                p = p.getparent()
            found += [Spot("box", p, m.start(), m.end(), extra="glyph") for m in BOX.finditer(text)]
            found += [Spot("ticked", p, m.start(), m.end()) for m in TICKED.finditer(text)]
        found.sort(key=lambda s: s.start)
        if not found:
            return []
        first = found[0].start
        trailing = bool(_clean(text[:first])) and not _clean(text[found[-1].end:]) and len(found) > 1
        for i, spot in enumerate(found):
            if trailing:                                    # Yes ☐  No ☐
                spot.option = _clean(text[found[i - 1].end if i else 0:spot.start])
            else:
                spot.option = _clean(text[spot.end:found[i + 1].start if i + 1 < len(found) else len(text)])
        if trailing and ":" in text[:first]:
            found[0].option = _clean(text[:first].rsplit(":", 1)[1])
        return found

    def choice(self, label: str, ticks: List[Spot], options: Optional[List[str]] = None, many: bool = False) -> Blank:
        options = options or [s.option for s in ticks]
        head = re.split(r":", label)[0] if ":" in label else label
        return self.add("choice", _tail(head) or " / ".join(o for o in options if o), ticks,
                        options=[o for o in options if o], many=many)

    def gather(self, spot: Spot, p, text: str) -> None:
        """Boxes one under the other are one question, asked by the line above them."""
        if self.loose is None:
            self.loose = {"label": self.last_words, "ticks": [], "line": len(self.lines)}
        self.loose["ticks"].append(spot)

    def close(self) -> None:
        if not self.loose:
            return
        found, self.loose = self.loose, None
        ticks = [s for s in found["ticks"] if s.option]
        if ticks:
            blank = self.choice(found["label"], ticks, many=len(ticks) > 1) if len(ticks) > 1 else \
                self.add("choice", ticks[0].option, ticks, options=["Yes"])
            if len(ticks) == 1:
                ticks[0].option = "Yes"
            self.lines.insert(found["line"], f"[[{blank.number}]]")

    # -- tables

    def table(self, tbl) -> None:
        rows = [self.cells(tr) for tr in tbl.iter(qn("w:tr")) if self.owner(tr) is tbl]
        if not rows:
            return
        above = self.last_words
        width = max((c["column"] + c["span"] for r in rows for c in r), default=0)
        words = [[_words(c["el"]) for c in r] for r in rows]
        # A header row names every column, and something under it is empty.
        header: Dict[int, str] = {}
        top = next((i for i, r in enumerate(words) if any(r)), 0)
        full = [c for c, w in zip(rows[top], words[top]) if w or c["span"] >= width]
        if len(rows) > top + 1 and len(rows[top]) > 1 and len(full) >= len(rows[top]) - 1 and not any(MARK.search(w) or w.endswith((":", "：")) for w in words[top]):
            header = {c["column"]: w for c, w in zip(rows[top], words[top])}
            if not all(w for w in words[top][1:]):
                header = {}
        i = 0
        while i < len(rows):
            row = rows[i]
            empty = [c for c in row if not c["merged"] and _bare(c["el"])]
            if header and i > top and len(empty) == len(row) and len(row) == len(rows[top]):
                last = i
                while last + 1 < len(rows) and len(rows[last + 1]) == len(row) and all(_bare(c["el"]) for c in rows[last + 1]):
                    last += 1
                if any(w for r in words[last + 1:] for w in r) and last == i and len(rows) - top > 3 and i > top + 1:
                    self.lines.append("|")                  # one empty row between full ones is a space
                    i += 1
                    continue
                columns = [_clean(w) or "?" for w in words[top]]
                blank = self.add("rows", above if _clean(above) else " / ".join(columns),
                                 [Spot("rows", [r[0]["el"].getparent() for r in rows[i:last + 1]])], columns=columns)
                if any(_SIGN.search(c) for c in columns):
                    blank.signature = True
                self.lines.append(f"[[{blank.number}: rows]]")
                i = last + 1
                continue
            self.row(row, words[i], header if i > top else {}, empty)
            i += 1
        self.last_words = ""

    @staticmethod
    def owner(el):
        while el is not None and not _is(el, "w:tbl"):
            el = el.getparent()
        return el

    def cells(self, tr) -> List[Dict[str, Any]]:
        out, column = [], 0
        for tc in tr.iter(qn("w:tc")):
            if self.owner(tc) is not self.owner(tr):
                continue
            about = tc.find(qn("w:tcPr"))
            span = about.find(qn("w:gridSpan")) if about is not None else None
            merge = about.find(qn("w:vMerge")) if about is not None else None
            span = int(span.get(qn("w:val")) or 1) if span is not None else 1
            out.append({"el": tc, "column": column, "span": span,
                        "merged": merge is not None and merge.get(qn("w:val")) != "restart"})
            column += span
        return out

    def row(self, row, words, header, empty) -> None:
        signed = False
        answers = [c for c in empty if _clean(header.get(c["column"], "")).lower().replace(" ", "-") in _ANSWERS]
        named = next((w for w in words if w), "")
        shown: Dict[int, str] = {}
        if len(answers) > 1 and named:
            blank = self.choice(named, [Spot("cell", c["el"], option=_clean(header[c["column"]]), extra="X") for c in answers])
            for c in answers:
                shown[c["column"]] = f"[[{blank.number}]]" if c is answers[0] else ""
        loose: List[Spot] = []
        started = len(self.blanks)
        texts = []
        for n, cell in enumerate(row):
            el = cell["el"]
            if cell["column"] in shown:
                texts.append(shown[cell["column"]])
                continue
            if cell in empty:
                left = words[n - 1] if n else ""
                head = header.get(cell["column"], "")
                left_is_label = bool(left) and len(left) <= 160 and not MARK.search(left) and not BOX.search(left)
                first = words[0] if n and words[0] and len(words[0]) <= 160 and not MARK.search(words[0]) else ""
                label = first if head and first and len(header) == 2 else f"{_clean(first)}, {_clean(head)}" if head and first else head if head and any(words) else left if left_is_label and not header else ""
                if not _clean(label):
                    texts.append("")
                    continue
                blank = self.add("date" if _DATE.search(head or left) else "text", label, [Spot("cell", el)])
                signed = signed or blank.signature
                texts.append(f"[[{blank.number}]]")
                continue
            before = len(self.lines)
            beside = n + 1 < len(row) and row[n + 1] in empty and not header
            self.last_words = ""
            children = list(self._flat(el))
            for i, child in enumerate(children):
                if _is(child, "w:tbl"):
                    self.table(child)
                elif _is(child, "w:sdt"):
                    self.last_words = self.last_words or (words[n - 1] if n else "") or header.get(cell["column"], "")
                    self.block_control(child)
                else:
                    after = children[i + 1] if i + 1 < len(children) else None
                    if not self.last_words and MARK.fullmatch(_words(child) or "-"):
                        self.last_words = (f"{_clean(words[0])}, {header[cell['column']]}" if header.get(cell["column"]) and n and words[0]
                                           else words[n - 1] if n else header.get(cell["column"], ""))
                    if beside and after is None and _words(child)[-1:] in (":", "："):
                        self.lines.append(_words(child))
                        continue
                    if not self.last_words and n and _words(child) == "":
                        self.last_words = words[n - 1]
                    loose += self.paragraph(child, after, el, children[i + 1:], cell=True)
            texts.append(" / ".join(x for x in self.lines[before:] if x).replace("\n", " "))
            del self.lines[before:]
        if loose:
            options = [s for s in loose if s.option]
            for s in loose:                                 # a box alone in its cell answers its heading
                if not s.option:
                    inside = next((c for c in row if any(x is s.at for x in c["el"].iter())), None)
                    s.option = _clean(header.get(inside["column"], "")) if inside else ""
                    options += [s] if s.option else []
            if len(options) > 1:
                blank = self.choice(next((w for w in words if _clean(BOX.sub("", w)) and not BOX.search(w)), "") or self.last_words, options)
                texts.append(f"[[{blank.number}: {' / '.join(blank.options)}]]")
            elif options:
                blank = self.add("choice", options[0].option, options, options=["Yes"])
                options[0].option = "Yes"
                texts.append(f"[[{blank.number}]]")
        mine = self.blanks[started:]
        if signed or any(b.signature for b in mine):
            for b in mine:
                b.signature = b.signature or b.kind == "date"
        self.lines.append("| " + " | ".join(texts) + " |")

    # -- text boxes and pictures

    def boxes(self, p) -> None:
        for choice in p.iter(MC + "AlternateContent"):
            held = [[x for x in part.iter(qn("w:txbxContent"))] for part in choice if _tag(part) in (MC + "Choice", MC + "Fallback")]
            if not any(held):
                continue
            first = len(self.blanks)
            for box in held[0]:
                self.blocks(box)
                self.close()
            # Word keeps the same box twice, for old and new versions: the copy is filled alike.
            again = _Copy(self)
            for box in [b for part in held[1:] for b in part]:
                again.blocks(box)
                again.close()
            mine = self.blanks[first:]
            if len(again.blanks) == len(mine):
                for blank, other in zip(mine, again.blanks):
                    blank.spots += other.spots
        for old in p.iter(qn("w:pict")):
            if not any(_tag(a) == MC + "AlternateContent" for a in old.iterancestors()):
                for box in old.iter(qn("w:txbxContent")):
                    self.blocks(box)
                    self.close()
        if any(s.find(qn("w:sdtPr") + "/" + qn("w:picture")) is not None for s in p.iter(qn("w:sdt"))):
            self.note("pictures")


class _Copy(_Finder):
    """Reads the second copy of a text box without adding to what was found."""

    def __init__(self, of: _Finder):
        self.levels, self.styles = of.levels, of.styles
        self.blanks, self.by_key, self.lines, self.notes = [], {}, [], []
        self.loose, self.last_words = None, ""


def _inside(name: str) -> str:
    """client_name, clientName and "Client name" are the same words."""
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name or "")
    return " ".join(re.sub(r"[_.\-]+", " ", name).split()) if " " not in name.strip() or "_" in name else name.strip()


def _tail(text: str) -> str:
    """The last few words before a blank."""
    text = " ".join((text or "").replace(HELD, " ").split())
    last = re.split(r"(?<=[.;!?。])\s+|_{2,}", text)[-1]
    words = last.split()
    return _clean(" ".join(words[-9:]))


def read(data: bytes) -> Template:
    """The blanks in a template, and its words around them."""
    document = _open(data)
    found = _Finder(document)
    blanks = found.blanks
    if len(blanks) > MOST_BLANKS:
        blanks = blanks[:MOST_BLANKS]
        found.note("more")
    return Template(blanks, re.sub(r"\n{3,}", "\n\n", "\n".join(found.lines)).strip(), found.notes,
                    title=(document.core_properties.title or "").strip())


# --- Filling ----------------------------------------------------------------------------------

def fill(data: bytes, values: Dict[int, Any], note: str = "") -> bytes:
    """The template with its blanks filled: text by number, or a list of rows for "rows".

    A blank without a value stays as it was, highlighted, so nobody misses it. A
    signature stays as it was. note goes in the file's own properties.
    """
    document = _open(data)
    marks: List[Tuple[Spot, Optional[str]]] = []
    later = []
    for blank in _Finder(document).blanks:
        if blank.signature or blank.number > MOST_BLANKS:
            continue
        value = values.get(blank.number)
        value = value if isinstance(value, list) else (str(value).strip() if value is not None else "")
        if blank.kind == "rows" and not isinstance(value, list):
            value = [[value]] if value else []
        elif blank.kind != "rows" and isinstance(value, list):
            value = "; ".join(str(c) for row in value for c in row)
        for spot in blank.spots:
            if blank.kind == "choice" and spot.how in ("box", "cell"):
                if chosen(spot.option, value, blank.options):
                    (marks if spot.extra == "glyph" else later).append((spot, True))
            elif blank.kind == "choice":                    # a list takes only what is on it
                later.append((spot, next((o for o in blank.options if chosen(o, value, blank.options)), "")))
            elif spot.how == "mark":
                marks.append((spot, plain(value) if isinstance(value, str) else ""))
            else:
                later.append((spot, value))
    # From the end of each paragraph, so what is before keeps its place.
    for spot, value in sorted(marks, key=lambda m: -m[0].start):
        if value is True:
            _tick_glyph(spot)
        else:
            _write_mark(spot, value)
    for spot, value in later:
        _WRITERS[spot.how](spot, value)
    if note:
        document.core_properties.comments = note[:255]
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def plain(value: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"\1", value).replace("`", "")


def beside(blank: Blank, value: str) -> str:
    """The answer without what the template already says there: "____ hours" wants 24, "$____" wants 95."""
    behind = [w for w in re.split(r"\s+", re.split(r"[.;\n\t]\s|\[|\{", blank.behind.strip())[0]) if w][:3]
    before = [w for w in blank.before.split()][-3:]
    words = value.split()
    for n in range(min(len(behind), len(words) - 1), 0, -1):
        if _same(" ".join(words[-n:])) == _same(" ".join(behind[:n])) and _same(" ".join(behind[:n])):
            words = words[:-n]
            break
    for n in range(min(len(before), len(words) - 1), 0, -1):
        if _same(" ".join(words[:n])) == _same(" ".join(before[-n:])) and _same(" ".join(before[-n:])):
            words = words[n:]
            break
    value = " ".join(words) if len(words) != len(value.split()) else value
    if blank.before.rstrip()[-1:] in tuple("$€£¥₦#") and value[:1] == blank.before.rstrip()[-1:]:
        value = value[1:].lstrip()
    if blank.behind.lstrip()[:1] in ("%", "°") and value[-1:] == blank.behind.lstrip()[:1]:
        value = value[:-1].rstrip()
    return value


def chosen(option: str, value: Any, options: List[str]) -> bool:
    """Whether an answer names this option."""
    if not isinstance(value, str) or not value or not option:
        return False
    said = [_same(v) for v in re.split(r"\s*[;\n]\s*", plain(value)) if v.strip()]
    return _same(option) in said


def _same(text: str) -> str:
    return re.sub(r"[^\w/]+", " ", text.lower()).strip()


def _cut(p, start: int, end: int) -> List[Any]:
    """The runs that hold exactly these letters of a paragraph, cut out of longer ones."""
    out, at = [], 0
    for piece in _pieces(p):
        here, at = at, at + len(piece.text)
        if at <= start or here >= end or piece.kind not in ("text", "gap"):
            continue
        run = piece.el.getparent()
        if piece.kind == "text":
            text, a, b = piece.text, max(0, start - here), min(len(piece.text), end - here)
            if b < len(text):
                other = copy.deepcopy(run)
                _set(other, text[b:])
                run.addnext(other)
            if a > 0:
                other = copy.deepcopy(run)
                _set(other, text[a:b])
                _set(run, text[:a])
                run.addnext(other)
                run = other
            else:
                _set(run, text[a:b])
        out.append(run)
    return out


def _set(run, text: str) -> None:
    """Put words in a run, a new line at each \\n."""
    for child in list(run):
        if not _is(child, "w:rPr"):
            run.remove(child)
    for n, line in enumerate(text.split("\n")):
        if n:
            run.append(OxmlElement("w:br"))
        t = OxmlElement("w:t")
        t.text = line
        t.set(XML_SPACE, "preserve")
        run.append(t)


def _look(run, make: bool = True):
    look = run.find(qn("w:rPr"))
    if look is None and make:
        look = OxmlElement("w:rPr")
        run.insert(0, look)
    return look


def _unmark(run) -> None:
    """Take off what said "replace me": the highlight, and Word's grey placeholder style."""
    look = _look(run, make=False)
    if look is None:
        return
    for name in ("w:highlight", "w:shd", "w:vanish"):
        for el in look.findall(qn(name)):
            look.remove(el)
    style = look.find(qn("w:rStyle"))
    if style is not None and re.search(r"(?i)placeholder|platzhalter|espacer|marcador|segnaposto|tijdelijke", style.get(qn("w:val")) or ""):
        look.remove(style)


# What may stand after a highlight in a run's settings: Word refuses the wrong order.
_AFTER = [qn(n) for n in ("w:u", "w:effect", "w:bdr", "w:shd", "w:fitText", "w:vertAlign", "w:rtl", "w:cs", "w:em", "w:lang",
                          "w:eastAsianLayout", "w:specVanish", "w:oMath")]


def _light(run) -> None:
    look = _look(run)
    for el in look.findall(qn("w:highlight")):
        look.remove(el)
    mark = OxmlElement("w:highlight")
    mark.set(qn("w:val"), "yellow")
    behind = next((el for el in look if _tag(el) in _AFTER), None)
    if behind is None:
        look.append(mark)
    else:
        behind.addprevious(mark)


def _write_mark(spot: Spot, value: str) -> None:
    runs = _cut(spot.at, spot.start, spot.end)
    if not runs:
        return
    if not value:
        for run in runs:
            _light(run)
        return
    for run in runs[1:]:
        run.getparent().remove(run)
    _set(runs[0], value)
    _unmark(runs[0])


def _tick_glyph(spot: Spot) -> None:
    runs = _cut(spot.at, spot.start, spot.end)
    text = "".join(t.text or "" for r in runs for t in r.iter(qn("w:t")))
    for run in runs[1:]:
        run.getparent().remove(run)
    if runs:
        _set(runs[0], "[x]" if text.startswith("[") else "☒")


def _tick(spot: Spot, on: Any) -> None:
    if _is(spot.at, "w:sdt"):
        about = spot.at.find(qn("w:sdtPr"))
        tick = about.find(W14 + "checkbox")
        state = tick.find(W14 + "checked")
        if state is None:
            state = tick.makeelement(W14 + "checked", {})
            tick.insert(0, state)
        state.set(W14 + "val", "1")
        shape = tick.find(W14 + "checkedState")
        code, font = (shape.get(W14 + "val"), shape.get(W14 + "font")) if shape is not None else ("2612", None)
        run = next(spot.at.find(qn("w:sdtContent")).iter(qn("w:r")), None)
        if run is not None:
            _set(run, chr(int(code or "2612", 16)))
            fonts = _look(run).find(qn("w:rFonts"))
            if font and fonts is not None:
                for name in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
                    fonts.set(qn(name), font)
    elif _is(spot.at, "w:sym"):
        spot.at.set(qn("w:char"), "F0FE")
        spot.at.set(qn("w:font"), "Wingdings")
    elif isinstance(spot.extra, _Field):
        box = spot.extra.form.find(qn("w:checkBox"))
        for old in box.findall(qn("w:checked")):
            box.remove(old)
        box.append(OxmlElement("w:checked"))


def _write_control(spot: Spot, value: str) -> None:
    about, content = spot.at.find(qn("w:sdtPr")), spot.at.find(qn("w:sdtContent"))
    if not value:
        for run in content.iter(qn("w:r")):
            _light(run)
        return
    for name in ("w:showingPlcHdr", "w:dataBinding"):       # Word would put the old words back
        for el in about.findall(qn(name)):
            about.remove(el)
    for el in about.findall(W15 + "dataBinding"):
        about.remove(el)
    runs = list(content.iter(qn("w:r")))
    if not runs:
        run = OxmlElement("w:r")
        inner = next(content.iter(qn("w:p")), None)
        (inner if inner is not None else content).append(run)
        runs = [run]
    for run in runs[1:]:
        run.getparent().remove(run)
    _set(runs[0], plain(value))
    _unmark(runs[0])
    for p in list(content.iter(qn("w:p")))[1:]:
        if _bare(p) and len(p.getparent().findall(qn("w:p"))) > 1:
            p.getparent().remove(p)


def _write_field(spot: Spot, value: str) -> None:
    found = spot.extra
    if _is(spot.at, "w:fldSimple"):
        runs = list(spot.at.iter(qn("w:r")))
        if not value:
            for run in runs:
                _light(run)
            return
        run = copy.deepcopy(runs[0]) if runs else OxmlElement("w:r")
        _set(run, plain(value))
        _unmark(run)
        spot.at.addprevious(run)
        spot.at.getparent().remove(spot.at)
        return
    shown, after = [], False
    for run in found.runs:
        char = run.find(qn("w:fldChar"))
        if char is not None:
            after = after or char.get(qn("w:fldCharType")) == "separate"
        elif after and run.find(qn("w:instrText")) is None:
            shown.append(run)
    if not value:
        for run in shown:
            _light(run)
        return
    listed = found.form.find(qn("w:ddList")) if found.form is not None else None
    if listed is not None:
        options = [e.get(qn("w:val")) for e in listed.findall(qn("w:listEntry"))]
        pick = next((i for i, o in enumerate(options) if _same(o) == _same(value)), None)
        if pick is not None:
            for old in listed.findall(qn("w:result")):
                listed.remove(old)
            result = OxmlElement("w:result")
            result.set(qn("w:val"), str(pick))
            listed.insert(0, result)
        return
    # The field becomes the words: a merge field left in place turns back when merged.
    run = copy.deepcopy(shown[0]) if shown else OxmlElement("w:r")
    _set(run, plain(value))
    _unmark(run)
    if found.form is None:
        found.runs[0].addprevious(run)
        for old in found.runs:
            old.getparent().remove(old)
    else:
        end = found.runs[-1]
        for old in shown:
            old.getparent().remove(old)
        end.addprevious(run)


def _paragraph_like(p):
    """An empty paragraph that looks like this one."""
    new = OxmlElement("w:p")
    about = p.find(qn("w:pPr"))
    if about is not None:
        about = copy.deepcopy(about)
        for name in ("w:sectPr", "w:rPr"):
            for el in about.findall(qn(name)):
                about.remove(el)
        new.append(about)
    return new


def _write_in(p, value: str, like=None) -> None:
    run = OxmlElement("w:r")
    look = like.find(qn("w:rPr")) if like is not None else None
    if look is None:
        look = p.find(qn("w:pPr") + "/" + qn("w:rPr"))      # what typing here would look like
    if look is not None:
        kept = OxmlElement("w:rPr")
        for el in look:
            if _tag(el) not in (qn("w:ins"), qn("w:del"), qn("w:highlight"), qn("w:vanish")):
                kept.append(copy.deepcopy(el))
        run.append(kept)
    _set(run, plain(value) if value else GAP)
    if not value:
        _light(run)
    p.append(run)


def _write_cell(spot: Spot, value: Any) -> None:
    if spot.extra == "X":
        value = "X"
    p = next(iter(spot.at.findall(qn("w:p"))), None)
    if p is None:
        p = OxmlElement("w:p")
        spot.at.append(p)
    _write_in(p, value)


def _write_after(spot: Spot, value: str) -> None:
    runs = [r for r in spot.at.iter(qn("w:r")) if r.find(qn("w:t")) is not None]
    space = OxmlElement("w:r")
    _set(space, " ")
    if not _words(spot.at).endswith(" ") and not (runs and (runs[-1].find(qn("w:t")).text or "").endswith((" ", "\t"))):
        spot.at.append(space)
    _write_in(spot.at, value, None)


_LIST = re.compile(r"^\s*(?:([-*•])|(\d+)[.)])\s+(.*)$")


def _write_under(spot: Spot, value: str) -> None:
    """Paragraphs and lists under a heading, in the template's own styles."""
    heading = spot.at
    empty = heading.getnext()
    empty = empty if empty is not None and _is(empty, "w:p") and _bare(empty) and empty.find(qn("w:pPr") + "/" + qn("w:sectPr")) is None else None
    styles = spot.extra
    last = heading
    for line in [x for x in (value or "").split("\n") if x.strip()] or [""]:
        found = _LIST.match(line)
        p = _paragraph_like(empty) if empty is not None else OxmlElement("w:p")
        if found:
            style = styles.get("list bullet" if found[1] else "list number")
            if style:
                about = p.find(qn("w:pPr"))
                if about is None:
                    about = OxmlElement("w:pPr")
                    p.insert(0, about)
                for old in about.findall(qn("w:pStyle")):
                    about.remove(old)
                named = OxmlElement("w:pStyle")
                named.set(qn("w:val"), style)
                about.insert(0, named)
                line = found[3]
            else:
                line = f"{'•' if found[1] else found[2] + '.'} {found[3]}"
        _write_in(p, line.strip())
        last.addnext(p)
        last = p
    if empty is not None:
        empty.getparent().remove(empty)


def _write_rows(spot: Spot, value: Any) -> None:
    rows = spot.at
    lines = value if isinstance(value, list) else []
    if not lines:
        for tc in rows[0].iter(qn("w:tc")):
            _write_cell(Spot("cell", tc), "")
        return
    blank = copy.deepcopy(rows[-1])
    while len(rows) < len(lines):
        new = copy.deepcopy(blank)
        rows[-1].addnext(new)
        rows.append(new)
    for tr, line in zip(rows, lines):
        for tc, said in zip(tr.iter(qn("w:tc")), line):
            if str(said or "").strip():
                _write_cell(Spot("cell", tc), str(said).strip())


_WRITERS = {"control": _write_control, "field": _write_field, "cell": _write_cell, "after": _write_after,
            "under": _write_under, "rows": _write_rows, "box": _tick}


# --- The draft: what a person checks and corrects -----------------------------------------------

_HEAD = re.compile(r"^\*\*(\d+)\.\s.*\*\*")


def entry(blank: Blank, value: Any, source: str = "") -> str:
    """One blank in the draft's text. `values` reads it back after a person has corrected it."""
    options = f" ({' / '.join(blank.options)})" if blank.options else ""
    if isinstance(value, list):
        line = lambda cells: "| " + " | ".join(str(c or "").replace("|", "/").replace("\n", " ") for c in cells) + " |"
        value = "\n".join([line(blank.columns), line(["---"] * len(blank.columns)), *map(line, value)]) if value else ""
    lines = [f"**{blank.number}. {blank.label.replace('*', '')}**{options}", "", value or GAP]
    return "\n".join(lines + (["", f"> {source}"] if source else [])) + "\n"


def values(content: str) -> Dict[int, Any]:
    """What the draft says for each blank now."""
    out: Dict[int, List[str]] = {}
    now: Optional[int] = None
    for line in (content or "").split("\n"):
        head = _HEAD.match(line.strip())
        if head:
            now = int(head[1])
            out[now] = []
        elif re.match(r"^#{1,6} ", line):
            now = None
        elif now is not None and not line.lstrip().startswith(">"):
            out[now].append(line.rstrip())
    done: Dict[int, Any] = {}
    for number, lines in out.items():
        said = "\n".join(lines).strip()
        if not re.sub(r"[_\s\\]", "", said):
            continue
        table = [x for x in lines if x.strip()]
        if len(table) > 1 and all(x.strip().startswith("|") for x in table) and re.fullmatch(r"[\s|:\-]+", table[1]):
            done[number] = [[c.strip() for c in x.strip().strip("|").split("|")] for x in table[2:]]
        else:
            done[number] = re.sub(r"\n{2,}", "\n", said).replace("\\_", "_")
    return done


def from_draft(template: bytes, content: str) -> bytes:
    """The Word file a draft stands for, as the draft reads now."""
    return fill(template, values(content), note="Filled in by Syntext from this workspace's documents. Check it before anyone relies on it.")
