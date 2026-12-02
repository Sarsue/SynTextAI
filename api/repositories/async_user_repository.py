"""
Async User repository for managing user-related database operations.

This module mirrors the sync UserRepository but provides async functionality
while maintaining identical method signatures and return types.
"""
from typing import Optional, List, Tuple, Dict
import logging
from sqlalchemy import text, select, and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .async_base_repository import AsyncBaseRepository

# Import ORM models from the new models module
from ..models import User as UserORM

logger = logging.getLogger(__name__)

class AsyncUserRepository(AsyncBaseRepository):
    """Async repository for user operations."""

    async def add_user(self, email: str, username: str) -> Optional[int]:
        """Add a new user to the database.

        Args:
            email: User's email address
            username: User's username

        Returns:
            Optional[int]: The ID of the newly created user, or None if creation failed
        """
        raced = False
        async with self.get_async_session() as session:
            try:
                user_orm = UserORM(email=email, username=username)
                session.add(user_orm)
                await session.flush()
                user_id = user_orm.id
                await session.commit()
                logger.info(f"Successfully added user {username} with email {email}")
                return user_id
            except IntegrityError as e:
                await session.rollback()
                # Say which constraint, not "email or username". That message
                # named two possibilities and committed to neither, so the one
                # bug it was actually reporting stayed invisible: username
                # carried a UNIQUE constraint it had no business carrying, and
                # the second person with a given display name could not sign up
                # at all. Removed in migration 20260807_username_not_unique.
                constraint = getattr(getattr(e, "orig", None), "constraint_name", None)
                logger.error(
                    "Could not add user %s: violated %s",
                    email, constraint or "an unnamed constraint",
                )
                raced = True
            except Exception as e:
                await session.rollback()
                logger.error(f"Error adding user {username}: {e}", exc_info=True)
                return None

        # Outside the block above, deliberately: this opens its own session, and
        # taking a second connection while still holding the first is how a
        # pool runs dry under the exact burst that causes the race.
        #
        # Two requests for the same new account can race between the caller's
        # existence check and the insert, and the loser should not be told
        # signup failed when the account it wanted now exists. Same reasoning,
        # and the same shape, as _start_organization.
        if raced:
            existing = await self.get_user_id_from_email(email)
            if existing:
                logger.info("User %s already existed, created concurrently", email)
                return existing
        return None

    async def get_user_id_from_email(self, email: str) -> Optional[int]:
        """Get user ID from email address.

        Args:
            email: User's email address

        Returns:
            Optional[int]: User ID if found, None otherwise
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(UserORM).where(UserORM.email == email)
                result = await session.execute(stmt)
                user_orm = result.scalar_one_or_none()
                return user_orm.id if user_orm else None
            except Exception as e:
                logger.error(f"Error getting user ID for email {email}: {e}", exc_info=True)
                return None

    async def get_answer_language(self, user_id: int) -> Optional[str]:
        """This person's answer language, or None for "same as the question"."""
        async with self.get_async_session() as session:
            return (
                await session.execute(select(UserORM.answer_language).where(UserORM.id == user_id))
            ).scalar_one_or_none()

    async def set_answer_language(self, user_id: int, language: Optional[str]) -> None:
        from sqlalchemy import update

        async with self.get_async_session() as session:
            await session.execute(
                update(UserORM).where(UserORM.id == user_id).values(answer_language=language)
            )
            await session.commit()

    async def get_email_from_user_id(self, user_id: int) -> Optional[str]:
        """The address for an id, for records that must outlive the row.

        A removal has to name who was removed, and once the membership row is
        gone there is nothing left to join through, so the address is read
        before the delete rather than reconstructed after it.
        """
        async with self.get_async_session() as session:
            try:
                result = await session.execute(select(UserORM).where(UserORM.id == user_id))
                user_orm = result.scalar_one_or_none()
                return user_orm.email if user_orm else None
            except Exception as e:
                logger.error(f"Error getting email for user {user_id}: {e}", exc_info=True)
                return None

    async def delete_user_account(self, user_id: int) -> bool:
        """Delete a user account and all associated data.

        Args:
            user_id: ID of the user to delete

        Returns:
            bool: True if deletion was successful, False otherwise
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(UserORM).where(UserORM.id == user_id)
                result = await session.execute(stmt)
                user_orm = result.scalar_one_or_none()

                if not user_orm:
                    logger.warning(f"Attempted to delete non-existent user: {user_id}")
                    return False

                await session.delete(user_orm)
                await session.commit()
                logger.info(f"Successfully deleted user {user_id} with cascade")
                return True
            except Exception as e:
                await session.rollback()
                logger.error(f"Error deleting user {user_id}: {e}", exc_info=True)
                async with self.get_async_session() as fallback_session:
                    try:
                        await fallback_session.execute(text(f"DELETE FROM users WHERE id = {user_id}"))
                        await fallback_session.commit()
                        logger.info(f"Deleted user {user_id} using direct SQL after ORM failure")
                        return True
                    except Exception as sql_error:
                        await fallback_session.rollback()
                        logger.error(f"SQL fallback error deleting user {user_id}: {sql_error}", exc_info=True)
                        return False
