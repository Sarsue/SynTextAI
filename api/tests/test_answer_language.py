"""Each person's answer language.

Settings had a Language menu until the frontend rebuild dropped it; after that
every question went out as "english" and every answer came back in English.
Now each person chooses, and unset means answers follow the question.
"""
import uuid

import httpx
import pytest_asyncio

from api.language.answer_language import (
    answer_language_instruction,
    normalize_language,
)
from api.builtin.write import prompt as write_prompt

GOOD_PASSWORD = "correct-horse-battery"


def test_unset_follows_the_question_and_a_choice_is_named():
    assert answer_language_instruction(None) == "Respond in the same language as the user's question."
    assert answer_language_instruction("French") == "Respond in French."


def test_only_listed_languages_are_accepted():
    assert normalize_language("french") == "French"
    assert normalize_language("  Japanese ") == "Japanese"
    assert normalize_language("Klingon") is None
    assert normalize_language(None) is None and normalize_language("") is None


def test_the_write_prompt_carries_the_language_rule():
    passages = [{"text": "x"}]
    assert "Write the document in Spanish." in write_prompt("A checklist", passages, "", "Spanish")
    # Unset follows the request, and names English, because "the language the
    # request is written in" sent some English requests to Dutch on gpt-oss-20b.
    unset = write_prompt("A checklist", passages, "", None)
    assert "same language as the words under WHAT TO WRITE" in unset
    assert "If those words are English, write in English." in unset


@pytest_asyncio.fixture(loop_scope="session")
async def auth_client(store):
    from api.app import app
    from api.core.auth import get_store
    from api.core.rate_limit import limiter

    app.state.store = store
    app.dependency_overrides[get_store] = lambda: store
    was_enabled = limiter.enabled
    limiter.enabled = False
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
    app.dependency_overrides.clear()
    limiter.enabled = was_enabled


async def test_a_person_sets_and_clears_their_language(auth_client, store, invite):
    email = f"lang-{uuid.uuid4().hex[:10]}@test.invalid"
    await invite(email)
    r = await auth_client.post("/api/v1/auth/register", json={"email": email, "password": GOOD_PASSWORD})
    assert r.status_code == 201

    got = await auth_client.get("/api/v1/users/me/language")
    assert got.status_code == 200
    assert got.json()["language"] is None
    assert "French" in got.json()["options"]

    assert (await auth_client.put("/api/v1/users/me/language", json={"language": "french"})).json() == {"language": "French"}
    uid = await store.user_repo.get_user_id_from_email(email)
    assert await store.user_repo.get_answer_language(uid) == "French"

    bad = await auth_client.put("/api/v1/users/me/language", json={"language": "Klingon"})
    assert bad.status_code == 400

    assert (await auth_client.put("/api/v1/users/me/language", json={"language": None})).json() == {"language": None}
    assert await store.user_repo.get_answer_language(uid) is None
