"""The developer guide at /docs, in every interface language (api/guide.py)."""
import re

import pytest

from api import guide


@pytest.fixture(autouse=True)
def fresh():
    guide.page.cache_clear()
    yield
    guide.page.cache_clear()


def _flat(text):
    return " ".join(text.split())


def test_cutting_the_guide_up_loses_nothing():
    whole = guide.english()
    assert _flat("".join(p.before + p.text + p.after for p in guide.pieces(whole))) == _flat(whole)


@pytest.mark.parametrize("language", list(guide.LANGUAGES))
def test_every_language_is_complete(language):
    # Failing after an edit to docs/DEVELOPERS.md? Run `python -m api.guide --write`.
    assert guide.missing(language) == []


@pytest.mark.parametrize("language", ["en", *guide.LANGUAGES])
def test_code_and_links_are_the_same_in_every_language(language):
    shown = guide.build(guide.english(), guide.translations(language))
    original = guide.build(guide.english(), {})
    assert [s["id"] for s in shown] == [s["id"] for s in original]
    for there, here in zip(original, shown):
        blocks = r"^[ ]*```.*?^[ ]*```"
        assert re.findall(blocks, there["body"], re.S | re.M) == re.findall(blocks, here["body"], re.S | re.M)
        assert there["body"].count("\n") == here["body"].count("\n")


def test_every_link_inside_the_guide_goes_somewhere():
    ids = [s["id"] for s in guide.build(guide.english(), {})]
    assert len(ids) == len(set(ids))
    assert set(re.findall(r"\]\(#([^)]+)\)", guide.english())) <= set(ids)


@pytest.mark.parametrize("english, translated, ok", [
    ("Run `a` now.", "Lancez `a` maintenant.", True),
    ("Run `a` now.", "Lancez `b` maintenant.", False),      # another command
    ("Run `a` now.", "Lancez a maintenant.", False),        # no longer code
    ("See [Tools](#tools).", "Voir [Outils](#outils).", False),
    ("**Never** share it.", "Ne le partagez jamais.", False),
    ("One cell", "Une | cellule", False),                   # would split the table
    ("One line", "", False),
    ("**Use `a`** here.", "여기에는 **`a`**를 쓰세요.", False),  # would show its asterisks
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


@pytest.mark.parametrize("language", list(guide.NAMES))
def test_a_page_is_whole_without_any_script(language):
    page = guide.page(language)
    assert "<script" not in page and "**" not in re.sub(r"<(pre|code).*?</\1>", "", page, flags=re.S)
    assert page.count("<section ") == 30 and page.count("<h1>") == 1
    # Search engines want every language to name all of them, itself included.
    for code in guide.NAMES:
        assert f'href="https://syntextai.com/docs/{code}">' in page
    assert f'<link rel="canonical" href="https://syntextai.com/docs/{language}">' in page
    # Every link inside the page goes somewhere, and no link still points beside the file.
    assert set(re.findall(r'href="#([^"]+)"', page)) <= set(re.findall(r'id="([^"]+)"', page))
    assert 'href="../' not in page


def test_text_cannot_become_markup():
    assert "<b>" not in guide._renderer().render("a <b>bold</b> `<b>`\n\n```\n<b>\n```\n")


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
    assert await goes_to("/docs/tools") == (307, "/docs/fr#tools")
    assert await goes_to("/docs/no-such-part") == (307, "/docs/fr")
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
    assert places == ["https://syntextai.com/", *(f"https://syntextai.com/docs/{c}" for c in guide.NAMES)]
