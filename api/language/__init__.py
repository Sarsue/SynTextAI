"""Language understanding: one of Syntext's five modules.

ingestion (api/ingestion)    read files into pages and passages
language  (api/language)     this module
query     (api/query)        find passages, answer from them
gateway                      formatting per device; arrives with the desktop app
operations (api/operations)  events, timing, logs without customer text

Entry points:

    detect_language(text)            ISO 639-1 code of a text, or None
    language_name(code)              "French" for "fr"
    normalize_language(name)         a supported answer-language name or None
    answer_language_instruction(..)  the sentence the answer prompt carries
    language_note(documents)         how the agents search across languages

languages.py records, per language, what covers each part of the pipeline and
how we know; test_language_coverage.py enforces it.
"""
from api.language.answer_language import answer_language_instruction, normalize_language
from api.language.languages import detect_language, language_name
from api.language.search import language_note

__all__ = [
    "answer_language_instruction",
    "detect_language",
    "language_name",
    "language_note",
    "normalize_language",
]
