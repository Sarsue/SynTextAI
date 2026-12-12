"""The developer guide, as the app shows it at /docs/<language>.

Each language is a whole page of its own, written here and not in the browser,
so a search engine reads the same words a person does and can offer a French
reader the French page. It needs no script.

One source: docs/DEVELOPERS.md, the file GitHub shows. Nothing here holds a
second copy of it. docs/translations/developers.<lang>.json holds the other
languages, keyed by the English text, the same way the interface is translated
(frontend/src/i18n). So when somebody rewrites one paragraph, only that
paragraph goes back to English until it is translated again; the rest stays.

The guide is cut into small pieces: a heading, a paragraph, one list item, one
table cell. Code blocks are never translated. A translation is used only if it
keeps every `code` word, link and placeholder of the English (`faithful`), so a
command can never be wrong in one language and right in another.

After changing the guide, from a checkout:

    python -m api.guide                           says what is missing
    python -m api.guide --write --model <name>    translates it

Use a strong model. The small one that answers questions kept the code right but
got meanings wrong ("form" as shape, "passing failure" as a tolerable one), and a
second pass by the same model as editor did not fix it (French, 2026-12-12).
"""
import argparse
import asyncio
import json
import os
import re
from collections import Counter
from functools import lru_cache
from html import escape
from typing import Any, Dict, List, NamedTuple, Optional

from markdown_it import MarkdownIt      # comes with Docling

DOCS = os.environ.get("SYNTEXT_DOCS_DIR") or os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "docs"))
# The interface's own languages (frontend/src/i18n/index.ts LANGUAGES).
LANGUAGES = {
    "zh": "Simplified Chinese", "es": "Spanish", "fr": "French", "pt": "Portuguese",
    "de": "German", "it": "Italian", "nl": "Dutch", "ko": "Korean",
    "vi": "Vietnamese", "ru": "Russian",
}

# The same names the interface's own language menu uses (i18n/index.ts).
NAMES = {
    "en": "English", "zh": "中文（简体）", "es": "Español", "fr": "Français", "pt": "Português",
    "de": "Deutsch", "it": "Italiano", "nl": "Nederlands", "ko": "한국어", "vi": "Tiếng Việt", "ru": "Русский",
}
# Where the guide is published. Every install shows it; search engines are told
# this one is the original, as the home page does (frontend/index.html).
SITE = "https://syntextai.com"
REPO_FILES = "https://github.com/Sarsue/SynTextAI/blob/master/"
# What the page says around the guide. Translated with it, in the same files.
CONTENTS, ABOUT, BY_AI, PARTLY, LANGUAGE = PAGE_WORDS = (
    "Contents",
    "How to add your own tools, pages and AI models to Syntext.",
    "Translated by AI. If something is unclear, the English is the original.",
    "Some parts are still in English.",
    "Language",
)

_FENCE = re.compile(r"^\s*```")
_HEADING = re.compile(r"^(#{1,6}) +(.*)$")
_ITEM = re.compile(r"^(\s*(?:[-*]|\d+\.) +)(.*)$")
_CODE = re.compile(r"`[^`]+`")
_LINK = re.compile(r"\]\(([^)]+)\)")


class Piece(NamedTuple):
    before: str             # markup kept as it is: "- ", "## ", "| "
    text: str               # what people read, on one line; "" for none
    after: str
    heading: int = 0


def _words(text: str) -> bool:
    """Whether there is anything to translate once code is taken out."""
    return bool(re.search(r"[A-Za-z]{2,}", _CODE.sub("", text)))


def pieces(markdown: str) -> List[Piece]:
    out: List[Piece] = []
    held: List[str] = []    # the lines of one paragraph or list item
    prefix = ""
    fenced = False

    def flush() -> None:
        nonlocal prefix
        if held:
            out.append(Piece(prefix, " ".join(line.strip() for line in held), "\n"))
        held.clear()
        prefix = ""

    for line in markdown.splitlines():
        if _FENCE.match(line) or fenced:
            flush()
            if _FENCE.match(line):
                fenced = not fenced
            out.append(Piece(line, "", "\n"))
        elif not line.strip():
            flush()
            out.append(Piece("", "", "\n"))
        elif line.startswith("|"):
            flush()
            if re.fullmatch(r"[|\s:-]+", line):
                out.append(Piece(line, "", "\n"))
                continue
            cells = line.strip().strip("|").split("|")
            for n, cell in enumerate(cells):
                last = n == len(cells) - 1
                out.append(Piece("| ", cell.strip(), " |\n" if last else " "))
        elif found := _HEADING.match(line):
            flush()
            out.append(Piece(found[1] + " ", found[2].strip(), "\n", len(found[1])))
        elif found := _ITEM.match(line):
            flush()
            prefix = found[1]
            held.append(found[2])
        else:
            if not held:
                prefix = line[:len(line) - len(line.lstrip())]
            held.append(line)
    flush()
    return out


def faithful(english: str, translated: str) -> bool:
    """Same code, same links, same bold, and nothing that breaks the markup."""
    if not translated or not translated.strip() or "\n" in translated:
        return False
    if "|" not in english and "|" in translated:
        return False
    # Markdown shows these asterisks instead of making the words bold (found in Korean).
    if re.search(r"\*\*[^*]*[^\w\s*]\*\*\w|\w\*\*[^\w\s*][^*]*\*\*", translated):
        return False
    return (
        Counter(_CODE.findall(english)) == Counter(_CODE.findall(translated))
        and Counter(_LINK.findall(english)) == Counter(_LINK.findall(translated))
        and english.count("**") == translated.count("**")
        and translated.count("`") == english.count("`")
    )


def slug(heading: str) -> str:
    """The address GitHub gives a heading, so one link works in both places."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def english() -> str:
    with open(os.path.join(DOCS, "DEVELOPERS.md"), encoding="utf-8") as f:
        return f.read()


def _path(language: str) -> str:
    return os.path.join(DOCS, "translations", f"developers.{language}.json")


def translations(language: str) -> Dict[str, str]:
    if language not in LANGUAGES:
        return {}
    try:
        with open(_path(language), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def missing(language: str, markdown: Optional[str] = None) -> List[str]:
    """Pieces of the guide with no usable translation, in reading order."""
    return _untranslated(markdown if markdown is not None else english(), translations(language))


def _texts(markdown: str) -> List[str]:
    """Everything a language needs, once each: the page's words, then the guide's."""
    return list(dict.fromkeys([*PAGE_WORDS, *(p.text for p in pieces(markdown) if _words(p.text))]))


def _untranslated(markdown: str, known: Dict[str, str]) -> List[str]:
    return [text for text in _texts(markdown) if not faithful(text, known.get(text, ""))]


def build(markdown: str, known: Dict[str, str]) -> List[Dict[str, Any]]:
    """The guide as sections: heading, its address, and its text in Markdown."""
    sections: List[Dict[str, Any]] = []
    for piece in pieces(markdown):
        words = known.get(piece.text, "")
        text = words if _words(piece.text) and faithful(piece.text, words) else piece.text
        if piece.heading:
            # The address comes from the English, so a link sent by a French
            # reader opens the same place for a Korean one.
            sections.append({"id": slug(piece.text), "level": piece.heading, "title": text, "body": ""})
        elif sections:
            sections[-1]["body"] += piece.before + text + piece.after
    for section in sections:
        section["body"] = section["body"].strip("\n")
    return sections


def _renderer() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False}).enable("table")

    def link(tokens, at, options, env):
        # Written for GitHub: "../README.md" is a file beside the guide.
        href = tokens[at].attrs.get("href", "")
        if href.startswith("../"):
            tokens[at].attrSet("href", REPO_FILES + href[3:])
        return md.renderer.renderToken(tokens, at, options, env)

    md.renderer.rules["link_open"] = link
    # Wide tables and code scroll inside themselves, so the page never does.
    md.renderer.rules["table_open"] = lambda *_: '<div class="docs-scroll" tabindex="0"><table>\n'
    md.renderer.rules["table_close"] = lambda *_: "</table></div>\n"
    md.renderer.rules["fence"] = lambda tokens, at, *_: (
        f'<pre tabindex="0" dir="ltr"><code>{escape(tokens[at].content)}</code></pre>\n')
    return md


def _plain(title: str) -> str:
    return escape(re.sub(r"[`*]", "", title))


def _tag(language: str) -> str:
    """The language as browsers and search engines write it."""
    return "zh-Hans" if language == "zh" else language


def address(language: str) -> str:
    return f"{SITE}/docs/{language}"


@lru_cache(maxsize=len(NAMES))
def page(language: str) -> str:
    """The whole page in one language. Made once; the files ship with the release."""
    markdown, known = english(), translations(language)
    sections, md = build(markdown, known), _renderer()

    def say(text: str) -> str:
        return escape(known.get(text) or text)

    title = _plain(sections[0]["title"])
    menu = "".join(f'<li><a href="#{s["id"]}">{_plain(s["title"])}</a></li>' for s in sections if s["level"] == 2)
    picker = "".join(
        f'<li><a href="/docs/{code}" hreflang="{_tag(code)}" lang="{_tag(code)}"'
        f'{" aria-current=page" if code == language else ""}>{name}</a></li>' for code, name in NAMES.items())
    alternates = "".join(f'<link rel="alternate" hreflang="{_tag(code)}" href="{address(code)}">\n' for code in NAMES)
    note = ""
    if language != "en":
        partly = f" {say(PARTLY)}" if _untranslated(markdown, known) else ""
        note = f'<p class="docs-note">{say(BY_AI)}{partly}</p>\n'

    body = []
    for n, s in enumerate(sections):
        level = min(s["level"], 4)
        contents = f'<details class="docs-contents"><summary>{say(CONTENTS)}</summary><ul>{menu}</ul></details>\n'
        body.append(
            f'<section id="{s["id"]}">\n<h{level}>{_plain(s["title"])}</h{level}>\n{note if n == 0 else ""}'
            f'{md.render(s["body"])}{contents if n == 0 else ""}</section>\n')

    return f"""<!DOCTYPE html>
<html lang="{_tag(language)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} | Syntext</title>
<meta name="description" content="{say(ABOUT)}">
<link rel="canonical" href="{address(language)}">
{alternates}<link rel="alternate" hreflang="x-default" href="{SITE}/docs">
<meta property="og:type" content="article">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{say(ABOUT)}">
<meta property="og:url" content="{address(language)}">
<meta property="og:image" content="{SITE}/og-image.png">
<link rel="icon" href="/favicon.ico">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Source+Sans+3:wght@400;600;700&amp;display=swap">
<link rel="stylesheet" href="/docs.css">
</head>
<body>
<header class="docs-header">
<a class="docs-logo" href="/">Syntext</a>
<details class="docs-language"><summary aria-label="{say(LANGUAGE)}: {NAMES[language]}">{NAMES[language]}</summary><ul>{picker}</ul></details>
</header>
<div class="docs-layout">
<nav class="docs-menu" aria-label="{say(CONTENTS)}"><ul>{menu}</ul></nav>
<main class="docs-body">
{"".join(body)}</main>
</div>
</body>
</html>
"""


def sitemap() -> str:
    """What search engines should read: the home page and the guide in each language."""
    others = "".join(f'<xhtml:link rel="alternate" hreflang="{_tag(c)}" href="{address(c)}"/>' for c in NAMES)
    urls = f"<url><loc>{SITE}/</loc></url>\n" + "".join(
        f"<url><loc>{address(c)}</loc>{others}</url>\n" for c in NAMES)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            f'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n{urls}</urlset>\n')


def preferred(accept_language: str) -> str:
    """The best of the guide's languages for a browser's Accept-Language; English if none."""
    wanted = []
    for n, part in enumerate((accept_language or "").split(",")[:20]):
        tag, _, quality = part.strip().partition(";q=")
        try:
            wanted.append((-float(quality or 1), n, tag.lower().split("-")[0]))
        except ValueError:
            continue
    return next((code for weight, _, code in sorted(wanted) if weight < 0 and code in NAMES), "en")


# --- Filling in translations -------------------------------------------------

_RULES = """- Plain, natural, direct {language}, as a native technical writer would put it. Say what the sentence means; never follow English word order or idiom. Short sentences. {address}Never use an em dash.
- Every entry in full. Add nothing, drop nothing.
- Text in `backticks` is code: copy it exactly, backticks included, the same number of times.
- Keep every Markdown link: translate the words in [brackets], copy the (address) exactly.
- Keep **bold** around the matching words, the same number of times.
- Each translation is one line.
- Keep names as they are: Syntext, GitHub, Claude, Docker, MCP, Apache-2.0, Osas Inc, JSON Schema, and the sample tool's buttons **Find every mention** and **Look in every document**, which are English in the app.
- Use these words for the app's own terms, as its menus do:
{terms}
- What some words mean here: "plug-in" and "add-on" are software extensions. "job" is a background task. "worker" is the background process, so keep the word worker. "label" is the plug-in's description file. "contract" is the version of the interface a plug-in is written for. "toolbox" is the set of functions a plug-in may call, and "helper" is one of those functions. "timings" are timestamps in a transcript. "embeds" means computes search vectors. "reader" is code that reads a file format. "draws" means displays on the screen. "lane" is a queue. "refused" means rejected. "install" is one company's installed copy of Syntext. "draft" is a document not yet approved. "sheet" is a spreadsheet tab. "run" is one execution of a tool."""

_TRANSLATE = """You translate the developer guide of Syntext, a document question-answering app a company runs on its own server, from English into {language}.

Rules:
{rules}

Entries follow in reading order. Reply with only a JSON object mapping each number to its translation.

{entries}"""

# The guide's own terms. Each batch of entries is translated apart, so without
# this step one batch said "job" and the next "tâche" for the same thing.
_GUIDE_TERMS = ["job", "run (one execution of a tool)", "label (the plug-in's description file)", "contract",
                "toolbox", "helper", "starter", "install", "recipe", "plug-in", "plug-in page", "draft",
                "passage", "permission", "upload", "reader"]
_CHOOSE = """A developer guide for a self-hosted document question-answering app is being translated into {language}. Choose one {language} word or short phrase for each term below, to be used everywhere in the guide: what developers who speak {language} really say, keeping an English word where they do.

{rules}

Reply with only a JSON object mapping each term to your choice.

{entries}"""

# Where a translation file keeps the words chosen for those terms.
_WORDS = "_terms"

# How many questions the model gets at once, over all languages.
_AT_ONCE = asyncio.Semaphore(12)

# Words the interface already translates, so the guide and the menus agree.
_TERMS = ["Tools", "Settings", "Workspace", "Chat", "Find", "Write", "History", "Run", "Connections"]


# How the menus speak to people, so the guide sounds like the same app.
_ADDRESS = {"es": "tú", "it": "tu", "nl": "je", "vi": "bạn", "pt": "você",
            "fr": "vous", "de": "Sie", "ru": "вы"}


def _chinese_marks(text: str) -> str:
    """Chinese punctuation outside code and links; models often give Western marks."""
    parts = re.split(r"(`[^`]+`|\]\([^)]+\))", text)
    for n in range(0, len(parts), 2):
        for western, chinese in ((",", "，"), (";", "；"), (":", "："), ("?", "？")):
            parts[n] = re.sub(re.escape(western) + r"(?!\d) *", chinese, parts[n])
    return "".join(parts)


def _close_bold(text: str) -> str:
    """`**Word：**next` shows its asterisks: Markdown will not close bold between
    punctuation and a letter. Languages that put no space there need the mark outside."""
    return re.sub(r"\*\*([^*]+?)([，。：；！？,.:;]+)\*\*(?=[^\s，。：；！？,.:;)）])", r"**\1**\2", text)


def _menu_words(language: str) -> str:
    """Those words as the interface files have them. Only a checkout has the files."""
    path = os.path.join(DOCS, "..", "frontend", "src", "i18n", "locales", f"{language}.json")
    try:
        with open(path, encoding="utf-8") as f:
            menu = json.load(f)
    except FileNotFoundError:
        return "  (none)"
    return "\n".join(f"  {term}: {menu[term]}" for term in _TERMS if isinstance(menu.get(term), str))


async def _ask(template: str, language: str, terms: str, entries: Any, model: Optional[str]) -> Dict[str, Any]:
    """The model's JSON reply; {} when it gave none that can be read."""
    from .services import llm_service

    name = LANGUAGES[language]
    address = f"Address the reader as \"{_ADDRESS[language]}\". " if language in _ADDRESS else ""
    prompt = template.format(language=name, rules=_RULES.format(language=name, terms=terms, address=address),
                             entries=json.dumps(entries, ensure_ascii=False, indent=0))
    async with _AT_ONCE:
        reply = await llm_service.gradient_chat(prompt, max_tokens=12000, reasoning_effort="low", model=model)
    try:
        answer = json.loads(reply[reply.index("{"):reply.rindex("}") + 1])
    except (ValueError, TypeError, AttributeError):
        return {}
    return answer if isinstance(answer, dict) else {}


async def _translate(language: str, texts: List[str], terms: str, model: Optional[str]) -> Dict[str, str]:
    """A translation for each piece, keeping only those that stay faithful to it."""
    answer = await _ask(_TRANSLATE, language, terms, {str(n): t for n, t in enumerate(texts)}, model)
    done: Dict[str, str] = {}
    for n, text in enumerate(texts):
        words = answer.get(str(n))
        if isinstance(words, str):
            words = words.strip().replace("\u2011", "-")    # a plain hyphen, so search finds it
            if language == "zh":
                words = _chinese_marks(words)
            words = _close_bold(words)
            if faithful(text, words):
                done[text] = words
    return done


async def write(language: str, model: Optional[str] = None) -> List[str]:
    """Translate what is missing and save it. Returns what still is."""
    markdown = english()
    known = translations(language)
    terms = _menu_words(language)
    if _untranslated(markdown, known):
        # A later edit must use the words the rest of the guide already uses.
        chosen = known.get(_WORDS) or json.dumps(
            await _ask(_CHOOSE, language, terms, _GUIDE_TERMS, model), ensure_ascii=False)
        known[_WORDS] = chosen
        terms += f"\n- Use exactly these words for the guide's own terms: {chosen}"
    for size in (30, 8, 1):     # what a long list gets wrong, a short one often gets right
        todo = _untranslated(markdown, known)
        for done in await asyncio.gather(*(_translate(language, todo[n:n + size], terms, model)
                                           for n in range(0, len(todo), size))):
            known.update(done)
    # Only what the guide says today, in its order, so an old text never piles up.
    os.makedirs(os.path.dirname(_path(language)), exist_ok=True)
    with open(_path(language), "w", encoding="utf-8") as f:
        json.dump({text: known[text] for text in (_WORDS, *_texts(markdown)) if text in known}, f, ensure_ascii=False, indent=1)
        f.write("\n")
    return _untranslated(markdown, known)


async def _main() -> int:
    parser = argparse.ArgumentParser(description="Translations of the developer guide")
    parser.add_argument("--write", action="store_true", help="translate what is missing")
    parser.add_argument("--model", help="a stronger model than the install's own, for this job only")
    parser.add_argument("languages", nargs="*", default=[], help="language codes; all by default")
    args = parser.parse_args()
    codes = args.languages or list(LANGUAGES)

    async def one(code: str) -> int:
        left = await write(code, args.model) if args.write else missing(code)
        print(f"{code}: {len(left)} missing" + "".join(f"\n   {text[:100]}" for text in left[:5]), flush=True)
        return len(left)

    return 1 if sum(await asyncio.gather(*(one(c) for c in codes))) else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
