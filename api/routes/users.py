from fastapi import APIRouter, Depends, HTTPException, Header, BackgroundTasks, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel
from typing import Dict, Optional
from ..core.auth import authenticate_user, get_store
from ..language.answer_language import SUPPORTED_LANGUAGES, normalize_language
from api.workflows.tasks import delete_user_task
from api.repositories.repository_manager import RepositoryManager
import logging



async def _record_joins(store, joined, user_id: int, email: str) -> None:
    """Note the join on each organization the invite put them in.

    The actor and the subject are the same person here, which is the honest
    shape: nobody added them, they arrived. Whoever sent the invite is already
    on the record as a separate invite_sent event.
    """
    for org_id in joined or []:
        await store.org_repo.record_event(
            organization_id=org_id,
            event_type="invite_accepted",
            actor_user_id=user_id,
            subject_user_id=user_id,
            subject_email=email,
        )


# Set up logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s: %(message)s')
logger = logging.getLogger(__name__)

# Initialize FastAPI router
users_router = APIRouter(prefix="/api/v1/users", tags=["users"])

async def _owned_organization_id(store: RepositoryManager, user_id: int):
    """The organization this person owns, if any."""
    memberships = await store.org_repo.get_memberships(user_id)
    owned = next((m for m in memberships if m["role"] == "owner"), None)
    return owned["organization_id"] if owned else None


MAX_COMPANY_NAME = 100


def _company_name(company_name: Optional[str], email: str) -> str:
    """What to call this company.

    Their answer if they gave one. Signup asks, because a company's name is not
    something a customer should have to discover: deriving it from the address
    produced "drsmith's Organization", which is what their colleagues then saw
    in the chooser and what invite emails announced.

    The derived name stays as the fallback, for the paths that create an
    organization without asking, and because a blank field must not block
    somebody from buying. It is a name they can change in settings, not a
    decision that has to be right here.
    """
    chosen = (company_name or "").strip()
    if chosen:
        return chosen[:MAX_COMPANY_NAME]
    return f"{(email.split('@')[0] or 'My').strip()}'s Organization"


async def _start_organization(
    store: RepositoryManager,
    user_id: int,
    email: str,
    company_name: Optional[str] = None,
):
    """Create the organization this user owns, or return the one they have.

    Idempotent under concurrency, which matters because signing up used to fire
    two of these at once and each created a company. The check below closes the
    common case; the partial unique index on organization_members closes the
    race, and reaching it means another request won, so its organization is the
    answer.

    An account owns one company, so a name passed here only ever applies to a
    company being created. Somebody who already owns one gets it back unchanged
    rather than silently renamed, which is what settings is for.
    """
    existing = await _owned_organization_id(store, user_id)
    if existing:
        logger.info(f"{email} already owns organization {existing}")
        return existing

    organization_id = await store.org_repo.create_organization(
        name=_company_name(company_name, email),
        owner_user_id=user_id,
    )
    if not organization_id:
        # Either a real failure or the index refusing a second organization for
        # somebody who already has one. Ask again: if a concurrent request just
        # created it, that is the organization to use, and nothing went wrong.
        raced = await _owned_organization_id(store, user_id)
        if raced:
            logger.info(f"{email} owns organization {raced}, created concurrently")
            return raced
        logger.error(f"Failed to create organization for user {user_id}")
        return None
    await store.workspace_repo.create_workspace(
        user_id=user_id, name="My Workspace", organization_id=organization_id
    )
    logger.info(f"{email} started organization {organization_id} as owner")
    return organization_id



@users_router.get("/deletion-impact", status_code=200)
async def get_deletion_impact(
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """What deleting this account would destroy.

    Read-only, and deliberately its own call: the confirmation has to be able to
    say "this deletes Osas Inc, 3 other people lose access, 12 documents go"
    before anybody presses anything. Static copy cannot, because it would be
    wrong for most accounts and alarming for the rest.
    """
    user_id = user_data["user_id"]
    return await store.org_repo.deletion_impact(user_id)


# Route to delete a user
@users_router.delete("", status_code=200)
async def delete_user(
    background_tasks: BackgroundTasks,
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store)
):
    try:
        user_id = user_data["user_id"]
        user_info = user_data["user_info"]
        user_gc_id = user_info['user_id']

        # Trigger Celery task to delete user and associated files
        background_tasks.add_task(delete_user_task, user_id, user_gc_id)
        return {"message": "User deletion in progress", "email": user_info['email']}
    except IntegrityError:
        logger.error(f"Database error while deleting user {user_info['email']}")
        raise HTTPException(status_code=500, detail="Failed to delete user due to database constraints")
    except HTTPException:
        # A 403 or 404 is this endpoint's answer, not a failure.
        # The broad handler below would turn a refusal into an
        # internal error, which reads as the app being broken and
        # hides the denial from logs and status codes alike.
        raise
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred")

@users_router.get("/quota", status_code=200)
async def get_user_quota(
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store)
):
    """Return real usage/quota information for the authenticated user.

    This is intended for UI display and should reflect backend enforcement.
    """
    try:
        user_id = user_data["user_id"]
        files_used = await store.file_repo.count_files_for_user(user_id)
        storage_used_bytes = await store.file_repo.total_storage_bytes_for_user(user_id)
        workspaces_used = await store.workspace_repo.count_workspaces_for_user(user_id)

        # Usage, not allowance. Nothing here is capped: a subscribed
        # organization is limited only by the seats on its plan, and an
        # unsubscribed one cannot reach the app at all. The limits reported
        # before described a free tier that no longer exists, so a paying
        # customer was shown "0 / 5 documents" against nothing.
        # Self-hosted: everyone is fully entitled, nothing is metered.
        return {
            "entitled": True,
            "plan": "self-hosted",
            "files_used": files_used,
            "files_limit": None,
            "storage_used_bytes": storage_used_bytes,
            "storage_limit_bytes": None,
            "workspaces_used": workspaces_used,
            "workspaces_limit": None,
        }
    except HTTPException:
        # A 403 or 404 is this endpoint's answer, not a failure.
        # The broad handler below would turn a refusal into an
        # internal error, which reads as the app being broken and
        # hides the denial from logs and status codes alike.
        raise
    except Exception as e:
        logger.error(f"Error fetching quota for user {user_data.get('user_id')}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Could not fetch quota")

class AnswerLanguageBody(BaseModel):
    # A name from SUPPORTED_LANGUAGES, or null for "same as the question".
    language: Optional[str] = None


@users_router.get("/me/language")
async def get_my_language(
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Your answer language (null = same as your question) and the choices."""
    return {
        "language": await store.user_repo.get_answer_language(user_data["user_id"]),
        "options": list(SUPPORTED_LANGUAGES),
    }


@users_router.put("/me/language")
async def set_my_language(
    body: AnswerLanguageBody,
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Choose the language your answers and written documents come back in."""
    language = normalize_language(body.language)
    if body.language and not language:
        raise HTTPException(status_code=400, detail="Choose a language from the list.")
    await store.user_repo.set_answer_language(user_data["user_id"], language)
    return {"language": language}
