"""Mint a session token for the benchmark runner, locally.

WHY THIS EXISTS

`run_benchmark.py` talks to the real API, so it needs to be signed in as a real
user. Signing in through the browser and copying a cookie out of devtools is
slow and awkward; this creates a session for an existing account directly and
prints its token.

WHAT IT DOES

Looks up the account by email, writes a session row (storing only the token's
hash, exactly as login does), and prints the raw token. The benchmark sends it
as the `sx_session` cookie, the same cookie a browser would.

NOT FOR PRODUCTION

It writes to whatever database the local `.env` points at. Pointed at a
production database it would mint a real user a session on a developer laptop,
so keep it on the local stack. It replaces the Firebase token minting this file
used to do, which no longer exists.

USE

    TOKEN=$(python api/evals/mint_token.py --email you@example.com)

The token is printed alone on stdout so it can be captured; everything else goes
to stderr. Treat it as a password: it is one until it expires.
"""
import argparse
import asyncio
import sys

from dotenv import find_dotenv, load_dotenv

# `docker exec` inherits none of the app's environment, and the database URL
# lives in the same .env the app loads at startup. Read it the same way rather
# than making the caller export anything by hand.
load_dotenv(find_dotenv(usecwd=True) or "/app/.env")


async def _mint(email: str) -> int:
    from api.repositories.repository_manager import RepositoryManager
    from api.core import sessions as sessions_mod

    store = RepositoryManager()
    user_id = await store.user_repo.get_user_id_from_email(email)
    if not user_id:
        print(f"no account for {email}", file=sys.stderr)
        return 1

    raw, token_hash = sessions_mod.new_session_token()
    await store.auth_repo.create_session(user_id, token_hash, sessions_mod.SESSION_TTL)

    print(f"minted a session for {email} (user {user_id})", file=sys.stderr)
    print(raw)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True, help="an existing account on this stack")
    args = ap.parse_args()
    return asyncio.run(_mint(args.email))


if __name__ == "__main__":
    raise SystemExit(main())
