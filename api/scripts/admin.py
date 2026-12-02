"""Emergency command: reset a password when nobody can get in.

WHY THIS IS THE ONLY COMMAND

Everything about running a self-hosted install happens in the app: first-run
setup creates the company, Team invites and removes people and sets their
access. The people running an install are not expected to open a terminal.

The one thing the app cannot do for itself is let somebody in when nobody can
sign in. A forgotten password is normally reset by email, but a self-hosted
install may have no mail server configured, and if the person locked out is the
only administrator there is nobody left to help from inside. This is for that
case, run by whoever has access to the server, the same way Nextcloud's occ or
GitLab's rails console are kept for recovery.

It does not create companies or add people: setup and Team do that, in the app.

USE

    docker compose exec app python -m api.scripts.admin reset-password --email you@firm.com

It asks for the new password twice without echoing it, so it never lands in
shell history, and signs the account out everywhere.
"""
import argparse
import asyncio
import getpass
import sys

from dotenv import find_dotenv, load_dotenv

# docker exec inherits none of the app's environment; the database URL lives in
# the same env file the app loads at startup.
load_dotenv(find_dotenv(usecwd=True) or "/app/.env")


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


async def reset_password(email: str, password: str) -> int:
    from api.repositories.repository_manager import RepositoryManager
    from api.core.passwords import hash_password

    store = RepositoryManager()
    user_id = await store.user_repo.get_user_id_from_email(email.strip().lower())
    if not user_id:
        _err(f"no account for {email}")
        return 1
    await store.auth_repo.set_password_hash(user_id, hash_password(password))
    await store.auth_repo.revoke_all_sessions(user_id)
    _err(f"password reset for {email}; every existing session was signed out")
    return 0


def main() -> int:
    from api.core.passwords import password_rejection

    ap = argparse.ArgumentParser(prog="admin", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("reset-password", help="set a new password for an account")
    r.add_argument("--email", required=True)
    args = ap.parse_args()

    if args.cmd == "reset-password":
        password = getpass.getpass("New password: ")
        if password != getpass.getpass("Repeat it: "):
            _err("the passwords do not match")
            return 1
        rejection = password_rejection(password)
        if rejection:
            _err(rejection)
            return 1
        return asyncio.run(reset_password(args.email, password))
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
