"""The language a person's answers and written documents come back in.

Each person picks it in Settings > Language (users.answer_language). Unset means
"the same language as the question", which is the default: somebody who asks in
Spanish gets a Spanish answer without setting anything.

This only steers what the model writes. Search is separate: meaning search works
across languages because the embedding model is multilingual, and exact-word
search is tuned for English because it is built over the documents, not the
person.

The list is what the Settings menu offers. The model decides how well it writes
each one, which is why the homepage says "the languages your AI model supports".
"""
from typing import Optional

SUPPORTED_LANGUAGES = (
    "Arabic", "Chinese", "Czech", "Danish", "Dutch", "English", "Finnish",
    "French", "German", "Greek", "Hebrew", "Hindi", "Hungarian", "Indonesian",
    "Italian", "Japanese", "Korean", "Norwegian", "Polish", "Portuguese",
    "Romanian", "Russian", "Spanish", "Swahili", "Swedish", "Thai", "Turkish",
    "Ukrainian", "Vietnamese", "Yoruba",
)


def normalize_language(value: Optional[str]) -> Optional[str]:
    """A supported language name, or None for "same as the question"."""
    if not value:
        return None
    match = next((l for l in SUPPORTED_LANGUAGES if l.lower() == value.strip().lower()), None)
    return match


def answer_language_instruction(language: Optional[str]) -> str:
    """The sentence the answer prompt carries about language."""
    if language:
        return f"Respond in {language}."
    return "Respond in the same language as the user's question."


def document_language_instruction(language: Optional[str]) -> str:
    """The same rule for a document written from the Write mode."""
    if language:
        return f"Write the document in {language}."
    return "Write the document in the language the request is written in."
