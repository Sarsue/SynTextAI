"""The docs at /docs, in every interface language (api/guide.py)."""
import re
from html import escape

import pytest

from api import guide

INSTALL, RUN, BUILD = guide.PAGES
EVERY_PAGE = pytest.mark.parametrize("page", guide.PAGES, ids=["install", "run", "build"])


@pytest.fixture(autouse=True)
def fresh():
    guide.html.cache_clear()
    yield
    guide.html.cache_clear()


def _flat(text):
    return " ".join(text.split())


@EVERY_PAGE
def test_cutting_a_page_up_loses_nothing(page):
    whole = guide.english(page)
    assert _flat("".join(p.before + p.text + p.after for p in guide.pieces(whole))) == _flat(whole)


@pytest.mark.parametrize("language", list(guide.LANGUAGES))
def test_every_language_is_complete(language):
    # Failing after an edit to README.md or docs/DEVELOPERS.md? Run `python -m api.guide --write`.
    assert guide.missing(language) == []


@EVERY_PAGE
@pytest.mark.parametrize("language", list(guide.LANGUAGES))
def test_code_is_the_same_in_every_language(language, page):
    original = guide.build(guide.english(page), {})
    shown = guide.build(guide.english(page), guide.translations(language))
    assert [s["id"] for s in shown] == [s["id"] for s in original]
    for there, here in zip(original, shown):
        blocks = r"^[ ]*```.*?^[ ]*```"
        assert re.findall(blocks, there["body"], re.S | re.M) == re.findall(blocks, here["body"], re.S | re.M)
        assert there["body"].count("\n") == here["body"].count("\n")


def test_readme_parts_are_taken_whole_and_moved_up_a_level():
    run = {s["id"]: s for s in guide.build(guide.english(RUN), {})}
    # On the README these two sit under "Deploy", which no page shows.
    assert run["reach-it-from-anywhere"]["level"] == 2 and "cloudflare" in run["reach-it-from-anywhere"]["body"].lower()
    # This one is still under its own heading. A "#" line in a code block is not a heading.
    assert run["nightly-backups-automatically"]["level"] == 3
    assert "speech-gpu" in run["audio-and-video"]["body"]


def test_links_written_for_github_stay_in_the_docs():
    def to(href, page):
        return guide._href(href, "fr", page)

    assert to("#tools", BUILD) == "#tools"
    assert to("../README.md#configuration", BUILD) == "/docs/fr/run#configuration"
    assert to("../README.md", BUILD) == "/docs/fr"
    assert to("docs/DEVELOPERS.md", INSTALL) == "/docs/fr/build"
    assert to("#reach-it-from-anywhere", INSTALL) == "/docs/fr/run#reach-it-from-anywhere"
    # What no page shows is read on GitHub.
    assert to("LICENSE", INSTALL) == guide.REPO_FILES + "LICENSE"
    assert to("#how-it-works", INSTALL) == guide.REPO_FILES + "README.md#how-it-works"
    assert to("https://osas-inc.com", INSTALL) == "https://osas-inc.com"


@pytest.mark.parametrize("english, translated, ok", [
    ("Run `a` now.", "Lancez `a` maintenant.", True),
    ("Run `a` now.", "Lancez `b` maintenant.", False),      # another command
    ("Run `a` now.", "Lancez a maintenant.", False),        # no longer code
    ("See [Tools](#tools).", "Voir [Outils](#outils).", False),
    ("**Never** share it.", "Ne le partagez jamais.", False),
    ("One cell", "Une | cellule", False),                   # would split the table
    ("One line", "", False),
    ("**Use `a`** here.", "여기에는 **`a`**를 쓰세요.", False),  # would show its asterisks
    ("**A:** one. **B:** two.", "**甲**：一。**乙**：二。", True),        # two bold words, both fine
])
def test_a_translation_that_changes_code_links_or_markup_is_refused(english, translated, ok):
    assert guide.faithful(english, translated) is ok


def test_bold_closes_where_a_language_puts_no_space_after_it():
    assert guide._close_bold("**历史：**运行记录") == "**历史**：运行记录"
    assert guide._close_bold("**Qui le voit :** les personnes") == "**Qui le voit :** les personnes"


def test_an_edited_paragraph_shows_in_english_and_the_rest_stays():
    edited = "# Title\n\nOld words.\n\nNew words with `code`.\n"
    known = {"Title": "Titre", "Old words.": "Anciens mots.", "New words.": "Nouveaux mots."}
    assert guide.build(edited, known) == [
        {"id": "title", "level": 1, "title": "Titre", "body": "Anciens mots.\n\nNew words with `code`."}]


@EVERY_PAGE
@pytest.mark.parametrize("language", list(guide.NAMES))
def test_a_page_is_whole_without_its_script(language, page):
    html = guide.html(language, page)
    # The one script only picks light or dark; the words are all in the page.
    assert re.findall(r"<script[^>]*>", html) == ['<script src="/theme.js">']
    assert "**" not in re.sub(r"<(pre|code).*?</\1>", "", html, flags=re.S)
    assert html.count("<h1>") == 1
    # Search engines want every language to name all of them, itself included.
    # The developer guide is English everywhere, so it names only the English.
    original = "en" if guide.english_only(page) else language
    for code in ("en",) if guide.english_only(page) else guide.NAMES:
        assert f'href="https://syntextai.com/docs/{code}{page.path}">' in html
    assert f'<link rel="canonical" href="https://syntextai.com/docs/{original}{page.path}">' in html
    # Every link inside the docs goes somewhere, on this page or another.
    assert set(re.findall(r'href="#([^"]+)"', html)) <= set(re.findall(r'id="([^"]+)"', html))
    for path, part in re.findall(r'href="/docs/[a-z]+(/[a-z]+)?#([^"]+)"', html):
        target = next(p for p in guide.PAGES if p.path == path)
        assert part in [s["id"] for s in guide.build(guide.english(target), {})]
    assert 'href="../' not in html


def test_the_home_page_links_here():
    # frontend/src/Home.tsx sends people whose computer warned them to this part.
    assert guide.places()["if-your-computer-warns-you"] is INSTALL


def test_text_cannot_become_markup():
    assert "<b>" not in guide._renderer("en", BUILD).render("a <b>bold</b> `<b>`\n\n```\n<b>\n```\n")


@pytest.mark.parametrize("browser, language", [
    ("fr-CA,fr;q=0.9,en;q=0.8", "fr"), ("ja,ko;q=0.5", "ko"), ("en;q=0.5,de;q=0.9", "de"),
    ("zh-TW", "zh"), ("ja", "en"), ("", "en"), ("fr;q=0", "en"), ("fr;q=abc,;;,", "en"),
])
def test_the_browsers_language_is_followed(browser, language):
    assert guide.preferred(browser) == language


@pytest.mark.asyncio
async def test_addresses(client):
    client = client.as_(None)

    async def goes_to(path, browser="fr"):
        found = await client.get(path, headers={"Accept-Language": browser}, follow_redirects=False)
        return found.status_code, found.headers.get("location")

    assert await goes_to("/docs") == (307, "/docs/fr")
    assert await goes_to("/docs", "") == (307, "/docs/en")
    assert await goes_to("/docs/tools") == (307, "/docs/fr/build#tools")
    assert await goes_to("/docs/configuration") == (307, "/docs/fr/run#configuration")
    assert await goes_to("/docs/no-such-part") == (307, "/docs/fr")
    assert await goes_to("/docs/fr/no-such-page") == (307, "/docs/fr")
    assert (await client.get("/docs/de/run")).status_code == 200
    # Choosing English stays English, whatever the browser prefers.
    english = await client.get("/docs/en", headers={"Accept-Language": "fr"}, follow_redirects=False)
    assert english.status_code == 200 and '<html lang="en">' in english.text
    # The framework's automatic API pages are off.
    assert (await client.get("/openapi.json")).status_code == 404


@pytest.mark.asyncio
async def test_the_sitemap_lists_every_language(client):
    import xml.etree.ElementTree as ET

    found = await client.as_(None).get("/sitemap.xml")
    places = [e.text for e in ET.fromstring(found.text).iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert places == ["https://syntextai.com/", *(
        f"https://syntextai.com/docs/{c}{p.path}"
        for p in guide.PAGES for c in (("en",) if guide.english_only(p) else guide.NAMES))]


def test_the_developer_guide_is_english_in_every_language():
    build = next(p for p in guide.PAGES if guide.english_only(p))
    french = guide.html("fr", build)
    assert escape(guide.translations("fr")[guide.ENGLISH_ONLY]) in french
    assert '<link rel="canonical" href="https://syntextai.com/docs/en/build">' in french
    assert '<main class="docs-body" lang="en">' in french
    assert ">Getting started<" in french
    # Its menu still speaks French.
    assert escape(guide.translations("fr")["Install and use"]) in french
