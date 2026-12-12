"""Summarize a document with TF-IDF: a built-in tool that uses no AI model.

Approved by Osas, 2026-12-12 (step 7): "we won't use an AI model to summarize,
we will use tf-idf". The summary is the document's own sentences, in its own
language, each with the page or time it is on, so there is nothing to make up
and nothing to pay for. The homepage demo (api/demo.py) shows the same thing.

How a sentence is chosen:
    words      every word is weighed by how much this document uses it and how
               few of its sentences do (tf x idf). Words in too many sentences
               ("the", "de", "und") carry nothing, in any language, so no list
               of common words is needed.
    sentences  each is compared with the document as a whole. The closest win,
               and each one picked lowers the score of sentences like it.
    order      shown in the order the document says them.

Chinese, Japanese and Thai put no spaces between words, so pairs of characters
stand in for words there.

A spreadsheet has no sentences. overview() shows its sheets, columns, row
count and first rows instead.

Tried and left out (2026-12-12): a list of keywords beside the sentences. Good
in English; in German, French and Italian it was mostly "nach, wenn, eines".
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Dict, List, Sequence, Tuple

from fastapi import HTTPException, status

from api import addon

SENTENCES = 5
# A 400-page manual has tens of thousands of sentences and comparing them all
# is wasted work; the cut takes them evenly from the whole document.
MAX_SENTENCES_READ = 6000

_UNSPACED = re.compile(r"[฀-๿぀-ヿ㐀-䶿一-鿿]")
_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")
_END = ".!?。！？।؟"
# A space after the mark, or none after a Chinese or Japanese one.
_SPLIT = re.compile(r"(?<=[.!?।؟])[\"'”’»)]*\s+|(?<=[。！？])")
# Where a full stop ends a short form, not a sentence: "Dr.", "No.", "z.B.", "J."
_SHORT_FORM = re.compile(
    r"(?:\b(?:[A-Za-zÀ-ɏЀ-ӿ]|dr|mr|mrs|ms|prof|st|no|nr|vs|etc|inc|ltd|co|corp|fig|figs|sec|art|pub|rev|reg|ref|ch|vol|eq|par|abs|p|pp|"
    r"approx|e\.g|i\.e|z\.b|bzw|ca|sra?|sres|ee\.uu|u\.s|nº)|\b\d{1,2})\.$", re.IGNORECASE)


def _plain(markdown: str) -> List[str]:
    """The page's paragraphs and list items as plain lines: no tables,
    headings, images or links."""
    blocks: List[str] = []
    current: List[str] = []

    def close() -> None:
        if current:
            blocks.append(" ".join(current))
            current.clear()

    for raw in (markdown or "").split("\n"):
        line = raw.strip()
        if not line or line.startswith(("|", "#", "```", "<!--", "![")) or line.lower().startswith("source: http"):
            close()
            continue
        item = re.match(r"(?:[-*+•●▪·]|\(?\d{1,3}[.)]|\(?[a-z][.)])\s+(.*)", line)
        if item:
            close()
            line = item.group(1)
        # A heading the reader put right above its text: a short first line with
        # no end to it, then a line that starts afresh.
        if len(current) == 1 and len(current[0]) <= 60 and current[0][-1:] not in ".,;:!?-" and line[:1].isupper() \
                and len(line) > len(current[0]):
            close()
        current.append(line)
    close()
    out = []
    for block in blocks:
        block = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", block)
        block = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", block)
        block = re.sub(r"<sup>[^<]*</sup>|</?[a-z][a-z0-9]*[^<>]*>", "", block)
        block = re.sub(r"\\([\[\]()*_.#-])", r"\1", block)
        block = re.sub(r"[*_`]{1,3}", "", block)
        block = block.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
        out.append(re.sub(r"\s+", " ", block).strip())
    return [b for b in out if b]


_HAN = r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\u3001\u3002\uff0c\uff1b\uff1a\uff08\uff09"
_GAP_IN_UNSPACED = re.compile(f"(?<=[{_HAN}])\\s+(?=[{_HAN}])")
_BROKEN_WORD = re.compile(r"([^\W\d_]{2,})- ([^\W\d_]{2,})")
_LEADING_NUMBER = re.compile(r"^(?:\(\d{1,3}\)|\d{1,2}(?:\.\d{1,2})+\.?|\d{1,2}[.)])\s+(?=\S)")


def _mend(blocks: List[Tuple[Any, str]]) -> List[Tuple[Any, str]]:
    """Undo what a printed page did to the words: "supple- mental" at a line
    end, a line break inside a Chinese sentence. A broken word is joined only
    the way the document itself spells it elsewhere, or left as it is."""
    vocabulary = {w.casefold() for _, b in blocks for w in _WORD.findall(b)}

    def join(match: "re.Match") -> str:
        first, second = match.groups()
        for spelled in (first + second, f"{first}-{second}"):
            if spelled.casefold() in vocabulary:
                return spelled
        return match.group(0)
    return [(page, _GAP_IN_UNSPACED.sub("", _BROKEN_WORD.sub(join, re.sub(r"\u00ad\s*", "", b))))
            for page, b in blocks]


def _sentences(block: str) -> List[str]:
    out: List[str] = []
    for piece in (p.strip() for p in _SPLIT.split(block) if p and p.strip()):
        if out and _SHORT_FORM.search(out[-1]):
            out[-1] = f"{out[-1]} {piece}"
        else:
            out.append(piece)
    return out


def _words(sentence: str) -> List[str]:
    words: List[str] = []
    for word in _WORD.findall(sentence):
        if _UNSPACED.search(word):
            words.extend(word[i:i + 2] for i in range(len(word) - 1))
        elif len(word) > 1:
            words.append(word.casefold())
    return words


def _readable(sentence: str) -> bool:
    """A whole sentence a person would quote: not a caption, a contents line,
    a run of codes or an address."""
    unspaced = len(_UNSPACED.findall(sentence)) > len(sentence) * 0.3
    low, high = (14, 140) if unspaced else (45, 340)
    if not low <= len(sentence) <= high or sentence[-1] not in _END + "\"'”’»)":
        return False
    # Text read out of a form, a chart or a wiring diagram.
    if re.search(r"[\u2610-\u2612\u2751\u274f\u25a0\u25a1\uf000-\uf0ff]|^\W*Page \d|-{3,}|_{3,}", sentence):
        return False
    # A web page's footnote: "↑ Oral Health Topics ... Archived 2006-08-13 at the Wayback Machine".
    if sentence[0] in "↑^" or re.search(r"Wayback Machine|\bdoi:|\bISBN\b|\bPMID\b", sentence):
        return False
    tokens = sentence.split()
    if not unspaced:
        if sum(not any(ch.isalpha() for ch in t) for t in tokens) > len(tokens) * 0.22:
            return False
        if sum(len(t) > 1 and t.isupper() for t in tokens) > max(3, len(tokens) * 0.2):
            return False
        if re.search(r"\b(\w+)(?: \W?\1\b){2,}|\b(?:Yes|No) (?:Yes|No)\b", sentence):
            return False
    letters = sum(ch.isalpha() for ch in sentence)
    if letters < len(sentence) * (0.6 if unspaced else 0.65):
        return False
    if re.search(r"\.{4,}|…{2,}|(?:\. ){4,}|https?://|www\.|©|\(c\) ?\d{4}|@\w+\.\w", sentence):
        return False
    # Starts mid-sentence: the first half is on another page or in a table.
    first = next((ch for ch in sentence if ch.isalpha()), "")
    return unspaced or not first.islower()


def summarize(pages: Sequence[Dict[str, Any]], *, sentences: int = SENTENCES) -> Dict[str, Any]:
    """{"sentences": [{"text", "page"}], "read": how many there were}.

    pages: [{"page": 1, "text": "..."}], as addon.documents.pages returns them.
    No sentences when the document has too little prose to choose from.
    """
    blocks = _mend([(page.get("page"), b) for page in pages for b in _plain(page.get("text") or "")])
    found = [(page, _LEADING_NUMBER.sub("", s)) for page, b in blocks for s in _sentences(b)]
    seen = Counter(s.casefold() for _, s in found)
    # A line on several pages is a header, a footer or a warning box.
    found = [(page, s) for page, s in found if seen[s.casefold()] == 1]
    if len(found) > MAX_SENTENCES_READ:
        step = len(found) / MAX_SENTENCES_READ
        found = [found[int(i * step)] for i in range(MAX_SENTENCES_READ)]
    if not found:
        return {"sentences": [], "read": 0}

    words = [_words(s) for _, s in found]
    in_sentences = Counter(w for ws in words for w in set(ws))
    uses = Counter(w for ws in words for w in ws)
    total = len(found)
    # Above this share of the sentences a word says nothing about the document.
    # Small documents need room: in ten sentences the subject is in half.
    common = 0.5 if total < 12 else 0.25 if total < 60 else 0.12
    weight = {w: (1 + math.log(uses[w])) * math.log(1 + total / n)
              for w, n in in_sentences.items() if n <= max(1, total * common)}
    # What the document is about: the words it returns to. A word used once
    # describes a sentence, not the document.
    centre = {w: v * uses[w] for w, v in weight.items() if uses[w] > 1} or dict(weight)
    size = math.sqrt(sum(v * v for v in centre.values())) or 1.0

    candidates = []
    for i, ((page, sentence), ws) in enumerate(zip(found, words)):
        if not _readable(sentence):
            continue
        vector = {w: weight[w] for w in set(ws) if w in weight}
        length = math.sqrt(sum(v * v for v in vector.values()))
        if len(vector) < 4 or not length:
            continue
        closeness = sum(v * centre.get(w, 0.0) for w, v in vector.items()) / (length * size)
        # A document says what it is at the start more often than anywhere else.
        opening = 1.5 if i < max(4, total * 0.03) else 1.0
        candidates.append((closeness * opening, i, page, sentence, vector, length))

    picked: List[tuple] = []
    while candidates and len(picked) < sentences:
        def worth(c):
            alike = max((sum(v * p[4].get(w, 0.0) for w, v in c[4].items()) / (c[5] * p[5]) for p in picked),
                        default=0.0)
            return c[0] * (1 - alike)
        best = max(candidates, key=worth)
        if best[0] <= 0:
            break
        picked.append(best)
        candidates.remove(best)
    picked.sort(key=lambda c: c[1])

    return {"sentences": [{"text": c[3], "page": c[2]} for c in picked], "read": total}


def overview(tables: Sequence[Dict[str, Any]], *, rows: int = 5, columns: int = 12) -> List[Dict[str, Any]]:
    """What is in a spreadsheet: each sheet's columns, row count and first rows."""
    return [{"name": t["name"], "headers": list(t["headers"])[:columns], "columns": len(t["headers"]),
             "row_count": len(t["rows"]), "rows": [list(r)[:columns] for r in t["rows"][:rows]]}
            for t in tables if t["rows"]][:10]


SPREADSHEETS = (".xlsx", ".csv")

FORM = {
    "type": "object",
    "properties": {
        "document": {"type": "integer", "format": "document", "title": "Document"},
        "sentences": {"type": "integer", "title": "How many sentences", "minimum": 3, "maximum": 15,
                      "default": SENTENCES},
    },
    "required": ["document"],
}

TRANSLATIONS = {
    "de": {
        "title": "Dokument zusammenfassen",
        "description": "Die wichtigsten Sätze eines Dokuments, jeder mit seiner Seite. Ohne KI-Modell.",
        "fields": {
            "document": {"title": "Dokument"},
            "sentences": {"title": "Wie viele Sätze"},
        },
    },
    "es": {
        "title": "Resumir un documento",
        "description": "Las frases clave de un documento, cada una con su página. Sin modelo de IA.",
        "fields": {
            "document": {"title": "Documento"},
            "sentences": {"title": "Cuántas frases"},
        },
    },
    "fr": {
        "title": "Résumer un document",
        "description": "Les phrases clés d’un document, chacune avec sa page. Sans modèle d’IA.",
        "fields": {
            "document": {"title": "Document"},
            "sentences": {"title": "Combien de phrases"},
        },
    },
    "it": {
        "title": "Riassumi un documento",
        "description": "Le frasi chiave di un documento, ognuna con la sua pagina. Senza modello di IA.",
        "fields": {
            "document": {"title": "Documento"},
            "sentences": {"title": "Quante frasi"},
        },
    },
    "ko": {
        "title": "문서 요약",
        "description": "문서의 핵심 문장을 쪽 번호와 함께 골라 줍니다. AI 모델을 사용하지 않습니다.",
        "fields": {
            "document": {"title": "문서"},
            "sentences": {"title": "문장 수"},
        },
    },
    "nl": {
        "title": "Document samenvatten",
        "description": "De kernzinnen van een document, elk met de pagina. Zonder AI-model.",
        "fields": {
            "document": {"title": "Document"},
            "sentences": {"title": "Hoeveel zinnen"},
        },
    },
    "pt": {
        "title": "Resumir um documento",
        "description": "As frases principais de um documento, cada uma com a página. Sem modelo de IA.",
        "fields": {
            "document": {"title": "Documento"},
            "sentences": {"title": "Quantas frases"},
        },
    },
    "ru": {
        "title": "Краткое содержание документа",
        "description": "Главные предложения документа с указанием страниц. Без модели ИИ.",
        "fields": {
            "document": {"title": "Документ"},
            "sentences": {"title": "Сколько предложений"},
        },
    },
    "vi": {
        "title": "Tóm tắt tài liệu",
        "description": "Các câu chính của tài liệu, mỗi câu kèm số trang. Không dùng mô hình AI.",
        "fields": {
            "document": {"title": "Tài liệu"},
            "sentences": {"title": "Số câu"},
        },
    },
    "zh": {
        "title": "文档摘要",
        "description": "挑出文档中的关键句子，并注明页码。不使用 AI 模型。",
        "fields": {
            "document": {"title": "文档"},
            "sentences": {"title": "句子数量"},
        },
    },
}


@addon.tool("syntext", "summarize", title="Summarize a document",
            description="Picks the key sentences from a document, each with its page. Uses no AI model.",
            form=FORM, needs=addon.READ, produces="text", uses_model=False, translations=TRANSLATIONS)
async def summarize_document(job: addon.Job, inputs: Dict) -> None:
    await job.progress(1, 2, "Reading the document")
    document = await addon.documents.get(job, inputs["document"])
    if (document["name"] or "").lower().endswith(SPREADSHEETS):
        sheets = overview(await addon.documents.table(job, document["id"]))
        if not sheets:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail=f"{document['name']} has no rows to show.")
        await addon.results.save_text(job, title=document["name"], tables=sheets)
        return
    pages = await addon.documents.pages(job, document["id"])
    if not pages:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"{document['name']} has not been read yet. Try again when it is ready.")
    await job.progress(2, 2, "Choosing the key sentences")
    found = summarize(pages, sentences=int(inputs.get("sentences") or SENTENCES))
    if not found["sentences"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"{document['name']} has too few full sentences to summarize.")
    await addon.results.save_text(
        job, title=document["name"],
        passages=[{"text": s["text"], "file_id": document["id"], "file_name": document["name"], "page": s["page"]}
                  for s in found["sentences"]])

