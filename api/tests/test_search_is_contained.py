"""Search queries live behind SearchIndex, and nowhere else.

The SearchIndex interface (api/search/base.py) exists so the engine can change:
Postgres for the web image, SQLite for a desktop app. That only holds while no
other code reaches past it to run Postgres search itself. A route that adds its
own `<=>` vector comparison or `ts_rank` query would work on Postgres and break,
silently or loudly, the day a second engine ships. This fails the build first.

Evals and migrations are exempt: evals measure Postgres's arms one by one on
purpose, and migrations build the Postgres index.
"""
import pathlib
import re

API = pathlib.Path(__file__).resolve().parent.parent
EXEMPT_DIRS = {"search", "alembic", "evals", "tests"}
POSTGRES_SEARCH = re.compile(r"<=>|<#>|ts_rank|plainto_tsquery|to_tsquery|websearch_to_tsquery|@@ ")


def test_no_postgres_search_outside_the_search_package():
    offenders = []
    for path in API.rglob("*.py"):
        if EXEMPT_DIRS & set(path.relative_to(API).parts):
            continue
        for n, line in enumerate(path.read_text().splitlines(), 1):
            code = line.split("#", 1)[0]
            if POSTGRES_SEARCH.search(code):
                offenders.append(f"{path.relative_to(API)}:{n}: {line.strip()}")
    assert not offenders, (
        "Search SQL outside api/search/. Go through store.search_index instead:\n"
        + "\n".join(offenders)
    )
