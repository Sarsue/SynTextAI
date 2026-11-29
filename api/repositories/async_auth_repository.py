"""The database side of local sign-in: credentials, sessions and reset tokens.

This repository answers "what is this account's stored hash", "is this session
still alive", and "is this reset token good, once". It decides nothing about
permission; that stays in core/auth and core/permissions. It stores no raw
token: a session and a reset link are kept only as the hash of a random string,
so a leaked row cannot be turned back into a working credential.
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
import logging

from sqlalchemy import select, update, delete

from .async_base_repository import AsyncBaseRepository
from ..models.orm_models import (
    User,
    UserSession,
    PasswordResetToken,
    Organization,
    OrganizationMember,
)

logger = logging.getLogger(__name__)

# A session's life is extended on use, but writing a row on every request would
# turn each read into a write. Extend at most this often; between extensions the
# session is still valid, it just is not re-dated.
_REFRESH_RESOLUTION = timedelta(minutes=5)


def _now() -> datetime:
    # Naive UTC, matching the DateTime columns, which carry no timezone.
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AsyncAuthRepository(AsyncBaseRepository):
    """Credentials, sessions and reset tokens for local accounts."""

    def __init__(self, database_url: str = None):
        super().__init__(database_url)

    # ── Credentials ────────────────────────────────────────────────────────
    async def get_auth_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """The row sign-in needs: id, email, username, password_hash. None if no
        such account, which the login route must answer identically to a wrong
        password."""
        async with self.get_async_session() as session:
            row = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one_or_none()
            if not row:
                return None
            return {
                "id": row.id,
                "email": row.email,
                "username": row.username,
                "password_hash": row.password_hash,
            }

    async def has_active_organization(self, user_id: int) -> bool:
        """Whether the account belongs to at least one active organization.

        The same question resolve_session answers per request, exposed on its own
        for the login route, which has no session yet when it needs to decide
        whether to let a correct password through or tell the person they are
        paused.
        """
        async with self.get_async_session() as session:
            found = (
                await session.execute(
                    select(OrganizationMember.id)
                    .join(Organization, Organization.id == OrganizationMember.organization_id)
                    .where(
                        OrganizationMember.user_id == user_id,
                        Organization.status == "active",
                    )
                )
            ).first()
            return found is not None

    async def set_password_hash(self, user_id: int, password_hash: str) -> None:
        async with self.get_async_session() as session:
            await session.execute(
                update(User).where(User.id == user_id).values(password_hash=password_hash)
            )
            await session.commit()

    # ── Sessions ───────────────────────────────────────────────────────────
    async def create_session(self, user_id: int, token_hash: str, ttl: timedelta) -> None:
        async with self.get_async_session() as session:
            session.add(
                UserSession(
                    user_id=user_id,
                    token_hash=token_hash,
                    expires_at=_now() + ttl,
                )
            )
            await session.commit()

    async def resolve_session(self, token_hash: str, ttl: timedelta) -> Optional[Dict[str, Any]]:
        """The account behind a live session, or None.

        Returns {id, email, username, suspended} in one round trip, because
        every authenticated request needs the email and name and a second query
        per request is wasteful. "suspended" is True when the account has no
        active organization, which is how the hosted service revokes a customer:
        the organization is set suspended and the next request this session makes
        is refused. It rides the same query as a correlated EXISTS, so it adds no
        round trip. Expired rows resolve to None (ignored, not relied on to be
        swept). A live session has its life slid forward and last_used stamped,
        throttled so an active user does not write a row on every request.
        """
        now = _now()
        # True when this account belongs to at least one organization that is
        # still active. Everyone normally owns one, so this is True by default;
        # it goes False only once every org the person is in has been suspended.
        has_active_org = (
            select(OrganizationMember.id)
            .join(Organization, Organization.id == OrganizationMember.organization_id)
            .where(
                OrganizationMember.user_id == UserSession.user_id,
                Organization.status == "active",
            )
            .exists()
        )
        async with self.get_async_session() as session:
            result = (
                await session.execute(
                    select(UserSession, User, has_active_org.label("has_active_org"))
                    .join(User, User.id == UserSession.user_id)
                    .where(UserSession.token_hash == token_hash)
                )
            ).first()
            if not result:
                return None
            row, user, active_org = result
            if row.expires_at <= now:
                return None
            if row.last_used_at is None or (now - row.last_used_at) > _REFRESH_RESOLUTION:
                row.last_used_at = now
                row.expires_at = now + ttl
                await session.commit()
            return {
                "id": user.id,
                "email": user.email,
                "username": user.username,
                "suspended": not bool(active_org),
            }

    async def revoke_session(self, token_hash: str) -> None:
        async with self.get_async_session() as session:
            await session.execute(
                delete(UserSession).where(UserSession.token_hash == token_hash)
            )
            await session.commit()

    async def revoke_all_sessions(self, user_id: int) -> None:
        async with self.get_async_session() as session:
            await session.execute(
                delete(UserSession).where(UserSession.user_id == user_id)
            )
            await session.commit()

    # ── Password reset ─────────────────────────────────────────────────────
    async def create_reset_token(self, user_id: int, token_hash: str, ttl: timedelta) -> None:
        async with self.get_async_session() as session:
            session.add(
                PasswordResetToken(
                    user_id=user_id,
                    token_hash=token_hash,
                    expires_at=_now() + ttl,
                )
            )
            await session.commit()

    async def consume_reset_token(self, token_hash: str) -> Optional[int]:
        """Spend a reset token, once. Returns the user_id if the token was live
        and unused, and marks it used in the same transaction so a second use
        gets None. Expired or already-used tokens return None."""
        now = _now()
        async with self.get_async_session() as session:
            row = (
                await session.execute(
                    select(PasswordResetToken).where(
                        PasswordResetToken.token_hash == token_hash
                    )
                )
            ).scalar_one_or_none()
            if not row or row.used_at is not None or row.expires_at <= now:
                return None
            row.used_at = now
            await session.commit()
            return row.user_id
