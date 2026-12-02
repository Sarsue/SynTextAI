"""
Repository manager that provides access to all async repositories.

This is a simple container that holds references to all async repositories,
providing a unified interface for the application to access database operations.
"""
from typing import Optional
import logging

from .async_user_repository import AsyncUserRepository
from .async_chat_repository import AsyncChatRepository
from .async_file_repository import AsyncFileRepository
from .async_usage_repository import AsyncUsageRepository
from .async_generated_document_repository import AsyncGeneratedDocumentRepository
from .async_workspace_repository import AsyncWorkspaceRepository
from .async_organization_repository import AsyncOrganizationRepository
from .async_agent_run_repository import AsyncAgentRunRepository
from .async_api_key_repository import AsyncApiKeyRepository
from .async_oauth_repository import AsyncOAuthRepository
from .async_auth_repository import AsyncAuthRepository

logger = logging.getLogger(__name__)


class RepositoryManager:
    """
    Repository manager that coordinates access to all async repositories.

    Provides a unified interface for accessing async database repositories.
    Routes call repository methods directly (e.g., store.user_repo.get_user_id_from_email()).
    """

    def __init__(self, database_url: str = None):
        """
        Initialize the repository manager with all async repositories.

        Args:
            database_url: The database connection URL. If None, uses centralized async URL.
        """
        if database_url is None:
            from ..models.async_db import get_database_url
            database_url = get_database_url()

        logger.info("Initializing async repositories...")
        self.user_repo = AsyncUserRepository(database_url)
        self.chat_repo = AsyncChatRepository(database_url)
        self.file_repo = AsyncFileRepository(database_url)
        self.agent_run_repo = AsyncAgentRunRepository(database_url)
        self.workspace_repo = AsyncWorkspaceRepository(database_url)
        self.org_repo = AsyncOrganizationRepository(database_url)
        self.usage_repo = AsyncUsageRepository(database_url)
        self.draft_repo = AsyncGeneratedDocumentRepository(database_url)
        self.api_key_repo = AsyncApiKeyRepository(database_url)
        self.oauth_repo = AsyncOAuthRepository(database_url)
        self.auth_repo = AsyncAuthRepository(database_url)
        # Search sits behind SearchIndex so the engine can change (SQLite for the
        # desktop app). Every caller searches through this, never a repository.
        from ..search.postgres import PostgresSearchIndex
        self.search_index = PostgresSearchIndex(database_url)
        logger.info("All async repositories initialized successfully")
