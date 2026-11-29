"""Operator commands for the hosted service: add a customer, suspend, resume, list.

WHY THIS EXISTS

The product is free and open source and self-hosters just sign up. The hosted
service at syntextai.com is different: an operator adds a paying customer, and
revokes access when they stop paying. Payment itself happens outside the app (a
Stripe link, an invoice), so the only thing the app needs is a way to create a
customer and an on/off switch for their access. That is this script, and the
access switch is the organization's status column.

WHAT IT DOES

  create-customer  make an organization and its owner account, active and ready.
  suspend          set a customer's organization to "suspended": everyone in it
                   is blocked on their next request, their data untouched.
  resume           set it back to "active": they are straight back in.
  list             every organization with its status and member count.

Suspend/resume take either an owner --email or an --org-id. create-customer
reuses the exact signup flow the app uses, so a customer made here is
indistinguishable from one who signed up.

NOT A REQUEST PATH

This is run by hand by the operator (for example `docker compose exec`), not
reachable over the network. It writes to whatever database the local env points
at, so run it against the hosted stack deliberately, the same caution as
evals/mint_token.py.

USE

    python -m api.scripts.admin create-customer --email a@firm.com --company "A Firm"
    python -m api.scripts.admin suspend --email a@firm.com
    python -m api.scripts.admin resume  --email a@firm.com
    python -m api.scripts.admin list
"""
import argparse
import asyncio
import secrets
import sys
from typing import Optional

from dotenv import find_dotenv, load_dotenv

# docker exec inherits none of the app's environment; the database URL lives in
# the same env file the app loads at startup. Read it the same way rather than
# making the caller export anything by hand.
load_dotenv(find_dotenv(usecwd=True) or "/app/.env")


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


async def _owned_org_id(store, email: str) -> Optional[int]:
    """The organization this email owns, or None. Suspending a customer means
    suspending the tenant its owner owns."""
    user_id = await store.user_repo.get_user_id_from_email(email)
    if not user_id:
        return None
    for m in await store.org_repo.get_memberships(user_id):
        if m.get("role") == "owner":
            return m["organization_id"]
    return None


async def _resolve_org_id(store, email: Optional[str], org_id: Optional[int]) -> Optional[int]:
    if org_id is not None:
        return org_id
    if email:
        return await _owned_org_id(store, email)
    return None


async def create_customer(email: str, company: str, password: Optional[str]) -> int:
    from api.repositories.repository_manager import RepositoryManager
    from api.core.passwords import hash_password, password_rejection
    from api.routes.users import _start_organization

    email = email.strip().lower()
    store = RepositoryManager()

    if await store.user_repo.get_user_id_from_email(email):
        _err(f"an account already exists for {email}")
        return 1

    # A password is required to sign in. If the operator did not pass one,
    # generate a strong temporary one and print it once, for them to hand over
    # through a channel of their choosing; the customer should change it.
    temp = None
    if not password:
        temp = secrets.token_urlsafe(12)
        password = temp
    rejection = password_rejection(password)
    if rejection:
        _err(rejection)
        return 1

    name = email.split("@")[0] or email
    user_id = await store.user_repo.add_user(email, name)
    if not user_id:
        _err("could not create the account")
        return 1
    await store.auth_repo.set_password_hash(user_id, hash_password(password))
    await _start_organization(store, user_id, email, company)

    org_id = await _owned_org_id(store, email)
    _err(f"created customer {email} (user {user_id}), organization {org_id}, active")
    if temp:
        # The one time this value is visible. Printed to stdout alone so it can
        # be captured; treat it as a password.
        print(temp)
    return 0


async def set_status(email: Optional[str], org_id: Optional[int], status: str) -> int:
    from api.repositories.repository_manager import RepositoryManager

    store = RepositoryManager()
    resolved = await _resolve_org_id(store, email, org_id)
    if resolved is None:
        _err("no organization found for that email or id")
        return 1
    ok = await store.org_repo.set_status(resolved, status)
    if not ok:
        _err(f"organization {resolved} not found")
        return 1
    _err(f"organization {resolved} is now {status}")
    return 0


async def list_orgs() -> int:
    from api.repositories.repository_manager import RepositoryManager

    store = RepositoryManager()
    rows = await store.org_repo.list_organizations()
    if not rows:
        _err("no organizations")
        return 0
    print(f"{'ID':>4}  {'STATUS':<10} {'MEMBERS':>7}  NAME")
    for r in rows:
        print(f"{r['organization_id']:>4}  {r['status']:<10} {r['members']:>7}  {r['name']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="admin", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("create-customer", help="make an organization and its owner")
    c.add_argument("--email", required=True)
    c.add_argument("--company", required=True)
    c.add_argument("--password", default=None, help="omit to generate a temporary one")

    s = sub.add_parser("suspend", help="block a customer (data kept)")
    s.add_argument("--email")
    s.add_argument("--org-id", type=int)

    r = sub.add_parser("resume", help="restore a suspended customer")
    r.add_argument("--email")
    r.add_argument("--org-id", type=int)

    sub.add_parser("list", help="every organization with its status")

    args = ap.parse_args()

    if args.cmd == "create-customer":
        return asyncio.run(create_customer(args.email, args.company, args.password))
    if args.cmd == "suspend":
        return asyncio.run(set_status(args.email, args.org_id, "suspended"))
    if args.cmd == "resume":
        return asyncio.run(set_status(args.email, args.org_id, "active"))
    if args.cmd == "list":
        return asyncio.run(list_orgs())
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
