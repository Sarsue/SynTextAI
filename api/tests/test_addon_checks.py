"""One loop delivers what was asked for, for every tool (api/addon/checks.py)."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api import addon
from api.services import llm_service


async def _run(faults, again=2):
    """makes 0, 1, 2...; faults[n] is what is wrong with n. Gives the result and what each try was told."""
    told = []

    async def make(wrong):
        told.append(list(wrong))
        if len(told) > len(faults):
            raise RuntimeError("no money")
        return len(told) - 1

    async def check(made):
        return faults[made]
    return await addon.checks.until_right(make, check, again), told


async def test_it_is_made_again_until_it_is_right():
    got, told = await _run([["a", "b"], ["b"], []])
    assert (got.made, got.wrong, got.tries) == (2, [], 3) and told == [[], ["a", "b"], ["b"]]
    got, told = await _run([[], ["never"]])
    assert got.made == 0 and len(told) == 1


async def test_the_best_is_kept_and_what_is_wrong_with_it_is_said():
    got, _ = await _run([["a", "b"], ["c"], ["d", "e", "f"]])
    assert (got.made, got.wrong, got.tries) == (1, ["c"], 3)


async def test_a_later_try_that_fails_does_not_lose_the_first():
    got, _ = await _run([["a"]])
    assert got.made == 0 and got.wrong == ["a"] and str(got.ended_by) == "no money"
    with pytest.raises(RuntimeError):
        await _run([])


async def test_stop_stops_it():
    async def make(wrong):
        if wrong:
            raise addon.Stopped()
        return 1

    async def check(made):
        return ["a"]
    with pytest.raises(addon.Stopped):
        await addon.checks.until_right(make, check)


async def test_pictures_are_looked_at_in_order_and_the_words_come_last(monkeypatch):
    sent = []

    async def post(url, headers, payload, **more):
        sent.append(payload)
        return {"choices": [{"message": {"content": " A cat. "}}]}

    async def none():
        return None
    monkeypatch.setattr(llm_service, "_post_json", post)
    monkeypatch.setattr(llm_service, "MODEL_ACCESS_KEY", "k")
    monkeypatch.setattr("api.privacy.for_chat", none)
    monkeypatch.setattr(addon.models, "SEES", "one-that-sees")
    ctx = SimpleNamespace(uses_model=True)
    assert await addon.models.look(ctx, "What is it?", [b"\xff\xd8one", b"\x89PNGtwo"]) == "A cat."
    parts = sent[0]["messages"][0]["content"]
    assert sent[0]["model"] == "one-that-sees" and [p["type"] for p in parts] == ["image_url", "image_url", "text"]
    assert parts[0]["image_url"]["url"].startswith("data:image/jpeg") and parts[1]["image_url"]["url"].startswith("data:image/png")
    for bad in ({"prompt": "", "pictures": [b"x"]}, {"prompt": "x", "pictures": []}, {"prompt": "x", "pictures": [b"x"] * 13}):
        with pytest.raises(ValueError):
            await addon.models.look(ctx, **bad)
    with pytest.raises(ValueError):
        await addon.models.look(SimpleNamespace(uses_model=False), "x", [b"x"])
    monkeypatch.setattr(addon.models, "SEES", "")
    with pytest.raises(HTTPException, match="MODEL_VISION_ID"):
        await addon.models.look(ctx, "x", [b"x"])
