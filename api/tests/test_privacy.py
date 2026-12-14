"""The privacy filter (api/privacy.py), step 6 part 2.

The known-answer set below is the measure: every detail in it must be caught,
and every lookalike in it (amounts, dates, reference numbers, a failed
checksum) must be left alone, because hiding those would hurt answers.
"""
import pytest
from fastapi import HTTPException

from api import addon, privacy
from api.services import llm_service

pytestmark = pytest.mark.asyncio(loop_scope="session")

ALL = privacy.Policy.from_values({"terms": ["Bolanle Okonkwo", "Acme"], "patterns": ["PT-######"]})

# (text, kind) for details that must be caught.
MUST_CATCH = [
    ("4111 1111 1111 1111", "card"), ("5500-0000-0000-0004", "card"), ("378282246310005", "card"),
    ("GB82 WEST 1234 5698 7654 32", "bank"), ("DE89370400440532013000", "bank"),
    ("FR1420041010050500013M02606", "bank"),
    ("123-45-6789", "gov_id"), ("046 454 286", "gov_id"), ("AB 12 34 56 C", "gov_id"), ("AB123456C", "gov_id"),
    ("ada.okafor@clinic.example.ca", "email"), ("x+tag@mail.co.uk", "email"),
    ("(613) 555-0142", "phone"), ("613-555-0142", "phone"), ("+1 613 555 0142", "phone"),
    ("+44 20 7946 0958", "phone"), ("+234 803 123 4567", "phone"), ("+33 1 42 68 53 00", "phone"),
    ("Bolanle Okonkwo", "term"), ("ACME", "term"), ("PT-123456", "pattern"),
]
# Lookalikes that must be left alone.
MUST_LEAVE = [
    "$12,088.24", "-62.65", "412.50", "2026-12-12", "31 Dec. 2025", "TX100001", "Invoice 2025-0042",
    "4111 1111 1111 1112",          # card number with a bad checksum
    "GB82 WEST 1234 5698 7654 33",  # IBAN with bad check digits
    "123 456 789",                  # fails the SIN checksum
    "Room 101, ext. 4567", "ISO 9001:2015", "5551234", "1 800 2000",
    "Acmeville", "PT-12345", "version 1.2.3.4", "134 °C for 3 minutes",
    # Wrongly caught in the first measurement on 8,888 stored passages:
    "ISBN 9781513560298", ".057 | 1173650 1173658", "CS 258389A",
]


@pytest.mark.parametrize("text, kind", MUST_CATCH)
def test_every_known_detail_is_caught(text, kind):
    found = privacy.scan(f"Call about {text} today.", ALL)
    assert [k for _, _, k in found] == [kind], (text, found)


@pytest.mark.parametrize("text", MUST_LEAVE)
def test_lookalikes_are_left_alone(text):
    assert privacy.scan(f"Note: {text} here.", ALL) == [], text


def test_placeholders_are_numbered_consistently_and_restored():
    masker = privacy.Masker(ALL)
    sent = masker.mask("Card 4111 1111 1111 1111 and 5500-0000-0000-0004, again 4111 1111 1111 1111. "
                       "Email ADA@x.example.com or ada@x.example.com.")
    assert "4111" not in sent and "@" not in sent
    assert sent.count("[CARD 1]") == 2 and "[CARD 2]" in sent and sent.count("[EMAIL 1]") == 2
    assert masker.unmask("Use [card 2] then [CARD 1]; write to [EMAIL 1]. [CARD 9] stays.") == \
        "Use 5500-0000-0000-0004 then 4111 1111 1111 1111; write to ADA@x.example.com. [CARD 9] stays."
    assert masker.counts == {"card": 3, "email": 2}
    # Models drop the brackets; only this call's placeholders come back.
    assert masker.unmask("CARD 2, email 1, PHONE 1.") == "5500-0000-0000-0004, ADA@x.example.com, PHONE 1."
    assert masker.unmask("Pay with [CARD\u202f2] or CARD\u00a02.") == "Pay with 5500-0000-0000-0004 or 5500-0000-0000-0004."


def test_off_kinds_are_not_touched_and_plain_masking_has_no_numbers():
    policy = privacy.Policy.from_values({"email": "off"})
    assert privacy.scan("a@b.example.com", policy) == []
    assert privacy.mask_plain("pay 4111 1111 1111 1111 or 5500-0000-0000-0004", ALL) == "pay [CARD] or [CARD]"


def test_a_streamed_reply_is_restored_even_when_a_placeholder_is_split():
    masker = privacy.Masker(ALL)
    masker.mask("Call (613) 555-0142.")

    class Sink:
        def __init__(self): self.out = []
        def text(self, piece): self.out.append(piece)
        def reset(self): self.out.clear()

    sink = Sink()
    wrapped = privacy.UnmaskingSink(sink, masker)
    for piece in ["Call ", "[PHO", "NE 1", "] now [", "not a holder] ok"]:
        wrapped.text(piece)
    wrapped.flush()
    assert "".join(sink.out) == "Call (613) 555-0142 now [not a holder] ok"


def test_local_services_are_recognised():
    for url in ("http://localhost:11434/v1", "http://ollama:11434", "http://192.168.1.20/v1", "http://10.0.0.5",
                "http://model.local/v1", ""):
        assert privacy.is_local(url), url
    for url in ("https://inference.do-ai.run/v1", "https://api.openai.com/v1", "http://8.8.8.8"):
        assert not privacy.is_local(url), url


@pytest.fixture(autouse=True)
def _owner_is_admin(monkeypatch):
    """Settings for the whole install belong to its owners and admins. A test
    company is not the install's own, so say who is admin here."""
    real = addon.Context.is_install_admin

    async def admin(self):
        return self.user_id in _ADMINS or await real(self)

    monkeypatch.setattr(addon.Context, "is_install_admin", admin)


_ADMINS = set()


async def _set(store, owner, values):
    _ADMINS.add(owner)
    ctx = addon.Context(user_id=owner, language=None, device=addon.Device(kind="desktop"), store=store)
    await addon.settings.put(ctx, privacy.SETTING_ADDON, privacy.SETTING_KEY, values)
    privacy.forget()


async def test_the_model_never_sees_hidden_details_and_the_reply_gets_them_back(store, tenant, monkeypatch):
    sent = []

    async def fake_once(prompt, max_tokens=800, reasoning_effort=None, model=None):
        sent.append(prompt)
        return "Charge it to [CARD 1] and tell [NAME 1]."

    monkeypatch.setattr(llm_service, "_chat_once", fake_once)
    monkeypatch.setattr(privacy, "_store", store)
    try:
        await _set(store, tenant.owner, {"chat": True, "terms": ["Bolanle Okonkwo"]})
        reply = await llm_service.gradient_chat("Bolanle Okonkwo paid with 4111 1111 1111 1111.")
        assert "4111" not in sent[0] and "Bolanle" not in sent[0]
        assert reply == "Charge it to 4111 1111 1111 1111 and tell Bolanle Okonkwo."

        await _set(store, tenant.owner, {"chat": False})
        await llm_service.gradient_chat("Bolanle Okonkwo paid with 4111 1111 1111 1111.")
        assert "4111" in sent[1]
    finally:
        await _set(store, tenant.owner, None)
        monkeypatch.setattr(privacy, "_store", None)
        privacy.forget()


async def test_refused_kinds_stop_a_persons_words_before_anything_is_sent(store, tenant, monkeypatch):
    monkeypatch.setattr(privacy, "_store", store)
    try:
        await _set(store, tenant.owner, {"chat": True, "gov_id": "refuse"})
        with pytest.raises(HTTPException) as refused:
            await privacy.check_words("What is the file for 123-45-6789?")
        assert refused.value.status_code == 422
        assert "government ID" in refused.value.detail and "123-45" not in refused.value.detail
        await privacy.check_words("What is the file for 4111 1111 1111 1111?")  # hide, not refuse
    finally:
        await _set(store, tenant.owner, None)
        monkeypatch.setattr(privacy, "_store", None)
        privacy.forget()


async def test_only_admins_see_and_change_privacy_settings(store, tenant, monkeypatch):
    from api.routes.privacy_settings import get_privacy, preview_privacy, put_privacy

    monkeypatch.setattr(privacy, "_store", store)  # as the app does at start

    _ADMINS.add(tenant.owner)
    owner = addon.Context(user_id=tenant.owner, language=None, device=addon.Device(kind="desktop"), store=store)
    staff = addon.Context(user_id=await tenant.member("privacy-staff"), language=None,
                          device=addon.Device(kind="desktop"), store=store)
    for call in (get_privacy(staff), put_privacy({"chat": True}, staff), preview_privacy({"text": "x"}, staff)):
        with pytest.raises(HTTPException) as no:
            await call
        assert no.value.status_code == 403
    with pytest.raises(HTTPException) as bad:
        await put_privacy({"card": "sometimes"}, owner)
    assert bad.value.status_code == 422
    shown = await preview_privacy({"text": "Patient PT-123456, call 613-555-0142",
                                   "values": {"patterns": ["PT-######"], "phone": "refuse"}}, owner)
    assert shown["sent"] == "Patient [NUMBER 1], call [PHONE 1]"
    assert [(f["kind"], f["action"]) for f in shown["found"]] == [("pattern", "hide"), ("phone", "refuse")]
    try:
        saved = await put_privacy({"terms": ["Acme"], "email": "off"}, owner)
        assert saved["values"]["terms"] == ["Acme"] and saved["values"]["email"] == "off"
        assert (await get_privacy(owner))["values"]["card"] == "hide"
    finally:
        await _set(store, tenant.owner, None)
        monkeypatch.setattr(privacy, "_store", None)
        privacy.forget()


async def test_the_agents_model_calls_are_filtered(monkeypatch):
    """The agents call the provider themselves, not through llm_service."""
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langchain_openai import ChatOpenAI

    from api.agents.chat_models import _private_chat_openai

    sent = []

    async def provider(self, messages, stop=None, run_manager=None, **kwargs):
        sent.extend(messages)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(
            "Looking for [EMAIL\u202f1].",
            tool_calls=[{"id": "2", "name": "search", "args": {"queries": ["letters to [EMAIL 1]"]}}]))])

    async def on():
        return privacy.Masker(ALL)

    async def nothing(counts):
        pass

    monkeypatch.setattr(ChatOpenAI, "_agenerate", provider)
    monkeypatch.setattr(privacy, "for_chat", on)
    monkeypatch.setattr(privacy, "count", nothing)
    reply = await _private_chat_openai()(model="m", api_key="unused").ainvoke([
        HumanMessage("What did we send ada.okafor@clinic.example.ca?"),
        AIMessage("", tool_calls=[{"id": "1", "name": "search", "args": {"query": "ada.okafor@clinic.example.ca"}}]),
        ToolMessage("Card 4111 1111 1111 1111, phone (613) 555-0142", tool_call_id="1"),
    ])
    out = str([(m.content, getattr(m, "tool_calls", None)) for m in sent])
    for secret in ("ada.okafor", "4111", "555-0142"):
        assert secret not in out
    assert reply.content == "Looking for ada.okafor@clinic.example.ca."
    assert reply.tool_calls[0]["args"] == {"queries": ["letters to ada.okafor@clinic.example.ca"]}
