"""A draft, as a file somebody can open: Word or PDF.

ONE PARSER, TWO RENDERERS

Markdown is read once into a list of blocks, and each format renders those
blocks its own way. The alternative was a second markdown parser inside the PDF
writer, and two parsers for one grammar drift: the day somebody teaches one of
them about nested lists, the other silently keeps flattening them, and nobody
finds out until a customer's SOP prints wrong.

WHAT IS SUPPORTED

The shapes the drafting prompt actually asks the model to produce: one H1 title,
H2/H3 sections, ordered and unordered lists with one level of nesting, pipe
tables, and bold/italic/code inline. Anything unrecognised becomes an ordinary
paragraph rather than being dropped, because losing a line of a document
somebody is about to hand to staff is worse than styling it plainly.

WHY THE PROVENANCE NOTE IS NOT OPTIONAL

Both formats leave the product. They get emailed, printed and pinned to a wall,
and that is exactly the moment everyone forgets a machine drafted it. The note
is written into the file itself, above the content, in both.
"""
import json
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from api.services import draft_files

# Markdown that means something here. Everything else is a paragraph.
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_UNORDERED = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_ORDERED = re.compile(r"^(\s*)\d+[.)]\s+(.*)$")
_TABLE_SEPARATOR = re.compile(r"^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$")
_RULE = re.compile(r"^\s*([-*_])\1{2,}\s*$")
# Bold before italic, so **x** is not read as *(*x*)*. Code last: its content is
# taken literally and must not be re-scanned for emphasis.
_INLINE = re.compile(r"(\*\*.+?\*\*|__.+?__|\*.+?\*|_.+?_|`.+?`)")

PROVENANCE = (
    "Written by SyntextAI from this workspace's documents, and edited by a "
    "person. Check it before anyone relies on it."
)


@dataclass
class Block:
    kind: str                                   # heading | list | table | paragraph | picture
    text: str = ""                              # a picture's: its name (draft_files.py)
    level: int = 0                              # heading only
    # (depth, ordered, text). Ordered is per ITEM, not per list, because an SOP
    # is normally a numbered procedure with unordered notes hanging off its
    # steps. Holding one flag for the whole block forced the parser to end the
    # list and start another at every switch, so the numbering restarted at 1
    # after every sub-item and a five-step procedure printed as 1, 1, 1, 1, 1.
    items: List[Tuple[int, bool, str]] = field(default_factory=list)
    rows: List[List[str]] = field(default_factory=list)          # table only


def _split_row(line: str) -> List[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse_markdown(content: str) -> List[Block]:
    """Markdown into blocks. Never raises: a document must always export."""
    lines = (content or "").split("\n")
    blocks: List[Block] = []
    table_rows: List[str] = []
    list_items: List[Tuple[int, bool, str]] = []
    i = 0

    def flush_table():
        nonlocal table_rows
        if not table_rows:
            return
        parsed = [_split_row(r) for r in table_rows]
        widths = {len(r) for r in parsed}
        if len(widths) == 1 and parsed and parsed[0] != [""]:
            blocks.append(Block(kind="table", rows=parsed))
        else:
            # Rows disagreeing about their column count is what a truncated
            # table looks like. Plain text beats an exception in the middle of
            # somebody's download.
            for r in table_rows:
                blocks.append(Block(kind="paragraph", text=r))
        table_rows = []

    def flush_list():
        nonlocal list_items
        if list_items:
            blocks.append(Block(kind="list", items=list_items))
            list_items = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # A table needs two lines to recognise: a pipe row is only a table once
        # the next line is the separator, otherwise it is prose with a pipe in it.
        if stripped.startswith("|") and not table_rows:
            if i + 1 < len(lines) and _TABLE_SEPARATOR.match(lines[i + 1]):
                flush_list()
                table_rows.append(stripped)
                i += 2                      # header consumed, separator skipped
                continue
        elif table_rows:
            if stripped.startswith("|"):
                table_rows.append(stripped)
                i += 1
                continue
            flush_table()

        if not stripped:
            # A blank line does not necessarily end a list. Markdown allows a
            # loose list, where items are separated by blank lines, and ending
            # the list here would restart the numbering at the next item. Only
            # a blank line followed by something that is not a list item ends
            # one.
            if list_items:
                nxt = next((l for l in lines[i + 1:] if l.strip()), "")
                if not (_ORDERED.match(nxt) or _UNORDERED.match(nxt)):
                    flush_list()
            i += 1
            continue

        if _RULE.match(stripped):
            # A rule usually precedes the provenance footer the app appends to
            # an approved copy, and that note is already at the top of the file.
            flush_list()
            i += 1
            continue

        shown = draft_files.LINE.match(stripped)
        if shown:                       # a video or a download has no place on paper
            flush_list()
            if shown[2] == "picture":
                blocks.append(Block(kind="picture", text=shown[3]))
            i += 1
            continue

        heading = _HEADING.match(stripped)
        if heading:
            flush_list()
            blocks.append(Block(
                kind="heading",
                level=min(len(heading.group(1)), 4),
                text=heading.group(2).strip(),
            ))
            i += 1
            continue

        ordered = _ORDERED.match(line)
        unordered = _UNORDERED.match(line)
        if ordered or unordered:
            match = ordered or unordered
            # No flush on a switch between numbered and bulleted. Numbered steps
            # with bulleted notes underneath are one list, and splitting them
            # is what made every step number 1.
            depth = min(len(match.group(1).expandtabs(4)) // 2, 2)
            list_items.append((depth, bool(ordered), match.group(2).strip()))
            i += 1
            continue

        flush_list()
        blocks.append(Block(kind="paragraph", text=stripped))
        i += 1

    flush_list()
    flush_table()
    return blocks


def drop_duplicate_title(blocks: List[Block], title: str) -> List[Block]:
    """Remove an opening H1 that just repeats the document's name.

    A draft normally takes its title from its own first heading, so rendering
    both prints the name twice: once as the file's title and again directly
    underneath it.
    """
    wanted = (title or "").strip()
    if not wanted or not blocks:
        return blocks
    first = blocks[0]
    if first.kind == "heading" and first.level == 1 and first.text.strip() == wanted:
        return blocks[1:]
    return blocks


def source_names(sources: Optional[List[Dict[str, Any]]], limit: int = 10) -> List[str]:
    """One name per document, not one per retrieved page.

    A twelve-page manual contributing eight passages is one source to a reader.
    """
    names: List[str] = []
    for s in (sources or []):
        name = s.get("file_name")
        if name and name not in names:
            names.append(name)
    return names[:limit]


def _runs(text: str) -> List[Tuple[str, str]]:
    """(style, text) pieces of one line. Style is "", "bold", "italic" or "code"."""
    out: List[Tuple[str, str]] = []
    for part in _INLINE.split(text or ""):
        if not part:
            continue
        if len(part) > 4 and part[:2] == part[-2:] and part[:2] in ("**", "__"):
            out.append(("bold", part[2:-2]))
        elif len(part) > 2 and part[0] == part[-1] and part[0] in "*_`":
            out.append(("code" if part[0] == "`" else "italic", part[1:-1]))
        else:
            out.append(("", part))
    return out


# --- Word ---------------------------------------------------------------------

def _add_runs(paragraph, text: str) -> None:
    """Write text into a docx paragraph, honouring bold, italic and inline code."""
    for style, piece in _runs(text):
        run = paragraph.add_run(piece)
        if style == "code":
            run.font.name = "Consolas"
        elif style:
            setattr(run, style, True)


def markdown_to_docx(
    content: str,
    *,
    title: str = "",
    sources: Optional[List[Dict[str, Any]]] = None,
    pictures: Optional[Dict[str, bytes]] = None,
) -> bytes:
    """One draft as .docx bytes."""
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor

    document = Document()

    if title:
        document.add_heading(title, level=0)

    def _note(text: str) -> None:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(text)
        run.italic = True
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    _note(PROVENANCE)
    names = source_names(sources)
    if names:
        _note("Drawn from: " + ", ".join(names) + ".")

    for block in drop_duplicate_title(parse_markdown(content), title):
        if block.kind == "heading":
            document.add_heading(block.text, level=block.level)
        elif block.kind == "list":
            for depth, ordered, text in block.items:
                style = "List Number" if ordered else "List Bullet"
                if depth:
                    style = f"{style} {depth + 1}"
                try:
                    paragraph = document.add_paragraph(style=style)
                except KeyError:
                    # A style this template does not carry. Plain paragraph
                    # rather than a failed download.
                    paragraph = document.add_paragraph()
                _add_runs(paragraph, text)
        elif block.kind == "table":
            table = document.add_table(rows=len(block.rows), cols=len(block.rows[0]))
            table.style = "Table Grid"
            for r, row in enumerate(block.rows):
                for c, cell_text in enumerate(row):
                    cell = table.cell(r, c)
                    cell.text = ""
                    paragraph = cell.paragraphs[0]
                    _add_runs(paragraph, cell_text)
                    if r == 0:
                        for run in paragraph.runs:
                            run.bold = True
        elif block.kind == "picture":
            png = (pictures or {}).get(block.text)
            if png:
                shape = document.add_picture(BytesIO(png))
                fit = min(Inches(6) / shape.width, Inches(7.5) / shape.height, 1.0)
                shape.width, shape.height = int(shape.width * fit), int(shape.height * fit)
        else:
            _add_runs(document.add_paragraph(), block.text)

    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


# --- PDF ----------------------------------------------------------------------

def _nested(items: List[Tuple[int, bool, str]]) -> List[Dict[str, Any]]:
    """The flat items as lists inside lists: [{"ordered", "items": [{"runs", "lists"}]}].

    A bulleted note under a numbered step belongs to that step, which is what
    lets the numbering carry on after it.
    """
    top: List[Dict[str, Any]] = []
    open_levels = [top]
    for depth, ordered, text in items:
        depth = min(depth, len(open_levels) - 1)
        del open_levels[depth + 1:]
        lists = open_levels[depth]
        if not lists or lists[-1]["ordered"] != ordered:
            lists.append({"ordered": ordered, "items": []})
        item: Dict[str, Any] = {"runs": _runs(text), "lists": []}
        lists[-1]["items"].append(item)
        open_levels.append(item["lists"])
    return top


def _cell(value: str) -> Dict[str, Any]:
    # "45 Nm" alone in a cell of an Arabic table would print as "Nm 45".
    ltr = not any(unicodedata.bidirectional(ch) in ("R", "AL") for ch in value)
    return {"runs": _runs(value), "ltr": ltr}


# The page, in Typst. The draft reaches it as JSON and every piece of text is
# placed as a string, never read as Typst, so no character a person or a model
# writes can change the layout or break the file.
#
# Fonts: the image carries Noto (most scripts), Droid Sans Fallback (Chinese and
# Japanese; Debian's has no Korean) and Nanum (Korean). On a Mac or Windows,
# Typst finds the system's own.
_PDF_PAGE = r"""
#let doc = json(bytes(sys.inputs.doc))
#set document(title: doc.title)
#set page(paper: "us-letter", margin: 1in, numbering: "1")
#set text(size: 10.5pt, lang: doc.lang, font: (
  "Noto Sans", "Noto Sans Arabic", "Noto Sans Devanagari", "Noto Sans Thai",
  "Noto Sans Hebrew", "Droid Sans Fallback", "NanumGothic",
  "Arial", "Arial Unicode MS", "Segoe UI", "Nirmala UI", "Leelawadee UI", "Microsoft YaHei", "Malgun Gothic", "Yu Gothic",
  "PingFang SC", "Hiragino Sans", "Apple SD Gothic Neo", "DejaVu Sans"))
#set par(leading: 0.65em, spacing: 0.9em)
#set heading(numbering: none)
#show heading: set block(above: 1.3em, below: 0.6em)
#show heading.where(level: 1): set text(size: 19pt)
#show heading.where(level: 2): set text(size: 14pt)
#show heading.where(level: 3): set text(size: 12pt)
#show table.cell.where(y: 0): strong

#let runs(rs) = rs.map(r => {
  if r.at(0) == "bold" { strong(r.at(1)) }
  else if r.at(0) == "italic" { emph(r.at(1)) }
  else if r.at(0) == "code" { raw(r.at(1)) }
  else { text(r.at(1)) }
}).join()

#let lists(ls) = for l in ls {
  let made = l.items.map(i => { runs(i.runs); lists(i.lists) })
  if l.ordered { enum(..made) } else { list(..made) }
}

#if doc.title != "" { heading(level: 1, doc.title) }
#for note in doc.notes {
  // Always English, so left to right even in an Arabic document.
  align(left, text(size: 8.5pt, fill: rgb("#666666"), lang: "en", dir: ltr, emph(note)))
}
#for b in doc.blocks {
  if b.kind == "heading" { heading(level: b.level, runs(b.runs)) }
  else if b.kind == "list" { lists(b.lists) }
  else if b.kind == "table" {
    table(columns: b.columns, stroke: 0.5pt + rgb("#999999"), inset: 5pt, align: start,
      ..b.cells.map(c => if c.ltr { text(dir: ltr, runs(c.runs)) } else { runs(c.runs) }))
  }
  else if b.kind == "picture" { block(image(b.file, width: 100%, height: 7.5in, fit: "contain")) }
  else { par(runs(b.runs)) }
}
"""


def markdown_to_pdf(
    content: str,
    *,
    title: str = "",
    sources: Optional[List[Dict[str, Any]]] = None,
    pictures: Optional[Dict[str, bytes]] = None,
) -> bytes:
    """One draft as PDF bytes: US Letter, one inch margins, numbered pages."""
    import typst

    from api.language.languages import detect_language

    names = source_names(sources)
    blocks: List[Dict[str, Any]] = []
    for block in drop_duplicate_title(parse_markdown(content), title):
        if block.kind == "heading":
            # The title is the level 1 heading, so the body starts at 2.
            blocks.append({"kind": "heading", "level": min(block.level + 1, 6), "runs": _runs(block.text)})
        elif block.kind == "list":
            blocks.append({"kind": "list", "lists": _nested(block.items)})
        elif block.kind == "table":
            width = max((len(row) for row in block.rows), default=0)
            if width:
                blocks.append({"kind": "table", "columns": width, "cells": [
                    _cell(row[i] if i < len(row) else "") for row in block.rows for i in range(width)]})
        elif block.kind == "picture":
            if block.text in (pictures or {}):
                blocks.append({"kind": "picture", "file": f"/{block.text}.png"})
        else:
            blocks.append({"kind": "paragraph", "runs": _runs(block.text)})
    doc = {
        "title": title or "", "blocks": blocks,
        # Sets hyphens and quotes, and right to left for Arabic and its relatives.
        "lang": detect_language(content) or "en",
        "notes": [PROVENANCE] + ([f"Drawn from: {', '.join(names)}."] if names else []),
    }
    fonts = os.getenv("SYNTEXT_FONTS")      # api/desktop.py, where they come with Syntext
    with tempfile.TemporaryDirectory() as folder:       # the only place the page may read from
        for name, png in (pictures or {}).items():
            Path(folder, f"{name}.png").write_bytes(png)
        return typst.compile(_PDF_PAGE.encode("utf-8"), root=folder, font_paths=[fonts] if fonts else [],
                             sys_inputs={"doc": json.dumps(doc, ensure_ascii=False)})


def safe_filename(title: str, extension: str = "docx") -> str:
    """A filename a browser and a filesystem will both accept.

    The title is customer text and reaches a Content-Disposition header, where a
    quote or a newline would let it break out of the header value.
    """
    cleaned = re.sub(r"[^\w\s.-]", "", (title or "").strip(), flags=re.UNICODE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().strip(".")
    if not cleaned:
        cleaned = "document"
    if len(cleaned) > 80:
        cleaned = cleaned[:80].rsplit(" ", 1)[0] or cleaned[:80]
    return f"{cleaned}.{extension}"
