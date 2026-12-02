"""Search, behind one interface so the engine can change. See base.py."""
from .base import SearchIndex, SearchUnavailable
from .postgres import PostgresSearchIndex, literal_tokens

__all__ = ["SearchIndex", "SearchUnavailable", "PostgresSearchIndex", "literal_tokens"]
