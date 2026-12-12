"""The developer guide at /docs, in every interface language (api/guide.py)."""
import re

import pytest

from api import guide


@pytest.fixture(autouse=True)
def fresh():
    guide.guide.cache_clear()
    yield
    guide.guide.cache_clear()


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
    shown = guide.guide(language)["sections"]
    original = guide.guide("en")["sections"]
    assert [s["id"] for s in shown] == [s["id"] for s in original]
    for there, here in zip(original, shown):
        blocks = r"^[ ]*```.*?^[ ]*```"
        assert re.findall(blocks, there["body"], re.S | re.M) == re.findall(blocks, here["body"], re.S | re.M)
        assert there["body"].count("\n") == here["body"].count("\n")


def test_every_link_inside_the_guide_goes_somewhere():
    ids = [s["id"] for s in guide.guide("en")["sections"]]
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


@pytest.mark.asyncio
async def test_anyone_can_read_it_in_their_language(client):
    client = client.as_(None)
    french = (await client.get("/api/v1/guide?language=fr")).json()
    english = (await client.get("/api/v1/guide")).json()
    assert french["language"] == "fr" and french["untranslated"] == 0
    assert english["sections"][0]["title"] == "Building on Syntext"
    assert french["sections"][0]["title"] != english["sections"][0]["title"]
    # A language Syntext has no screens in, or a path, is just English.
    for odd in ("ja", "../../etc/passwd"):
        assert (await client.get("/api/v1/guide", params={"language": odd})).json() == english


@pytest.mark.asyncio
async def test_docs_addresses_open_the_guide(client):
    client = client.as_(None)

    async def goes_to(path):
        return (await client.get(path, follow_redirects=False)).headers.get("location")

    assert await goes_to("/docs") == "/#/docs"
    assert await goes_to("/docs/tools") == "/#/docs/tools"
    assert await goes_to("/docs/no-such-part") == "/#/docs"
    # The framework's automatic API pages are off.
    assert (await client.get("/openapi.json")).status_code == 404
