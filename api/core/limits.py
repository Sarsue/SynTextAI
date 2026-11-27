"""Usage gates.

SyntextAI is self-hosted: one organization runs its own copy on its own server,
so there is no billing and nothing to meter a plan against. Everything is
allowed.

These three functions are kept as the single place a per-organization limit
would live if one is ever added -- upload quotas, an abuse ceiling on questions
for an instance exposed to the internet. Today they allow everything, so the
routes that call them need not change when a limit is introduced. That is the
only reason they are not deleted outright.
"""
from typing import Optional

from ..repositories.repository_manager import RepositoryManager


async def assert_can_create_doc(
    store: RepositoryManager,
    user_id: int,
    workspace_id: Optional[int] = None,
) -> None:
    return None


async def assert_can_create_workspace(
    store: RepositoryManager, user_id: int, organization_id: Optional[int] = None
) -> None:
    return None


async def assert_can_ask(
    store: RepositoryManager,
    user_id: int,
    workspace_id: Optional[int] = None,
) -> None:
    return None
