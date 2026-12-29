"""Translate a document: Syntext's third built-in tool, in the Tools menu.

Give it a document and a language. It translates page by page and hands back a
draft that says which page each part came from, so a person can hold it against
the original, correct it, and save it as Word or PDF. Built 2026-12-23 with the
add-on toolbox only.

The translating and its checks are the toolbox's (api/addon/translation.py). A page
that lost a number, or was left in its first language, is named at the top of the draft.

A draft answers no question until a person approves it, like every draft.

A page's pictures come with it, their words in the new language too. A wiring
diagram, and any picture that could not be done almost whole, stays as it was
with its words listed underneath.

What it does not do: keep the original's layout, or take the pictures out of
Word and PowerPoint files.
"""
from __future__ import annotations

import asyncio
import re
from typing import Dict, List, Optional, Sequence, Tuple

from fastapi import HTTPException, status

from api import addon

MAX_PAGES = 100
MAX_PICTURES = 60       # a picture takes about as long as ten pages of words

# What the draft itself says, in the language it is in: the page a part came
# from, the heading over pages to check, what is missing from one, what a page
# says when it was not all translated, what it says when a picture's words were
# left, and when there were too many pictures.
WORDS = {
    "English": ("Page {n}", "Check these pages against the original",
        "Page {n}: missing or changed: {what}", "part of it is not translated",
        "words left as they were in a picture, listed under it",
        "too many pictures at once; translate this page by itself"),
    "Français": ("Page {n}", "Vérifiez ces pages avec l’original",
        "Page {n} : manquant ou modifié : {what}", "une partie n’est pas traduite",
        "mots laissés tels quels dans une image, listés dessous",
        "trop d’images à la fois ; traduisez cette page seule"),
    "Español": ("Página {n}", "Compruebe estas páginas con el original",
        "Página {n}: falta o ha cambiado: {what}", "una parte no está traducida",
        "palabras sin cambiar en una imagen, indicadas debajo",
        "demasiadas imágenes a la vez; traduzca esta página sola"),
    "Português": ("Página {n}", "Confira estas páginas com o original",
        "Página {n}: ausente ou alterado: {what}", "uma parte não está traduzida",
        "palavras mantidas em uma imagem, listadas abaixo dela",
        "imagens demais de uma vez; traduza esta página sozinha"),
    "Deutsch": ("Seite {n}", "Diese Seiten mit dem Original vergleichen",
        "Seite {n}: fehlt oder geändert: {what}", "ein Teil ist nicht übersetzt",
        "Wörter in einem Bild unverändert, darunter aufgeführt",
        "zu viele Bilder auf einmal; diese Seite einzeln übersetzen"),
    "Italiano": ("Pagina {n}", "Controlli queste pagine con l’originale",
        "Pagina {n}: mancante o modificato: {what}", "una parte non è tradotta",
        "parole lasciate invariate in un’immagine, elencate sotto",
        "troppe immagini insieme; traduca questa pagina da sola"),
    "Nederlands": ("Pagina {n}", "Controleer deze pagina’s met het origineel",
        "Pagina {n}: ontbreekt of gewijzigd: {what}", "een deel is niet vertaald",
        "woorden in een afbeelding onveranderd, eronder vermeld",
        "te veel afbeeldingen tegelijk; vertaal deze pagina apart"),
    "Русский": ("Страница {n}", "Сверьте эти страницы с оригиналом",
        "Страница {n}: пропущено или изменено: {what}", "часть не переведена",
        "слова на рисунке оставлены как есть и перечислены под ним",
        "слишком много рисунков сразу; переведите эту страницу отдельно"),
    "Tiếng Việt": ("Trang {n}", "Hãy đối chiếu các trang này với bản gốc",
        "Trang {n}: thiếu hoặc đã thay đổi: {what}", "một phần chưa được dịch",
        "một số chữ trong hình được giữ nguyên, liệt kê bên dưới",
        "quá nhiều hình cùng lúc; hãy dịch riêng trang này"),
    "中文（简体）": ("第 {n} 页", "请对照原文检查以下页面",
        "第 {n} 页：缺失或已更改：{what}", "部分内容未翻译",
        "图片中有文字保持原样，已列在图下",
        "图片过多；请单独翻译此页"),
    "한국어": ("{n}쪽", "다음 페이지를 원본과 대조하세요",
        "{n}쪽: 누락되었거나 변경됨: {what}", "일부가 번역되지 않음",
        "그림 속 일부 단어는 그대로 두고 아래에 나열함",
        "한 번에 그림이 너무 많음. 이 페이지만 따로 번역하세요"),
}


# --- The tool -----------------------------------------------------------------

FORM = {
    "type": "object",
    "properties": {
        "document": {"type": "integer", "format": "document", "title": "Document",
                     "accept": [".pdf", ".docx", ".pptx", ".md", ".txt", ".html", ".htm", ".eml",
                                ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"]},
        "language": {"type": "string", "title": "Translate into", "enum": list(addon.translation.LANGUAGES)},
        "first": {"type": "integer", "title": "From page", "minimum": 1,
                  "description": f"Optional. Up to {MAX_PAGES} pages at a time."},
        "last": {"type": "integer", "title": "To page", "minimum": 1, "description": "Optional."},
        "words": {"type": "array", "title": "Words to translate your way",
                  "items": {"type": "string", "maxLength": 200}, "maxItems": 50,
                  "description": "Optional, one per line. check valve = clapet anti-retour. "
                                 "A word on its own stays as it is."},
    },
    "required": ["document", "language"],
}

TRANSLATIONS = {
    "de": {
        "title": "Ein Dokument übersetzen",
        "description": "Übersetzt Seite für Seite in einen Entwurf zum Prüfen und kontrolliert jede Zahl.",
        "fields": {
            "document": {"title": "Dokument"},
            "language": {"title": "Übersetzen in"},
            "first": {"title": "Ab Seite", "description": "Optional. Bis zu 100 Seiten auf einmal."},
            "last": {"title": "Bis Seite", "description": "Optional."},
            "words": {"title": "Wörter, die Sie vorgeben",
                      "description": "Optional, eines pro Zeile. check valve = Rückschlagventil. Ein Wort allein bleibt, wie es ist."},
        },
    },
    "es": {
        "title": "Traducir un documento",
        "description": "Lo traduce página a página en un borrador para revisar y comprueba cada número.",
        "fields": {
            "document": {"title": "Documento"},
            "language": {"title": "Traducir al"},
            "first": {"title": "Desde la página", "description": "Opcional. Hasta 100 páginas cada vez."},
            "last": {"title": "Hasta la página", "description": "Opcional."},
            "words": {"title": "Palabras a su manera",
                      "description": "Opcional, una por línea. check valve = válvula de retención. Una palabra sola se deja como está."},
        },
    },
    "fr": {
        "title": "Traduire un document",
        "description": "Le traduit page par page dans un brouillon à vérifier et contrôle chaque nombre.",
        "fields": {
            "document": {"title": "Document"},
            "language": {"title": "Traduire en"},
            "first": {"title": "De la page", "description": "Facultatif. Jusqu’à 100 pages à la fois."},
            "last": {"title": "À la page", "description": "Facultatif."},
            "words": {"title": "Mots à traduire à votre façon",
                      "description": "Facultatif, un par ligne. check valve = clapet anti-retour. Un mot seul reste tel quel."},
        },
    },
    "it": {
        "title": "Tradurre un documento",
        "description": "Lo traduce pagina per pagina in una bozza da controllare e verifica ogni numero.",
        "fields": {
            "document": {"title": "Documento"},
            "language": {"title": "Traduci in"},
            "first": {"title": "Da pagina", "description": "Facoltativo. Fino a 100 pagine alla volta."},
            "last": {"title": "A pagina", "description": "Facoltativo."},
            "words": {"title": "Parole da tradurre a modo suo",
                      "description": "Facoltativo, una per riga. check valve = valvola di non ritorno. Una parola da sola resta com’è."},
        },
    },
    "ko": {
        "title": "문서 번역",
        "description": "페이지별로 번역해 확인할 초안을 만들고 모든 숫자를 점검합니다.",
        "fields": {
            "document": {"title": "문서"},
            "language": {"title": "번역할 언어"},
            "first": {"title": "시작 페이지", "description": "선택 사항입니다. 한 번에 최대 100쪽입니다."},
            "last": {"title": "끝 페이지", "description": "선택 사항입니다."},
            "words": {"title": "원하는 대로 번역할 단어",
                      "description": "선택 사항이며 한 줄에 하나씩 입력합니다. check valve = 체크 밸브. 단어만 쓰면 그대로 둡니다."},
        },
    },
    "nl": {
        "title": "Een document vertalen",
        "description": "Vertaalt het pagina voor pagina naar een concept om te controleren en controleert elk getal.",
        "fields": {
            "document": {"title": "Document"},
            "language": {"title": "Vertalen naar"},
            "first": {"title": "Vanaf pagina", "description": "Optioneel. Maximaal 100 pagina’s per keer."},
            "last": {"title": "Tot en met pagina", "description": "Optioneel."},
            "words": {"title": "Woorden op uw manier",
                      "description": "Optioneel, één per regel. check valve = terugslagklep. Een los woord blijft zoals het is."},
        },
    },
    "pt": {
        "title": "Traduzir um documento",
        "description": "Traduz página por página em um rascunho para conferir e verifica cada número.",
        "fields": {
            "document": {"title": "Documento"},
            "language": {"title": "Traduzir para"},
            "first": {"title": "Da página", "description": "Opcional. Até 100 páginas por vez."},
            "last": {"title": "Até a página", "description": "Opcional."},
            "words": {"title": "Palavras do seu jeito",
                      "description": "Opcional, uma por linha. check valve = válvula de retenção. Uma palavra sozinha fica como está."},
        },
    },
    "ru": {
        "title": "Перевести документ",
        "description": "Переводит постранично в черновик для проверки и сверяет каждое число.",
        "fields": {
            "document": {"title": "Документ"},
            "language": {"title": "Перевести на"},
            "first": {"title": "Со страницы", "description": "Необязательно. До 100 страниц за раз."},
            "last": {"title": "По страницу", "description": "Необязательно."},
            "words": {"title": "Слова, которые переводить по-своему",
                      "description": "Необязательно, по одному в строке. check valve = обратный клапан. Слово без перевода остаётся как есть."},
        },
    },
    "vi": {
        "title": "Dịch tài liệu",
        "description": "Dịch từng trang thành bản nháp để kiểm tra và đối chiếu từng con số.",
        "fields": {
            "document": {"title": "Tài liệu"},
            "language": {"title": "Dịch sang"},
            "first": {"title": "Từ trang", "description": "Không bắt buộc. Tối đa 100 trang mỗi lần."},
            "last": {"title": "Đến trang", "description": "Không bắt buộc."},
            "words": {"title": "Từ dịch theo cách của bạn",
                      "description": "Không bắt buộc, mỗi dòng một từ. check valve = van một chiều. Từ đứng một mình được giữ nguyên."},
        },
    },
    "zh": {
        "title": "翻译文档",
        "description": "逐页翻译成供您检查的草稿，并核对每个数字。",
        "fields": {
            "document": {"title": "文档"},
            "language": {"title": "翻译成"},
            "first": {"title": "起始页", "description": "可选。每次最多 100 页。"},
            "last": {"title": "结束页", "description": "可选。"},
            "words": {"title": "按您的方式翻译的词",
                      "description": "可选，每行一个。check valve = 止回阀。单独一个词则保持原样。"},
        },
    },
}

@addon.tool("syntext", "translate", title="Translate a document",
            description="Translates it page by page into a draft to check, and checks every number.",
            form=FORM, needs="upload", produces="draft", time_limit=3600, translations=TRANSLATIONS)
async def translate(job: addon.Job, inputs: Dict) -> None:
    language = inputs["language"]
    document = await addon.documents.get(job, inputs["document"])
    pages = [p for p in await addon.documents.pages(job, inputs["document"]) if (p["text"] or "").strip()]
    if not pages:
        raise _refuse("Syntext found no words in that document. It may still be reading it.")
    first, last = inputs.get("first") or 1, inputs.get("last")
    if last is not None and last < first:
        raise _refuse("The last page comes before the first one.")
    chosen = [p for p in pages if p["page"] >= first and (last is None or p["page"] <= last)]
    if not chosen:
        raise _refuse(f"That document has no words between those pages. It ends at page {pages[-1]['page']}.")
    if len(chosen) > MAX_PAGES:
        raise _refuse(f"That is {len(chosen)} pages. Choose up to {MAX_PAGES} at a time with From page and To page.")

    pictures = await addon.documents.pictures(job, inputs["document"], first, last)
    over, pictures = pictures[MAX_PICTURES:], pictures[:MAX_PICTURES]
    total = len(chosen) + len(pictures)

    into = addon.translation.Translator(job, language, inputs.get("words") or ())
    done = 0
    await job.progress(0, total, f"Translating {len(chosen)} pages" if len(chosen) > 1 else "Translating")

    async def one(page: Dict) -> addon.translation.Text:
        nonlocal done
        shown = await asyncio.gather(*(drawing[n] for n, p in enumerate(pictures) if p["page"] == page["page"]))
        made = await into.text(beyond(page["text"], [picture.words for picture in shown]))
        done += 1
        await told()
        return made

    async def draw(picture: Dict) -> addon.translation.Picture:
        nonlocal done
        made = await into.picture(picture["png"], picture["reader"])
        done += 1
        await told()
        return made

    async def told() -> None:
        await job.progress(done, total, f"Translated {done} of {total} pages and pictures" if pictures
                           else f"Translated {done} of {total} pages")

    # As soon as one page is stopped or fails, so are the others.
    drawing = [asyncio.ensure_future(draw(picture)) for picture in pictures]
    tasks = [*(asyncio.ensure_future(one(page)) for page in chosen), *drawing]
    try:
        made = await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise

    made, drawn = made[:len(chosen)], made[len(chosen):]
    shown = {f"p{p['page']}-{n}": (p["page"], d) for n, (p, d) in enumerate(zip(pictures, drawn), 1) if d.done or d.left}
    name = document["name"].rsplit(".", 1)[0]
    await addon.results.save_draft(
        job, job.workspace_id, title=f"{name} ({language})", made_by="Translate",
        request=f"Translate {document['name']} into {addon.translation.LANGUAGES[language]}",
        content=draft(language, chosen, made, shown, sorted({p["page"] for p in over})),
        files={f"{name}.png": picture.png for name, (_, picture) in shown.items()},
        sources=[{"file_id": document["id"], "file_name": document["name"], "page": p["page"]} for p in chosen])


def beyond(page: str, pictures: Sequence[str]) -> str:
    """The page without the loose words of a picture it now shows.

    Reading adds what a diagram says as the page's last paragraph, for search
    (docling_processor.py). Under the diagram itself it is a jumble."""
    rest, _, last = page.rstrip().rpartition("\n\n")
    words = re.findall(r"\w{2,}", last.lower())
    if not pictures or last.count("\n") < 3 or not words or re.match(r"[#|>*-]", last):
        return page
    there = set(re.findall(r"\w{2,}", " ".join([rest, *pictures]).lower()))
    return rest if sum(word in there for word in words) >= 0.7 * len(words) else page


def _described(picture: addon.translation.Picture) -> str:
    """What the picture says now, for someone who cannot see it, and for search."""
    said = ", ".join(dict.fromkeys(re.sub(r"[\[\]\s]+", " ", new).strip() for _, new in picture.done))
    return f": {said}" if said else ""


def draft(language: str, pages: List[Dict], made: Sequence[addon.translation.Text],
          pictures: Optional[Dict[str, Tuple[int, addon.translation.Picture]]] = None, skipped: Sequence[int] = ()) -> str:
    """The pages in order, each under its number with its pictures, and the ones to check first."""
    page_word, check, gone, partly, kept, too_many = WORDS[language]
    pictures = pictures or {}
    notes = []
    for page, read in zip(pages, made):
        if read.lost:
            what = ", ".join(read.lost[:10]) + (", …" if len(read.lost) > 10 else "")
            notes.append("- " + gone.format(n=page["page"], what=what))
        if read.untranslated:
            notes.append(f"- {page_word.format(n=page['page'])}: {partly}")
        if any(n == page["page"] and picture.left for n, picture in pictures.values()):
            notes.append(f"- {page_word.format(n=page['page'])}: {kept}")
        if page["page"] in skipped:
            notes.append(f"- {page_word.format(n=page['page'])}: {too_many}")
    parts = [f"**{check}**\n\n" + "\n".join(notes)] if notes else []
    for page, read in zip(pages, made):
        if len(pages) > 1:
            parts.append(f"*{page_word.format(n=page['page'])}*")
        for name, (n, picture) in pictures.items():
            if n == page["page"]:
                parts.append(f"![{page_word.format(n=n)}{_described(picture)}](picture:{name})")
                # What the picture still says in its first language, and what that means.
                parts += ["\n".join(f"- {said}" + (f": {means}" if means else "") for said, means in dict.fromkeys(picture.left))] if picture.left else []
        if read.text:
            parts.append(read.text)
    return "\n\n".join(parts)


def _refuse(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)
