"""What a fresh install needs, without a .env file.

WHY THIS EXISTS

Running Syntext used to start with a settings file: owner email, starting
password, company name, database password, an internal secret and a model key,
all before the first `docker compose up`. Osas, 2026-12-09: "we can have
defaults and get them running with docker command". So:

- The internal secret (signed document links, worker-to-app events) is
  generated on first start and kept in the database, unless
  INTERNAL_API_SECRET is set.
- The company, the owner and the model key come from the first-run setup page
  (routes/setup.py), guarded by a setup code that only whoever runs the server
  can read: start.sh prints the link, and the app logs it.
- Everything else has a default in docker-compose.selfhost.yml.

A .env still overrides all of it, which is how production runs.

Both the app and the worker call apply() at startup; the worker calls it
again before each job, so a model key entered on the setup page reaches it
without a restart.
"""
from __future__ import annotations

import logging
import os
import secrets
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

APP_URL = os.getenv("APP_URL", "http://localhost:3000").rstrip("/")


def setup_url(code: str) -> str:
    # /#/: the frontend is a HashRouter, like every link the app sends.
    return f"{APP_URL}/#/setup?code={code}"


async def apply(store: Any) -> Dict[str, Any]:
    """Load the install's settings into this process. Returns them."""
    from api.services import llm_service

    config = await store.org_repo.install_config(
        new_secret=secrets.token_urlsafe(32),
        new_code=secrets.token_urlsafe(12),
    )
    if not os.getenv("INTERNAL_API_SECRET") and config.get("internal_secret"):
        # Read with os.getenv at call time by core/events.py and
        # core/storage_backends.py.
        os.environ["INTERNAL_API_SECRET"] = config["internal_secret"]
    llm_service.use_model_access_key(config.get("model_access_key") or "")
    return config


def code_matches(expected: Optional[str], given: Optional[str]) -> bool:
    return bool(expected and given) and secrets.compare_digest(expected, given)


if __name__ == "__main__":
    # start.sh: print the setup link, or nothing once set up.
    import asyncio

    from api.repositories.repository_manager import RepositoryManager

    async def _main() -> None:
        store = RepositoryManager()
        config = await apply(store)
        if config.get("setup_code"):
            print(setup_url(config["setup_code"]))

    asyncio.run(_main())
