"""An add-on's own tables, for add-ons that need more than settings.

The tables are the add-on's, named addon_<name>_..., created when the app
starts. Syntext never migrates them; an add-on that changes a table's shape
changes it itself. Backups include them.

The engine is the app's own, so an add-on can reach any table with it. That is
the trusted-code rule (core/addons.py), not a promise: an add-on reads
Syntext's data through documents, search and settings, which check permission,
and uses its engine for its own tables only.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import AsyncEngine

from api.addon.context import check_name
from api.models.async_db import get_engine


def engine() -> AsyncEngine:
    """The database engine, for the add-on's own tables."""
    return get_engine()


def create_tables(app: Any, name: str, metadata: MetaData) -> None:
    """Create the add-on's tables when the app starts, if they are missing.

    Every table must be named addon_<name>_..., so no add-on can collide with
    Syntext's tables or another add-on's. A wrong name is refused at once.
    """
    check_name(name)
    prefix = f"addon_{name}_"
    wrong = [t.name for t in metadata.sorted_tables if not t.name.startswith(prefix)]
    if wrong:
        raise ValueError(f"Add-on {name}: tables must start with {prefix}, not {', '.join(wrong)}")

    async def _create() -> None:
        async with get_engine().begin() as conn:
            await conn.run_sync(lambda sync: metadata.create_all(sync, checkfirst=True))

    app.router.add_event_handler("startup", _create)
