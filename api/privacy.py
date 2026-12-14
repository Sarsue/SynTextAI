"""The privacy filter: personal details are hidden before text leaves the install.

Step 6 part 2 of add-on contract v1 (Osas, 2026-12-12: "build the PII layer but
user must be able to tune and configure it, it cant be all in code").

WHERE IT SITS. At the five places text goes to an outside AI service
(services/llm_service.py gradient_chat, stream_chat and the embedding calls,
query/retrieval.py rerank, and agents/chat_models.py for the agents), so answers, Write, Tidy and every add-on are
covered without knowing it exists. It does nothing when that service runs on
the install itself (a local model), unless an admin turns it on anyway.

WHAT IT DOES.
- Chat: each detail becomes a placeholder, [CARD 1], [EMAIL 2], before the text
  is sent, and the reply has the real values put back. The model never sees
  them; the person never sees the placeholders.
- Indexing (embeddings) and reranking: details become [CARD], [EMAIL]. Nothing
  comes back to restore; a vector does not need the number.
- Refuse: a kind set to "refuse" stops a person's own words (a question, a
  Write request, a tool's form) before anything is sent, with a plain message.
  The company's own documents are never refused, only hidden: refusing them
  would make the documents unanswerable.

WHAT IS CODE AND WHAT IS A SETTING. How to recognise a card number (with its
checksum), a bank account (IBAN, with its check digits), a government ID, an
email address and a phone number is code. Everything else is the admin's, in
Settings > Privacy, stored in addon_settings (addon "syntext", key "privacy"):
where it applies, which kinds, hide or refuse for each, the company's own
words to hide (client names) and its own number formats ("PT-######").

COUNTS, NOT CONTENTS. How many details of each kind were hidden, per day, in
Redis for 35 days. The details themselves are never stored or logged.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

KINDS = ("card", "bank", "gov_id", "email", "phone", "term", "pattern")
LABELS = {"card": "CARD", "bank": "BANK", "gov_id": "ID", "email": "EMAIL", "phone": "PHONE",
          "term": "NAME", "pattern": "NUMBER"}
NAMES = {"card": "a card number", "bank": "a bank account number", "gov_id": "a government ID number",
         "email": "an email address", "phone": "a phone number", "term": "a word your company hides",
         "pattern": "a number your company hides"}
ACTIONS = ("hide", "refuse", "off")

# Settings > Privacy draws this, with the same field kinds tools use.
SCHEMA = {
    "type": "object",
    "properties": {
        "chat": {"type": "boolean", "title": "Hide details from the AI model's questions and answers"},
        "indexing": {"type": "boolean", "title": "Hide details when documents are read for search"},
        "card": {"type": "string", "title": "Card numbers", "enum": list(ACTIONS)},
        "bank": {"type": "string", "title": "Bank account numbers (IBAN)", "enum": list(ACTIONS)},
        "gov_id": {"type": "string", "title": "Government ID numbers",
                   "description": "US Social Security, Canadian Social Insurance and UK National Insurance numbers.",
                   "enum": list(ACTIONS)},
        "email": {"type": "string", "title": "Email addresses", "enum": list(ACTIONS)},
        "phone": {"type": "string", "title": "Phone numbers", "enum": list(ACTIONS)},
        "terms": {"type": "array", "title": "Your own words to hide", "items": {"type": "string", "maxLength": 100},
                  "maxItems": 200, "description": "One per line. Client names, project names. Whole words, any case."},
        "terms_action": {"type": "string", "title": "For your own words", "enum": list(ACTIONS)},
        "patterns": {"type": "array", "title": "Your own number formats", "items": {"type": "string", "maxLength": 40},
                     "maxItems": 50,
                     "description": "One per line. # is a digit, A is a letter, * is either. PT-###### "
                                    "hides patient numbers like PT-123456."},
        "patterns_action": {"type": "string", "title": "For your own number formats", "enum": list(ACTIONS)},
    },
}

DEFAULTS: Dict[str, Any] = {
    "chat": True, "indexing": True,
    "card": "hide", "bank": "hide", "gov_id": "hide", "email": "hide", "phone": "hide",
    "terms": [], "terms_action": "hide", "patterns": [], "patterns_action": "hide",
}

SETTING_ADDON, SETTING_KEY = "syntext", "privacy"
CACHE_SECONDS = 15
COUNT_DAYS = 35


# --- Recognising details --------------------------------------------------------------------------------------

def _luhn(digits: str) -> bool:
    total, double = 0, False
    for ch in reversed(digits):
        n = int(ch)
        if double:
            n = n * 2 - 9 if n * 2 > 9 else n * 2
        total += n
        double = not double
    return total % 10 == 0


def _iban_ok(value: str) -> bool:
    compact = re.sub(r"\s", "", value).upper()
    if not 15 <= len(compact) <= 34:
        return False
    moved = compact[4:] + compact[:4]
    try:
        return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1
    except ValueError:
        return False


# Card numbers in the shapes they are written: 15 or 16 digits together, in
# fours (4-4-4-4), or Amex's 4-6-5, starting 2 to 6. Measured 2026-12-12 on
# 8,888 stored passages: a looser "13 to 19 digits with a good checksum" also
# caught a book's ISBN and two part numbers written side by side.
_CARD = re.compile(r"(?<![\w-])(?:[2-6]\d{14,15}|[2-6]\d{3}([ -])\d{4}\1\d{4}\1\d{4}|3\d{3}([ -])\d{6}\2\d{5})(?![\w-])")
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?(?![A-Za-z0-9])")
_SSN = re.compile(r"(?<![\w-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\w-])")
_SIN = re.compile(r"(?<![\w-])\d{3}[ -]\d{3}[ -]\d{3}(?![\w-])")
# UK National Insurance numbers, written AB123456C or AB 12 34 56 C. Not
# "CS 258389A", a part number in the same measurement: letters, a space, then
# six digits together is how parts are numbered, not people.
_NINO = re.compile(r"(?<![A-Za-z0-9])[A-CEGHJ-PR-TW-Z]{2}(?:\d{6}| \d{2} \d{2} \d{2} )[A-D](?![A-Za-z0-9])")
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])")
# North American numbers in their usual shapes, and international numbers that
# start with +. A bare run of digits is not a phone number: amounts, dates and
# reference numbers look like that, and hiding them would hurt answers.
_PHONE = re.compile(
    r"(?<![\w+])(?:\+1[ .-]?)?(?:\(\d{3}\) ?|\d{3}[ .-])\d{3}[ .-]\d{4}(?![\w-])"
    r"|(?<![\w+])\+\d{1,3}(?:[ .-]?\(?\d{1,4}\)?){2,5}(?![\w-])")


def _pattern(spec: str) -> Optional[re.Pattern]:
    """An admin's format, "PT-######", as a regex. # digit, A letter, * either."""
    spec = (spec or "").strip()
    if len(spec) < 3 or not any(c in "#A*" for c in spec):
        return None
    parts = []
    for ch in spec:
        parts.append(r"\d" if ch == "#" else r"[A-Za-z]" if ch == "A" else r"[A-Za-z0-9]" if ch == "*"
                     else re.escape(ch))
    return re.compile(r"(?<![A-Za-z0-9])" + "".join(parts) + r"(?![A-Za-z0-9])")


@dataclass
class Policy:
    chat: bool = True
    indexing: bool = True
    actions: Dict[str, str] = field(default_factory=dict)
    terms: List[str] = field(default_factory=list)
    patterns: List[re.Pattern] = field(default_factory=list)

    @classmethod
    def from_values(cls, values: Dict[str, Any]) -> "Policy":
        v = {**DEFAULTS, **{k: x for k, x in (values or {}).items() if k in DEFAULTS}}
        actions = {k: (v[k] if v[k] in ACTIONS else "hide") for k in ("card", "bank", "gov_id", "email", "phone")}
        actions["term"] = v["terms_action"] if v["terms_action"] in ACTIONS else "hide"
        actions["pattern"] = v["patterns_action"] if v["patterns_action"] in ACTIONS else "hide"
        terms = sorted({t.strip() for t in v["terms"] if isinstance(t, str) and len(t.strip()) >= 2},
                       key=len, reverse=True)
        patterns = [p for p in (_pattern(s) for s in v["patterns"] if isinstance(s, str)) if p]
        return cls(bool(v["chat"]), bool(v["indexing"]), actions, terms, patterns)

    def active(self, kind: str) -> bool:
        return self.actions.get(kind, "off") != "off"


def scan(text: str, policy: Policy) -> List[Tuple[int, int, str]]:
    """(start, end, kind) for every detail the policy looks for, no overlaps,
    longest first where two overlap."""
    if not text:
        return []
    found: List[Tuple[int, int, str]] = []

    def add(kind, matches, check=None):
        if not policy.active(kind):
            return
        for m in matches:
            if check is None or check(m.group(0)):
                found.append((m.start(), m.end(), kind))

    add("card", _CARD.finditer(text), lambda v: _luhn(re.sub(r"\D", "", v)) and len(set(re.sub(r"\D", "", v))) > 1)
    add("bank", _IBAN.finditer(text), _iban_ok)
    add("gov_id", _SSN.finditer(text))
    add("gov_id", _SIN.finditer(text), lambda v: _luhn(re.sub(r"\D", "", v)))
    add("gov_id", _NINO.finditer(text))
    add("email", _EMAIL.finditer(text))
    add("phone", _PHONE.finditer(text), lambda v: len(re.sub(r"\D", "", v)) >= 10)
    if policy.active("term") and policy.terms:
        words = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(t) for t in policy.terms) + r")(?!\w)", re.IGNORECASE)
        add("term", words.finditer(text))
    if policy.active("pattern"):
        for p in policy.patterns:
            add("pattern", p.finditer(text))

    found.sort(key=lambda f: (f[0], -(f[1] - f[0])))
    out: List[Tuple[int, int, str]] = []
    for item in found:
        if out and item[0] < out[-1][1]:
            continue
        out.append(item)
    return out


class Masker:
    """Hides details in what is sent and puts them back in what comes back.

    One per model call: [CARD 1] is the same card everywhere in that call, so
    the model can still tell two cards apart and refer to them.
    """

    def __init__(self, policy: Policy):
        self.policy = policy
        self.by_value: Dict[Tuple[str, str], str] = {}
        self.by_placeholder: Dict[str, str] = {}
        self.counts: Dict[str, int] = {}

    def mask(self, text: str) -> str:
        spans = scan(text, self.policy)
        if not spans:
            return text
        out, at = [], 0
        for start, end, kind in spans:
            value = text[start:end]
            key = (kind, value.lower() if kind in ("term", "email") else value)
            holder = self.by_value.get(key)
            if holder is None:
                n = sum(1 for k in self.by_value if k[0] == kind) + 1
                holder = f"[{LABELS[kind]} {n}]"
                self.by_value[key] = holder
                self.by_placeholder[holder.lower()] = value
            self.counts[kind] = self.counts.get(kind, 0) + 1
            out += [text[at:start], holder]
            at = end
        out.append(text[at:])
        return "".join(out)

    # The brackets are optional: measured 2026-12-12 with gpt-oss-20b, a reply
    # wrote "NAME 1, PHONE 1, EMAIL 1" for "[NAME 1]..." 3 times out of 3. Only
    # placeholders this call made are put back, so "PHONE 2" in a reply that
    # never had a second phone stays as written.
    # Any kind of space: gpt-oss writes a narrow one (U+202F) before a number, and
    # people who asked for a phone number were shown "[PHONE 1]" (2026-12-14).
    _HOLDER = re.compile(r"\[?\b(" + "|".join(LABELS.values()) + r")[\s\u2010\u2011-]+(\d+)\b\]?", re.IGNORECASE)

    NOTE = ("\n\n(Some details above are hidden as placeholders such as [NAME 1]. Where you need one, "
            "copy the placeholder exactly as written, with its square brackets.)")

    def unmask(self, text: str) -> str:
        if not self.by_placeholder or not text:
            return text

        def back(m: re.Match) -> str:
            value = self.by_placeholder.get(f"[{m.group(1)} {m.group(2)}]".lower())
            return value if value is not None else m.group(0)
        return self._HOLDER.sub(back, text)

    def prompt(self, text: str) -> str:
        """mask(), plus one line asking the model to copy placeholders as they
        are, only when something was hidden."""
        masked = self.mask(text)
        return masked + self.NOTE if masked != text else masked


def mask_plain(text: str, policy: Policy, counts: Optional[Dict[str, int]] = None) -> str:
    """Hide details as [CARD], [EMAIL]: for text that is not read back
    (embeddings, reranking). The same detail always becomes the same word, so
    a question and a passage that both hold a card number still match."""
    spans = scan(text, policy)
    if not spans:
        return text
    out, at = [], 0
    for start, end, kind in spans:
        out += [text[at:start], f"[{LABELS[kind]}]"]
        at = end
        if counts is not None:
            counts[kind] = counts.get(kind, 0) + 1
    out.append(text[at:])
    return "".join(out)


class UnmaskingSink:
    """Wraps a streaming sink so placeholders split across chunks are restored.

    Holds back text from an unclosed "[" until its "]" arrives (or it is too
    long to be a placeholder), then passes everything on restored.
    """

    def __init__(self, sink: Any, masker: Masker):
        self._sink, self._masker, self._held = sink, masker, ""

    def text(self, chunk: str) -> None:
        self._held += chunk or ""
        cut = self._held.rfind("[")
        if cut != -1 and "]" not in self._held[cut:] and len(self._held) - cut <= 16:
            ready, self._held = self._held[:cut], self._held[cut:]
        else:
            ready, self._held = self._held, ""
        if ready:
            self._sink.text(self._masker.unmask(ready))

    def flush(self) -> None:
        if self._held:
            self._sink.text(self._masker.unmask(self._held))
            self._held = ""

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sink, name)


# --- Where the policy comes from -------------------------------------------------------------------------------

_store = None
_cache: Tuple[float, Optional[Policy]] = (0.0, None)


def use_store(store: Any) -> None:
    """Called once by the app and the worker. Without it (scripts, evals) the
    filter is off, so nothing outside a running install changes."""
    global _store, _cache
    _store, _cache = store, (0.0, None)


def forget() -> None:
    """Drop the cached policy, after an admin saves a change."""
    global _cache
    _cache = (0.0, None)


async def stored_values() -> Dict[str, Any]:
    if _store is None:
        return {}
    from sqlalchemy import text

    async with _store.file_repo.get_async_session() as session:
        row = (await session.execute(
            text("SELECT value FROM addon_settings WHERE addon = :a AND key = :k AND workspace_id IS NULL"),
            {"a": SETTING_ADDON, "k": SETTING_KEY})).first()
    return dict(row[0]) if row and isinstance(row[0], dict) else {}


async def policy() -> Optional[Policy]:
    """The install's policy, or None when the filter is not running here."""
    global _cache
    if _store is None:
        return None
    at, cached = _cache
    if cached is not None and time.monotonic() - at < CACHE_SECONDS:
        return cached
    try:
        values = await stored_values()
    except Exception as exc:  # the database being slow must not stop answers
        logger.warning("Privacy settings could not be read (%s); using the last ones or the defaults",
                       type(exc).__name__)
        values = None
    found = cached if values is None and cached is not None else Policy.from_values(values or {})
    if values is not None and "chat" not in values:
        found.chat = not is_local(os.getenv("INFERENCE_BASE_URL", "https://inference.do-ai.run/v1"))
    if values is not None and "indexing" not in values:
        found.indexing = not is_local(os.getenv("DO_EMBEDDINGS_URL", ""))
    _cache = (time.monotonic(), found)
    return found


def is_local(url: str) -> bool:
    """True when an AI service runs on this install or its private network, so
    text sent to it never leaves. Unset counts as local: nothing is sent."""
    host = (urlparse(url).hostname or "").lower() if url else ""
    if not host or host == "localhost" or host.endswith(".local") or host.endswith(".localhost") or "." not in host:
        return True  # localhost, a docker service name like "ollama"
    try:
        address = ipaddress.ip_address(host)
        return address.is_private or address.is_loopback
    except ValueError:
        return False


# --- Used at the boundaries --------------------------------------------------------------------------------------

async def for_chat() -> Optional[Masker]:
    found = await policy()
    return Masker(found) if found is not None and found.chat else None


async def for_indexing() -> Optional[Policy]:
    found = await policy()
    return found if found is not None and found.indexing else None


async def check_words(text: str) -> None:
    """Refuse a person's own words that hold a kind the company refuses to send.

    Asked where a person's words enter (a question, a Write request, a tool's
    form). Says which kind, never the detail."""
    found = await policy()
    if found is None or not found.chat or not text:
        return
    refused = [kind for _, _, kind in scan(text, found) if found.actions.get(kind) == "refuse"]
    if refused:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(f"This includes {NAMES[refused[0]]}. Your company's privacy settings do not allow "
                    f"sending that to the AI model. Remove it and try again."))


async def count(counts: Dict[str, int]) -> None:
    """Add to today's counts. Never raises: a count is not worth an answer."""
    if not counts:
        return
    try:
        from api.core import events

        client = await events._get_client()
        if client is None:
            return
        key = f"privacy:hidden:{dt.date.today().isoformat()}"
        pipe = client.pipeline()
        for kind, n in counts.items():
            pipe.hincrby(key, kind, int(n))
        pipe.expire(key, COUNT_DAYS * 86400)
        await pipe.execute()
    except Exception as exc:
        logger.debug("Privacy count not recorded: %s", type(exc).__name__)


async def counts(days: int = 7) -> Dict[str, int]:
    """Details hidden in the last `days` days, by kind."""
    total: Dict[str, int] = {}
    try:
        from api.core import events

        client = await events._get_client()
        if client is None:
            return total
        for back in range(days):
            day = (dt.date.today() - dt.timedelta(days=back)).isoformat()
            for kind, n in (await client.hgetall(f"privacy:hidden:{day}") or {}).items():
                total[kind] = total.get(kind, 0) + int(n)
    except Exception as exc:
        logger.debug("Privacy counts not read: %s", type(exc).__name__)
    return total


def preview(text: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """What a policy would do to some text: for the test box in Settings."""
    found = Policy.from_values(values)
    spans = scan(text or "", found)
    masker = Masker(found)
    return {
        "sent": masker.mask(text or ""),
        "found": [{"kind": kind, "action": found.actions.get(kind, "hide"), "start": s, "end": e}
                  for s, e, kind in spans],
    }
