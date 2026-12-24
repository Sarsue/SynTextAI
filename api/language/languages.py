"""Which languages SyntextAI supports, and what covers each one, in one place.

WHY THIS EXISTS

SyntextAI is multilingual from day one (Osas, 2026-12-05). A language is only
supported when EVERY part of the pipeline that touches text covers it: reading
a born-digital PDF, OCR of a scan, the embedding model, exact-word search, the
answer model, translation, telling which language a document is in, and the
interface. One part missing and the language is broken for somebody, quietly:
audited 2026-12-05, production OCR'd scans with English only (Chinese came back
21% right), and indexed every document with Postgres's English word rules.

So each language below records, per component, what serves it and how we know.
api/tests/test_language_coverage.py fails the build when:

- a language in SUPPORTED has any component not READY;
- a route names something that does not exist: a Postgres text search config
  or RapidOCR language that the installed version lacks, or (for a READY route)
  a Tesseract language pack not installed in the image;
- a language in SUPPORTED has no questions in evals/multilingual_benchmark.yaml.

Adding a language means filling every column with something real. A package's
own claim ("100+ languages") is CLAIMED, not READY: READY means we measured it
on our data or it is the code path production runs and has been measured.

This is about documents and questions. The Settings menu of answer languages
(language/answer_language.py) is a separate, wider claim about what the answer
model can write; every SUPPORTED language must be in it.

    python -m api.language.languages      # print the coverage table
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

READY = "ready"      # production does it, and we measured it
CLAIMED = "claimed"  # the package says so, or measured but not wired in
MISSING = "missing"  # nothing does it

COMPONENTS = (
    "text",            # born-digital PDF text (pypdfium2 under Docling)
    "ocr",             # scanned pages
    "embeddings",      # meaning search (Qwen3-Embedding-0.6B)
    "keyword_search",  # exact-word search (Postgres text search config)
    "answers",         # the answer model writing in it
    "translation",     # to and from English
    "detection",       # knowing a document is in it
    "interface",       # menus and buttons
)

# Postgres 16 built-in text search configs (`select cfgname from pg_ts_config`
# on the dev database, 2026-12-05). Chinese, Japanese, Korean, Thai and
# Vietnamese have none. Chinese and Japanese are split first, each its own way
# (public.cjk_pairs, migration 20261214_japanese_words); Korean and Vietnamese
# have spaces and go by whole words.
POSTGRES_CONFIGS = frozenset({
    "arabic", "armenian", "basque", "catalan", "danish", "dutch", "english",
    "finnish", "french", "german", "greek", "hindi", "hungarian", "indonesian",
    "irish", "italian", "lithuanian", "nepali", "norwegian", "portuguese",
    "romanian", "russian", "serbian", "simple", "spanish", "swedish", "tamil",
    "turkish", "yiddish",
})


@dataclass(frozen=True)
class Coverage:
    status: str
    route: Optional[str] = None  # what serves it, e.g. "postgres:french", "rapidocr:cyrillic"
    evidence: str = ""           # the measurement, or why it is not ready


def _c(status, route=None, evidence=""):
    return Coverage(status, route, evidence)


@dataclass(frozen=True)
class Language:
    code: str   # ISO 639-1, as the benchmarks' `language` field
    name: str   # as language/answer_language.SUPPORTED_LANGUAGES spells it
    text: Coverage
    ocr: Coverage
    embeddings: Coverage
    keyword_search: Coverage
    answers: Coverage
    translation: Coverage
    detection: Coverage
    interface: Coverage

    def gaps(self) -> List[str]:
        return [c for c in COMPONENTS if getattr(self, c).status != READY]


# Shared facts, so one measurement is stated once.
_QWEN3 = _c(CLAIMED, "qwen3-embedding:0.6b", "model card: 100+ languages; multilingual_benchmark pending")
_TRANSLATED = _c(READY, "qwen3.8-flash", "2026-12-23, six GDPR articles from English against the official text, chrF fr 86.0, es 85.5, de 83.5 "
                                          "(a wrong article scores about 49), every number kept")
_TRANSLATES = _c(CLAIMED, "qwen3.8-flash", "api/builtin/translate.py offers it; quality not measured in this language")
_DETECTED = _c(READY, "py3langid", "2026-12-05: 24/24 benchmark documents in eleven languages named right")
_NO_INTERFACE = _c(MISSING, None, "interface strings are English only")
_TEXT_CLAIMED = _c(CLAIMED, "pypdfium2", "Unicode text layer; multilingual_benchmark pending")
_OCR_LATIN = _c(READY, "rapidocr:default", "2026-12-05 through the reader, clean/poor scans: es 0.97/0.97, fr 0.95/0.96 (Tesseract eng 0.97/0.83, 0.94/0.86)")
_KW_MEASURED = "2026-12-05, keyword arm alone on multilingual_benchmark: answer page in top 10 for 27/44 questions, 17/44 with English rules for all"
_OCR_SCAN_MEASURED = "2026-12-05 through the reader, clean/poor scan character F1: 0.97/0.97 (Tesseract eng 0.97/0.91)"
_MMMLU = "gpt-oss-120b model card: MMMLU (14 languages) average 81.3; not measured on our set"

LANGUAGES: Dict[str, Language] = {l.code: l for l in (
    Language(
        "en", "English",
        text=_c(READY, "pypdfium2", "HVAC and citation benchmarks"),
        ocr=_c(READY, "rapidocr:default", _OCR_SCAN_MEASURED),
        embeddings=_c(READY, "qwen3-embedding:0.6b", "retrieval_check HVAC 17/20, citation 18/27, local = cloud vectors"),
        keyword_search=_c(READY, "postgres:english", "HVAC and citation benchmarks; keyword results unchanged by per-language indexing (31/31 identical)"),
        answers=_c(READY, "gpt-oss-120b", "citation and HVAC answer benchmarks"),
        translation=_c(READY, None, "the base language: nothing to translate"),
        detection=_DETECTED,
        interface=_c(READY, None, "interface strings are English"),
    ),
    Language(
        "fr", "French", text=_TEXT_CLAIMED, ocr=_OCR_LATIN, embeddings=_QWEN3,
        keyword_search=_c(READY, "postgres:french", _KW_MEASURED),
        answers=_c(CLAIMED, "gpt-oss-120b", _MMMLU),
        translation=_TRANSLATED, detection=_DETECTED, interface=_NO_INTERFACE,
    ),
    Language(
        "es", "Spanish", text=_TEXT_CLAIMED, ocr=_OCR_LATIN, embeddings=_QWEN3,
        keyword_search=_c(READY, "postgres:spanish", _KW_MEASURED),
        answers=_c(CLAIMED, "gpt-oss-120b", _MMMLU),
        translation=_TRANSLATED, detection=_DETECTED, interface=_NO_INTERFACE,
    ),
    Language(
        "pt", "Portuguese", text=_TEXT_CLAIMED,
        ocr=_c(READY, "rapidocr:default", "2026-12-05 through the reader, GDPR p52 clean/poor: 0.99/0.97 (Tesseract eng 0.96/0.73)"),
        embeddings=_QWEN3,
        keyword_search=_c(READY, "postgres:portuguese", _KW_MEASURED),
        answers=_c(CLAIMED, "gpt-oss-120b", _MMMLU),
        translation=_TRANSLATES, detection=_DETECTED, interface=_NO_INTERFACE,
    ),
    Language(
        "de", "German", text=_TEXT_CLAIMED,
        ocr=_c(READY, "rapidocr:default", "2026-12-05 through the reader, GDPR p52 clean/poor: 0.99/0.98 (Tesseract eng 0.97/0.65)"),
        embeddings=_QWEN3,
        keyword_search=_c(READY, "postgres:german", _KW_MEASURED),
        answers=_c(CLAIMED, "gpt-oss-120b", _MMMLU),
        translation=_TRANSLATED, detection=_DETECTED, interface=_NO_INTERFACE,
    ),
    Language(
        "it", "Italian", text=_TEXT_CLAIMED,
        ocr=_c(READY, "rapidocr:default", "2026-12-05 through the reader, GDPR p52 clean/poor: 0.98/0.99 (Tesseract eng 0.98/0.64)"),
        embeddings=_QWEN3,
        keyword_search=_c(READY, "postgres:italian", _KW_MEASURED),
        answers=_c(CLAIMED, "gpt-oss-120b", _MMMLU),
        translation=_TRANSLATES, detection=_DETECTED, interface=_NO_INTERFACE,
    ),
    Language(
        "nl", "Dutch", text=_TEXT_CLAIMED,
        ocr=_c(READY, "rapidocr:default", "2026-12-05 through the reader, GDPR p52 clean/poor: 0.99/0.95 (Tesseract eng 0.99/0.43)"),
        embeddings=_QWEN3,
        keyword_search=_c(READY, "postgres:dutch", _KW_MEASURED),
        answers=_c(CLAIMED, "gpt-oss-120b", "not in MMMLU; not measured"),
        translation=_TRANSLATES, detection=_DETECTED, interface=_NO_INTERFACE,
    ),
    Language(
        "vi", "Vietnamese", text=_TEXT_CLAIMED,
        ocr=_c(READY, "tesseract:vie", "2026-12-05 through the reader, Pub 1 clean/poor: 0.97/0.79 (Tesseract eng 0.70/0.63)"),
        embeddings=_QWEN3,
        keyword_search=_c(CLAIMED, "postgres:simple", "no Vietnamese config; 'simple' splits on spaces; multilingual_benchmark q27 rank 2 either way"),
        answers=_c(CLAIMED, "gpt-oss-120b", "not in MMMLU; not measured"),
        translation=_TRANSLATES, detection=_DETECTED, interface=_NO_INTERFACE,
    ),
    Language(
        "zh", "Chinese", text=_TEXT_CLAIMED,
        ocr=_c(READY, "rapidocr:default", "2026-12-05 through the reader, Pub 17 p3 clean/poor: 0.96/0.97 (Tesseract eng 0.21/0.21)"),
        embeddings=_QWEN3,
        keyword_search=_c(READY, "postgres:simple", "split into two-character pairs (public.cjk_pairs); 2026-12-05 keyword arm, 9 questions with Chinese either side: answer page in top 10 for 7, was 1 (jieba 5)"),
        answers=_c(CLAIMED, "gpt-oss-120b", _MMMLU),
        translation=_TRANSLATES, detection=_DETECTED, interface=_NO_INTERFACE,
    ),
    Language(
        "ru", "Russian", text=_TEXT_CLAIMED,
        ocr=_c(READY, "rapidocr:cyrillic", "2026-12-05 through the reader, Pub 1 clean/poor: 0.86/0.95 (Tesseract eng 0.08/0.08); numbers 0.73/0.67"),
        embeddings=_QWEN3,
        keyword_search=_c(READY, "postgres:russian", _KW_MEASURED),
        answers=_c(CLAIMED, "gpt-oss-120b", "not in MMMLU; not measured"),
        translation=_TRANSLATES, detection=_DETECTED, interface=_NO_INTERFACE,
    ),
)}

# Every component READY. Grows only as gaps close and are measured.
SUPPORTED: Tuple[str, ...] = ("en",)

# Agreed day-one target (2026-12-05). Japanese, Korean, Arabic and Hindi follow
# once their gaps (word splitting, Korean OCR, untested OCR models) are fixed.
TARGET: Tuple[str, ...] = ("en", "fr", "es", "pt", "de", "it", "nl", "zh", "ru", "vi")


# Postgres word rules for a detected language that is not in LANGUAGES yet:
# the built-in config of the same name. Unmeasured, but a Danish document
# stemmed as Danish beats it stemmed as English. Anything else gets 'simple'
# (lowercase, split on spaces and punctuation, no stemming, no stopwords).
_OTHER_POSTGRES_CONFIGS = {
    "ar": "arabic", "hy": "armenian", "eu": "basque", "ca": "catalan",
    "da": "danish", "fi": "finnish", "el": "greek", "hi": "hindi",
    "hu": "hungarian", "id": "indonesian", "ga": "irish", "lt": "lithuanian",
    "ne": "nepali", "no": "norwegian", "nb": "norwegian", "nn": "norwegian",
    "ro": "romanian", "sr": "serbian", "sv": "swedish", "ta": "tamil",
    "tr": "turkish", "yi": "yiddish",
}
# A document with no detected language keeps the rules every document had
# before detection, so nothing about it changes.
DEFAULT_POSTGRES_CONFIG = "english"


def language_name(code: Optional[str]) -> Optional[str]:
    """"French" for "fr"; None when the code is unknown or missing."""
    lang = LANGUAGES.get(code or "")
    return lang.name if lang else None


def postgres_config(code: Optional[str]) -> str:
    """The Postgres text search config a document in this language is indexed
    with (chunks.ts_config), and its questions are parsed with.

    From the registry's keyword_search route when the language has one,
    whatever its status: the route is what we index with, the status is how
    sure we are that it works.
    """
    if not code:
        return DEFAULT_POSTGRES_CONFIG
    lang = LANGUAGES.get(code)
    if lang is not None:
        route = lang.keyword_search.route or ""
        return route.split(":", 1)[1] if route.startswith("postgres:") else "simple"
    return _OTHER_POSTGRES_CONFIGS.get(code, "simple")


def all_postgres_configs() -> Tuple[str, ...]:
    """Every config postgres_config can return: keyword search parses the
    question once with each, so every chunk is matched by its own rules."""
    found = {DEFAULT_POSTGRES_CONFIG, "simple", *_OTHER_POSTGRES_CONFIGS.values()}
    found.update(postgres_config(c) for c in LANGUAGES)
    return tuple(sorted(found))


# How much of a document the detector reads. Measured 2026-12-05 on the 24
# benchmark documents (eleven languages, 1,343 pages): py3langid names every
# document right from its first 20,000 characters, in about 3 ms each.
DETECT_SAMPLE_CHARS = 20_000
# Below this many letters there is not enough prose to judge; the document
# stays unlabelled rather than guessed. A part number has none.
DETECT_MIN_LETTERS = 40


_identifier = None


def detect_language_scored(text: str) -> Tuple[Optional[str], float]:
    """detect_language with its probability (0-1, normalised over languages).

    The probability says whether the text is language at all: an OCR reading
    of a script the reader does not know comes back as letter soup, and
    measured 2026-12-05 the default RapidOCR reading of Russian scored 0.14-0.15
    and of Korean 0.51-0.54, against 0.98-1.00 for every page it can read
    (English, Spanish, French, Dutch, German, Vietnamese, Chinese, clean and
    poor). (None, 0.0) when there is too little text.
    """
    global _identifier
    sample = (text or "")[:DETECT_SAMPLE_CHARS]
    if sum(ch.isalpha() for ch in sample) < DETECT_MIN_LETTERS:
        return None, 0.0
    if _identifier is None:
        from py3langid import langid

        _identifier = langid.LanguageIdentifier.from_modelpath(
            str(langid.MODEL_DIR) + "/" + langid.MODEL_FILE, norm_probs=True
        )
    code, prob = _identifier.classify(sample)
    return (None, 0.0) if code in ("zxx", "und") else (code, float(prob))


def detect_language(text: str) -> Optional[str]:
    """The ISO 639-1 code of the language most of this text is written in.

    None when there is too little prose to tell (a scan with no text, a sheet
    of part numbers). The answer can be a language outside LANGUAGES: a Korean
    document is labelled 'ko' even though Korean is not a target yet, because
    the label says what the document is, not what we support.

    py3langid (BSD-3, 4.5 MB, model inside the package, no network) over
    lingua (Apache-2.0, 96 MB): both named all 24 benchmark documents right;
    page by page py3langid got 98.3%, lingua 99.5%, and every miss of either
    was a wiring diagram or a parts table with no sentences on it.
    """
    sample = (text or "")[:DETECT_SAMPLE_CHARS]
    if sum(ch.isalpha() for ch in sample) < DETECT_MIN_LETTERS:
        return None
    import py3langid  # loads its model on first use

    code, _ = py3langid.classify(sample)
    return None if code in ("zxx", "und") else code


# OCR: which reader a scanned page in a given language or script goes to.
#
# A route is "rapidocr:<PP-OCR language>" or "tesseract:<pack>". The registry's
# own ocr routes come first; these cover languages detected outside it, by the
# PP-OCR recognizer for their script. Unmeasured except Korean (0.68 clean,
# 0.56 poor through the reader, 2026-12-05: it merges two-column lines, see the
# overview), but each is the model built for that script, where the default
# model reads none of it (Cyrillic 0.11 character F1, Korean 0.04).
_OTHER_OCR_ROUTES = {
    "ja": "rapidocr:default",
    "uk": "rapidocr:cyrillic", "bg": "rapidocr:cyrillic", "be": "rapidocr:cyrillic",
    "sr": "rapidocr:cyrillic", "mk": "rapidocr:cyrillic", "kk": "rapidocr:cyrillic",
    "ky": "rapidocr:cyrillic", "mn": "rapidocr:cyrillic",
    "ko": "rapidocr:korean",
    "ar": "tesseract:ara", "fa": "tesseract:fas", "ur": "tesseract:urd",
    "hi": "rapidocr:devanagari", "mr": "rapidocr:devanagari", "ne": "rapidocr:devanagari",
    "el": "rapidocr:el", "th": "rapidocr:th",
}
DEFAULT_OCR_ROUTE = "rapidocr:default"

# The PP-OCR recognisers for one script each, compared on a scan whose language
# is unclear (docling_processor._best_reader).
#
# Arabic's only says that the script is Arabic. As a reader it returned every
# line backwards and left out the numbers: 0 to 2% of the words on a scanned
# Arabic, Persian or Urdu page, where Tesseract's packs for them (3 MB for all
# three) read 97 to 100% (2026-12-14).
SPECIALIST_READERS = ("cyrillic", "korean", "arabic", "devanagari", "el", "th")


def arabic_script_route(text: str) -> str:
    """Which Arabic-script pack, from the letters only Urdu or Persian has."""
    letters = max(1, sum(c.isalpha() for c in text))
    if sum(c in "ٹڈڑںےہھ" for c in text) / letters > 0.02:
        return "tesseract:urd"
    if sum(c in "پچژگ" for c in text) / letters > 0.01:
        return "tesseract:fas"
    return "tesseract:ara"

def ocr_route(code: Optional[str]) -> str:
    """The OCR reader for a document in this language (ISO 639-1)."""
    if not code:
        return DEFAULT_OCR_ROUTE
    lang = LANGUAGES.get(code)
    if lang is not None and lang.ocr.route:
        return lang.ocr.route
    return _OTHER_OCR_ROUTES.get(code, DEFAULT_OCR_ROUTE)


def all_ocr_routes() -> Tuple[str, ...]:
    found = {DEFAULT_OCR_ROUTE, *_OTHER_OCR_ROUTES.values()}
    found.update(ocr_route(c) for c in LANGUAGES)
    return tuple(sorted(found))


def table() -> str:
    mark = {READY: "✓", CLAIMED: "~", MISSING: "✗"}
    rows = [f"{'':12}" + "".join(f"{c[:10]:>12}" for c in COMPONENTS)]
    for code in TARGET:
        l = LANGUAGES[code]
        rows.append(f"{l.name:12}" + "".join(f"{mark[getattr(l, c).status]:>12}" for c in COMPONENTS))
    rows.append(f"supported now: {', '.join(LANGUAGES[c].name for c in SUPPORTED)}")
    return "\n".join(rows)


if __name__ == "__main__":
    print(table())
    for code in TARGET:
        l = LANGUAGES[code]
        if l.gaps():
            print(f"\n{l.name}:")
            for c in l.gaps():
                cov = getattr(l, c)
                print(f"  {c:15} {cov.status:8} {cov.route or '-':20} {cov.evidence}")
