"""Models people run themselves (Ollama, vLLM), where they differ from the cloud's."""
import json

import httpx
import pytest

from api.services import llm_service


@pytest.mark.asyncio
async def test_a_model_that_takes_no_effort_setting_is_asked_without_it(monkeypatch):
    """2026-12-24: Ollama answers 400 to reasoning_effort for llama3.2, so Write,
    Translate and Tidy, which set their own, failed on it every time."""
    asked = []

    def answer(request):
        body = json.loads(request.content)
        asked.append("reasoning_effort" in body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": {"message": "does not support thinking"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "done"}}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))

    async def ours():
        return client

    monkeypatch.setattr(llm_service, "get_client", ours)
    monkeypatch.setattr(llm_service, "MODEL_ACCESS_KEY", "local")
    monkeypatch.setattr(llm_service, "_TAKES_NO_EFFORT", set())
    assert await llm_service._chat_once("hello", reasoning_effort="low", model="llama3.2:3b") == "done"
    assert await llm_service._chat_once("again", reasoning_effort="low", model="llama3.2:3b") == "done"
    assert asked == [True, False, False]        # learned once, then not tried again
