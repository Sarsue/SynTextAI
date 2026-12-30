"""The docs, as every install shows them at /docs/<language>.

Each language is a whole page of its own, written here and not in the browser,
so a search engine reads the same words a person does and can offer a French
reader the French page. Nothing on it needs a script; the one it loads,
frontend/public/theme.js, only picks light or dark the way the app does.

Three pages, from the two files GitHub shows, so nothing here holds a second
copy of the text:

    /docs/fr            Install and use     sections of README.md
    /docs/fr/run        Run it              sections of README.md
    /docs/fr/build      Build on it         docs/DEVELOPERS.md, in English

The developer guide is English in every language (Osas, 2026-12-17): people
writing Python for Syntext read English, and translating a 600-line guide ten
times on every edit cost more than it gave. Its menu and the words around it
are still translated, and its address in each language stays, so links hold.

docs/translations/<lang>.json holds the other languages, keyed by the English
text, the same way the interface is translated (frontend/src/i18n). So when
somebody rewrites one paragraph, only that paragraph goes back to English until
it is translated again; the rest stays.

The text is cut into small pieces: a heading, a paragraph, one list item, one
table cell. Code blocks are never translated. A translation is used only if it
keeps every `code` word, link and placeholder of the English (`faithful`), so a
command can never be wrong in one language and right in another.

After changing README.md or docs/DEVELOPERS.md, from a checkout:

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
# What the pages say around the text. Translated with it, in the same files.
CONTENTS, BY_AI, PARTLY, LANGUAGE = _AROUND = (
    "Contents",
    "Translated by AI. If something is unclear, the English is the original.",
    "Some parts are still in English.",
    "Language",
)


class Page(NamedTuple):
    path: str                       # after /docs/<language>
    name: str                       # in the menu, and the heading of a README page
    about: str                      # for search engines
    sections: Optional[tuple]       # README.md's, by address; None is all of DEVELOPERS.md


# README sections left out are about the project, not the product: how the code
# works, contributing, the license.
PAGES = (
    Page("", "Install and use",
         "Install Syntext, pin it to your phone or computer, and see what it reads and does.",
         ("get-started", "use-your-own-domain", "on-the-server", "try-it-on-your-own-computer", "if-your-computer-warns-you", "pinning-it", "what-it-does",
          "how-well-it-answers", "finding-the-right-page", "answering",
          "creating-and-changing-documents", "the-models-it-uses", "requirements",
          "limitations", "support-and-sponsorship")),
    Page("/run", "Run it",
         "Reach Syntext from anywhere, use your own AI models, back it up and keep it up to date.",
         ("two-ways-to-run-it", "reach-it-from-anywhere", "audio-and-video", "a-watched-folder", "configuration",
          "roles-and-security", "backup-and-restore", "nightly-backups-automatically", "updating",
          "for-developers-run-from-source")),
    Page("/build", "Build on it",
         "How to add your own tools, pages and AI models to Syntext.", None),
)
ENGLISH_ONLY = "This page is for developers, and is in English."
PAGE_WORDS = (*_AROUND, ENGLISH_ONLY, *(p.name for p in PAGES), *(p.about for p in PAGES))


def english_only(page: Page) -> bool:
    return page.sections is None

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
    parts = translated.split("**")
    for n in range(1, len(parts) - 1, 2):
        before, bold, after = parts[n - 1], parts[n], parts[n + 1]
        if re.search(r"[^\w\s]$", bold) and re.match(r"\w", after):
            return False
        if re.match(r"[^\w\s]", bold) and re.search(r"\w$", before):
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


def _read(*path: str) -> str:
    with open(os.path.join(DOCS, *path), encoding="utf-8") as f:
        return f.read()


def english(page: Page) -> str:
    """The English Markdown of one page."""
    if page.sections is None:
        return _read("DEVELOPERS.md")
    # Cut README.md at its headings, outside code, and take this page's parts.
    parts: Dict[str, str] = {}
    current, above, fenced = "", "", False
    for line in _read("..", "README.md").splitlines():
        fenced ^= bool(_FENCE.match(line))
        if not fenced and (found := _HEADING.match(line)):
            current = slug(found[2])
            # A part standing apart from the heading it was under moves up a level.
            parent = len(found[1]) == 2
            above = current if parent else above
            level = "##" if parent or above not in page.sections else found[1]
            line = f"{level} {found[2]}"
        parts[current] = parts.get(current, "") + line + "\n"
    return f"# {page.name}\n\n" + "\n".join(parts[name] for name in page.sections)


def all_english() -> str:
    """What is translated: every page but the developer guide."""
    return "\n".join(english(page) for page in PAGES if not english_only(page))


def _path(language: str) -> str:
    return os.path.join(DOCS, "translations", f"{language}.json")


def translations(language: str) -> Dict[str, str]:
    if language not in LANGUAGES:
        return {}
    try:
        with open(_path(language), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def missing(language: str, markdown: Optional[str] = None) -> List[str]:
    """Pieces with no usable translation, in reading order; of every page by default."""
    return _untranslated(markdown if markdown is not None else all_english(), translations(language))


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


@lru_cache(maxsize=1)
def places() -> Dict[str, Page]:
    """Which page each section is on, by the section's address."""
    found: Dict[str, Page] = {}
    for page in PAGES:
        for section in build(english(page), {})[1:]:
            found.setdefault(section["id"], page)
    return found


def _href(href: str, language: str, page: Page) -> str:
    """A link written for GitHub, as these pages need it."""
    if re.match(r"[a-z]+:", href):
        return href
    file, _, part = href.partition("#")
    here = "docs/DEVELOPERS.md" if page.sections is None else "README.md"
    file = os.path.normpath(os.path.join(os.path.dirname(here), file)) if file else here
    if file == "docs/DEVELOPERS.md":
        return f"/docs/{language}/build" + (f"#{part}" if part else "") if here != file else f"#{part}"
    target = places().get(part) if part else PAGES[0]
    if file == "README.md" and target is not None and target.sections is not None:
        return f"/docs/{language}{target.path}" + (f"#{part}" if part else "")
    return REPO_FILES + file + (f"#{part}" if part else "")


def _renderer(language: str, page: Page) -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False}).enable("table")

    def link(tokens, at, options, env):
        tokens[at].attrSet("href", _href(tokens[at].attrs.get("href", ""), language, page))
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


def address(language: str, page: Page) -> str:
    return f"{SITE}/docs/{language}{page.path}"


@lru_cache(maxsize=len(NAMES) * len(PAGES))
def html(language: str, page: Page) -> str:
    """One page in one language. Made once; the files ship with the release."""
    markdown, known = english(page), translations(language)
    sections, md = build(markdown, {} if english_only(page) else known), _renderer(language, page)

    def say(text: str) -> str:
        return escape(known.get(text) or text)

    title = _plain(sections[0]["title"])
    parts = "".join(f'<li><a href="#{s["id"]}">{_plain(s["title"])}</a></li>' for s in sections if s["level"] == 2)
    current = ' aria-current="page"'
    tabs = "".join(f'<a href="/docs/{language}{p.path}"{current if p is page else ""}>{say(p.name)}</a>' for p in PAGES)
    menu = "".join(
        f'<li><a href="/docs/{language}{p.path}"{current if p is page else ""}>{say(p.name)}</a>'
        f'{f"<ul>{parts}</ul>" if p is page else ""}</li>' for p in PAGES)
    picker = "".join(
        f'<li><a href="/docs/{code}{page.path}" hreflang="{_tag(code)}" lang="{_tag(code)}"'
        f'{current if code == language else ""}>{name}</a></li>' for code, name in NAMES.items())
    alternates = "" if english_only(page) else "".join(
        f'<link rel="alternate" hreflang="{_tag(code)}" href="{address(code, page)}">\n' for code in NAMES)
    note = ""
    if language != "en" and english_only(page):
        note = f'<p class="docs-note">{say(ENGLISH_ONLY)}</p>\n'
    elif language != "en":
        partly = f" {say(PARTLY)}" if _untranslated(markdown, known) else ""
        note = f'<p class="docs-note">{say(BY_AI)}{partly}</p>\n'

    body = []
    for n, s in enumerate(sections):
        level = min(s["level"], 4)
        contents = f'<details class="docs-contents"><summary>{say(CONTENTS)}</summary><ul>{parts}</ul></details>\n'
        body.append(
            f'<section id="{s["id"]}">\n<h{level}>{_plain(s["title"])}</h{level}>\n{note if n == 0 else ""}'
            f'{md.render(s["body"])}{contents if n == 0 else ""}</section>\n')

    return f"""<!DOCTYPE html>
<html lang="{_tag(language)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} | Syntext</title>
<meta name="description" content="{say(page.about)}">
<link rel="canonical" href="{address("en" if english_only(page) else language, page)}">
{alternates}<link rel="alternate" hreflang="x-default" href="{address("en", page)}">
<meta property="og:type" content="article">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{say(page.about)}">
<meta property="og:url" content="{address(language, page)}">
<meta property="og:image" content="{SITE}/og-image.png">
<link rel="icon" href="/favicon.ico">
<script src="/theme.js"></script>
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
<main class="docs-body"{' lang="en"' if english_only(page) and language != "en" else ""}>
<nav class="docs-tabs">{tabs}</nav>
{"".join(body)}</main>
</div>
</body>
</html>
"""


def sitemap() -> str:
    """What search engines should read: the home page and every page in each language."""
    urls = [f"<url><loc>{SITE}/</loc></url>\n"]
    for page in PAGES:
        if english_only(page):
            urls.append(f"<url><loc>{address('en', page)}</loc></url>\n")
            continue
        others = "".join(
            f'<xhtml:link rel="alternate" hreflang="{_tag(c)}" href="{address(c, page)}"/>' for c in NAMES)
        urls += [f"<url><loc>{address(c, page)}</loc>{others}</url>\n" for c in NAMES]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            f'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n{"".join(urls)}</urlset>\n')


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

_TRANSLATE = """You translate the documentation of Syntext, a document question-answering app a company runs on its own server, from English into {language}.

Rules:
{rules}

Entries follow in reading order. Reply with only a JSON object mapping each number to its translation.

{entries}"""

# The guide's own terms. Each batch of entries is translated apart, so without
# this step one batch said "job" and the next "tâche" for the same thing.
_GUIDE_TERMS = ["job", "run (one execution of a tool)", "label (the plug-in's description file)", "contract",
                "toolbox", "helper", "starter", "install", "recipe", "plug-in", "plug-in page", "draft",
                "passage", "permission", "upload", "reader"]
_CHOOSE = """The documentation of a self-hosted document question-answering app is being translated into {language}. Choose one {language} word or short phrase for each term below, to be used everywhere in it: what developers who speak {language} really say, keeping an English word where they do.

{rules}

Reply with only a JSON object mapping each term to your choice.

{entries}"""

# Where a translation file keeps the words chosen for those terms.
_WORDS = "_terms"

# How many questions the model gets at once, over all languages.
_AT_ONCE = asyncio.Semaphore(12)

# Words the interface already translates, so the guide and the menus agree.
_TERMS = ["Tools", "Settings", "Workspace", "Chat", "Find", "Write", "History", "Run", "Connections",
          "Team", "Privacy", "Owner", "Admin", "Staff"]


# How the menus speak to people, so the guide sounds like the same app.
_ADDRESS = {"es": "tú", "it": "tu", "nl": "je", "vi": "bạn", "pt": "você",
            "fr": "vous", "de": "Sie", "ru": "вы", "zh": "你"}


def _chinese_marks(text: str) -> str:
    """Chinese punctuation outside code and links; models often give Western marks."""
    parts = re.split(r"(`[^`]+`|\]\([^)]+\))", text)
    for n in range(0, len(parts), 2):
        for western, chinese in ((",", "，"), (";", "；"), (":", "："), ("?", "？")):
            parts[n] = re.sub(re.escape(western) + r"(?!\d) *", chinese, parts[n])
        # "正确,63": before a number only when Chinese comes first, so 1,908 stays.
        parts[n] = re.sub(r"(?<=[\u4e00-\u9fff]),(?=\d)", "，", parts[n])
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
    markdown = all_english()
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
