"""Organization (tenant) endpoints.

A person can belong to more than one organization: staff at one company and the
owner of their own. Rather than a persistent switcher, the app asks which
organization they are entering when there is more than one, so the tenant
boundary is explicit rather than a dropdown people misread.
"""
from datetime import timedelta
from typing import Dict, List, Optional
import logging
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, EmailStr

from ..core.websocket_manager import websocket_manager
from ..core.permissions import (
    Capability,
    assert_organization_capability,
    capabilities_for,
)
from ..services.email_service import send_workspace_invite, EmailNotConfigured, app_url
from ..core.auth import authenticate_user, get_store
from ..core.sessions import hash_token
from api.repositories.repository_manager import RepositoryManager

logger = logging.getLogger(__name__)

organizations_router = APIRouter(prefix="/api/v1/organizations", tags=["organizations"])


class OrganizationSummary(BaseModel):
    organization_id: int
    name: str
    role: str
    entitled: bool
    member_count: int


class MemberSummary(BaseModel):
    user_id: int
    email: Optional[str] = None
    role: str
    # 'organization' sees every workspace; 'workspace' sees only workspace_ids.
    scope: str = "workspace"
    workspace_ids: List[int] = []
    # False for owners and admins, whose reach follows from administering the
    # tenant and must not be narrowed here.
    can_edit_access: bool = True


@organizations_router.get("")
async def list_my_organizations(
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Organizations this user belongs to, for the sign-in chooser.

    A single entry means the client should select it silently and go straight to
    chat; the chooser only appears when there is a genuine choice to make.

    An empty list is normal now that signup creates only the person. It means one
    of two very different things, so `has_pending_invite` distinguishes them: a
    new customer who should start a trial, or somebody who has been invited and
    should follow their link rather than be asked to pay for anything.
    """
    user_id = user_data["user_id"]
    email = (user_data["user_info"].get("email") or "")
    memberships = await store.org_repo.get_memberships(user_id)

    items = []
    for m in memberships:
        org_id = m["organization_id"]
        items.append(
            OrganizationSummary(
                organization_id=org_id,
                name=m["name"],
                role=m["role"],
                entitled=True,  # Self-hosted: no billing, always entitled.
                member_count=await store.org_repo.count_members(org_id),
            )
        )
    return {"items": items}


# Deliberately no POST /organizations.
#
# Creating an organization and paying for it are the same act: a tenant with no
# subscription is entitled to nothing, so a bare "create organization" call
# produces an account that is locked out of the product the moment it exists.
# Organizations are therefore born in the signup funnel, where the trial starts
# alongside them. Sign in and invites never create one.


class RenameOrganizationRequest(BaseModel):
    name: str


@organizations_router.patch("/{organization_id}")
async def rename_organization(
    body: RenameOrganizationRequest,
    organization_id: int = Path(...),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Rename an organization. Owners and admins only.

    Organizations are created with a name derived from the signup email, which
    reads as "drsmith's Organization". That name is what members see in the
    chooser and what invite emails announce, so it should be the company's
    actual name. Onboarding asks for it and calls this.
    """
    user_id = user_data["user_id"]
    await assert_organization_capability(
        store, user_id, organization_id, Capability.RENAME_ORGANIZATION
    )

    name = (body.name or "").strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Organization name is required."
        )

    if not await store.org_repo.rename_organization(organization_id, name):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not rename organization.",
        )
    return {"organization_id": organization_id, "name": name}


@organizations_router.get("/{organization_id}/context")
async def organization_context(
    organization_id: int = Path(...),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """What this user may do inside one organization.

    Everything the UI needs to render the right view is resolved here against a
    single tenant, so entitlement and role can never be blended across two
    organizations the user happens to belong to.
    """
    user_id = user_data["user_id"]
    role = await store.org_repo.get_role(organization_id, user_id)
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of this organization.",
        )

    caps = capabilities_for(role)

    memberships = await store.org_repo.get_memberships(user_id)
    name = next(
        (m["name"] for m in memberships if m["organization_id"] == organization_id), None
    )

    return {
        "organization_id": organization_id,
        "name": name,
        "role": role,
        "subscription_status": "self-hosted",
        "entitled": True,
        # Derived from the capability table rather than re-deriving the role
        # rules here, so the UI hides exactly what the backend would refuse.
        "can_manage_billing": Capability.MANAGE_BILLING in caps,
        "can_manage_members": Capability.INVITE_MEMBER in caps,
        "can_manage_documents": Capability.UPLOAD_DOCUMENT in caps,
        "can_rename_organization": Capability.RENAME_ORGANIZATION in caps,
        "can_create_workspace": Capability.CREATE_WORKSPACE in caps,
        # Everything this role may do, so a new capability needs no new field.
        "capabilities": sorted(c.value for c in caps),
        "seats_used": await store.org_repo.count_members(organization_id),
        "seat_limit": None,  # Self-hosted: unlimited members, no plan.
    }


@organizations_router.get("/{organization_id}/members", response_model=Dict[str, List[MemberSummary]])
async def list_organization_members(
    organization_id: int = Path(...),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Members of an organization. Any member may see who is on the team."""
    user_id = user_data["user_id"]
    role = await store.org_repo.get_role(organization_id, user_id)
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of this organization.",
        )
    members = await store.org_repo.list_members(organization_id)
    return {
        "items": [
            MemberSummary(**{
                k: m[k]
                for k in ("user_id", "email", "role", "scope", "workspace_ids", "can_edit_access")
            })
            for m in members
        ]
    }


@organizations_router.get("/{organization_id}/events")
async def list_organization_events(
    organization_id: int,
    limit: int = 50,
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """What has happened to this team: invites, joins, removals, access changes.

    Behind the same capability as managing people. It names who invited and who
    removed whom, which is not something every member is owed.
    """
    user_id = user_data["user_id"]
    await assert_organization_capability(
        store, user_id, organization_id, Capability.INVITE_MEMBER
    )
    return {"items": await store.org_repo.list_events(organization_id, limit=min(limit, 200))}


@organizations_router.get("/{organization_id}/usage")
async def organization_usage(
    organization_id: int = Path(...),
    days: int = Query(30, ge=1, le=365, description="Window in days"),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """What this company can see about its own use of the product.

    Owner and admin only. Not because the numbers are dangerous, but because
    they are about other people: who asked the most, and which answers somebody
    rated as wrong. Staff seeing a leaderboard of their colleagues' question
    counts is a different product from the one being sold.

    Every figure comes from this database rather than PostHog. The PostHog key
    configured here writes events and cannot read them back, and the numbers
    worth showing an owner are the ones about their own documents and answers,
    which live here and are already scoped by organization.
    """
    user_id = user_data["user_id"]

    # "May you do it", because this is administration rather than reading a
    # document. INVITE_MEMBER is the closest existing capability that both
    # admin roles hold and staff does not; a capability of its own would be a
    # third thing to keep in step for no additional meaning.
    await assert_organization_capability(
        store, user_id, organization_id, Capability.INVITE_MEMBER
    )

    usage = store.usage_repo
    documents = await usage.documents_by_status(organization_id)

    return {
        "window_days": days,
        "questions_asked": await usage.questions_asked(organization_id, days),
        "most_active": await usage.most_active_people(organization_id, days),
        "documents": {
            "total": sum(documents.values()),
            "by_status": documents,
            # Named rather than derived in the browser, because "failed" is the
            # one an owner should act on and a client that has to know the
            # vocabulary of statuses will eventually miss a new one.
            "failed": documents.get("failed", 0),
            "never_retrieved": await usage.documents_never_retrieved(organization_id),
        },
        # How long a document takes to become answerable once work starts. Time
        # spent waiting in the queue is deliberately not folded in: it moves for
        # reasons that have nothing to do with ingestion, and one number covering
        # both cannot tell an owner which of the two got worse.
        "ingestion": await usage.ingestion_time(organization_id, days),
        "feedback": await usage.answers_rated(organization_id, days),
    }


class OrganizationInviteRequest(BaseModel):
    """Who to invite, and what they will be when they arrive.

    Role and reach are part of the invitation, not a correction made afterwards.
    Every invite used to produce an organization-wide staff member, so an owner
    who meant to add an admin, or to confine somebody to two workspaces, let
    them in with more access than intended and then went to fix it on another
    screen.
    """
    email: EmailStr
    # 'staff' asks questions. 'admin' also uploads, deletes documents and
    # assigns staff to workspaces. Ownership is not granted this way.
    role: str = "staff"
    # 'organization' for every workspace including later ones, 'workspace' for
    # the ones named below.
    scope: str = "organization"
    workspace_ids: List[int] = []


@organizations_router.get("/{organization_id}/invites")
async def list_organization_invites(
    organization_id: int = Path(...),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Who has been invited to this company and has not arrived yet.

    There was no way to ask this. Invites to the organization carry no
    workspace, and the only listing that existed filtered on one, so an invite
    was sent, stored, and then visible nowhere: the owner's only record that
    they had invited somebody was remembering it. That is the shape of "I added
    a team member and lost them".

    Anyone who may invite may see who is coming, which is the same people:
    owners and admins. Staff seeing the list would be a different product
    decision and this is not the place to make it.
    """
    user_id = user_data["user_id"]
    await assert_organization_capability(
        store, user_id, organization_id, Capability.INVITE_MEMBER
    )
    invites = await store.workspace_repo.list_pending_organization_invites(
        organization_id
    )
    return {"items": invites}


@organizations_router.post("/{organization_id}/invites", status_code=status.HTTP_201_CREATED)
async def invite_to_organization(
    organization_id: int = Path(...),
    body: OrganizationInviteRequest = ...,
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Invite somebody to the whole organization, not to one workspace.

    They see every workspace in the tenant, including ones created after they
    joined. Use the workspace invite instead when access should be limited to a
    single workspace: a practice that keeps payroll separate from the front-desk
    handbook wants that one, not this.

    Owners and admins only, since this hands out the widest access there is
    short of administering the tenant.
    """
    user_id = user_data["user_id"]
    await assert_organization_capability(
        store, user_id, organization_id, Capability.INVITE_MEMBER
    )

    if body.role not in ("staff", "admin"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Role must be staff or admin.",
        )
    if body.scope not in ("organization", "workspace"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Access must be the whole organization or chosen workspaces.",
        )

    # Only workspaces of this company can be handed out. Without this the ids
    # come straight off the request body, so an owner could name a workspace
    # belonging to somebody else's tenant and grant their own invitee access to
    # it.
    if body.scope == "workspace" and body.workspace_ids:
        theirs = set(await store.org_repo.workspace_ids_in_organization(organization_id))
        stray = [w for w in body.workspace_ids if w not in theirs]
        if stray:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Those workspaces are not part of this organization.",
            )

    token = await store.workspace_repo.create_invite(
        body.email,
        organization_id=organization_id,
        role=body.role,
        scope=body.scope,
        workspace_ids=body.workspace_ids,
    )
    if not token:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create invite",
        )

    organizations = await store.org_repo.get_memberships(user_id)
    org_name = next(
        (o["name"] for o in organizations if o["organization_id"] == organization_id),
        "your team",
    )
    inviter_name = user_data["user_info"].get("name") or user_data["user_info"].get("email", "Your team")

    try:
        invite_url = send_workspace_invite(
            to_email=body.email,
            workspace_name=org_name,
            token=token,
            inviter_name=inviter_name,
        )
        await store.org_repo.record_event(
            organization_id=organization_id,
            event_type="invite_sent",
            actor_user_id=user_id,
            subject_email=body.email,
            detail={"role": body.role, "scope": body.scope, "email_delivered": True},
        )
        return {
            "message": f"Invite sent to {body.email}",
            "email_sent": True,
            "invite_url": invite_url,
        }
    except EmailNotConfigured as e:
        logger.warning(f"Invite created for {body.email} but email is not configured: {e}")
    except Exception as e:
        logger.error(f"Invite created for {body.email} but sending failed: {e}", exc_info=True)

    # Recorded as sent either way, with whether the email actually left. An
    # invite the owner has to relay by hand is still an invite, and a history
    # that only lists the ones the mail server accepted would be wrong on exactly the
    # occasions somebody goes looking.
    await store.org_repo.record_event(
        organization_id=organization_id,
        event_type="invite_sent",
        actor_user_id=user_id,
        subject_email=body.email,
        detail={"role": body.role, "scope": body.scope, "email_delivered": False},
    )

    return {
        "message": f"Invite created for {body.email}, but the email could not be sent. Share this link with them.",
        "email_sent": False,
        "invite_url": f"{app_url()}/#/invite/{token}",
    }


@organizations_router.delete("/{organization_id}/invites/{invite_id}")
async def revoke_organization_invite(
    organization_id: int = Path(...),
    invite_id: int = Path(...),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Withdraw an invite that has not been accepted yet.

    The offer was sent by mistake, or to somebody who has since left, or with
    the wrong access. Until now the only way out was to wait seven days for it
    to expire, so an owner who mistyped an address had a live token sitting in
    a stranger's inbox and no way to stop it.

    Whoever may invite may withdraw, which is owners and admins.

    An invite id this caller may not cancel is 404, not 403: ids are sequential
    integers, so a 403 would let anyone map which invites exist by walking them.
    Naming an organization the caller does not belong to is still 403, from
    assert_organization_capability, which every route here shares. Verified over
    HTTP: another tenant's owner gets 404 through their own organization and 403
    through this one, and the invite stays pending either way.
    """
    user_id = user_data["user_id"]
    await assert_organization_capability(
        store, user_id, organization_id, Capability.INVITE_MEMBER
    )

    revoked = await store.workspace_repo.revoke_invite(invite_id, organization_id)
    if not revoked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="That invite is not pending, or does not exist.",
        )

    await store.org_repo.record_event(
        organization_id=organization_id,
        event_type="invite_revoked",
        actor_user_id=user_id,
        subject_email=revoked["email"],
    )

    return {"message": f"Invite to {revoked['email']} cancelled", "id": revoked["id"]}


class MemberAccessRequest(BaseModel):
    """What somebody may see, and what they may do.

    Both in one request because they are one decision to the person making it,
    and because changing them separately leaves a moment where the two
    disagree. Either may be omitted to leave it as it is.
    """
    # 'organization' for every workspace, 'workspace' for a chosen set.
    scope: Optional[str] = None
    workspace_ids: List[int] = []
    # 'member' or 'admin'. Ownership is not transferred through this path.
    role: Optional[str] = None


@organizations_router.patch("/{organization_id}/members/{member_user_id}/access")
async def set_member_access(
    organization_id: int = Path(...),
    member_user_id: int = Path(...),
    body: MemberAccessRequest = ...,
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Change how far an existing member's access reaches.

    Reach used to be fixed at invite time, so moving somebody from one
    workspace to another, or from a single workspace to the whole
    organization, meant deleting them and inviting again — which also churned
    the seat count. This changes it in place.

    Owners and admins only, since it hands out access.
    """
    user_id = user_data["user_id"]
    await assert_organization_capability(
        store, user_id, organization_id, Capability.CHANGE_MEMBER_ACCESS
    )

    if body.role is not None:
        if body.role not in ("staff", "admin"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A person can be staff or an admin. Ownership is transferred separately.",
            )
        # Promoting yourself is how an admin would become an owner by degrees.
        if member_user_id == user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You cannot change your own role.",
            )
        if not await store.org_repo.set_member_role(organization_id, member_user_id, body.role):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Could not change this member's role. An owner's role cannot be changed here.",
            )

    if body.scope is not None:
        if body.scope not in ("organization", "workspace"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown access scope.")

        if body.scope == "workspace" and not body.workspace_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Choose at least one workspace, or give them access to every workspace.",
            )

        ok = await store.org_repo.set_member_access(
            organization_id, member_user_id, body.scope, body.workspace_ids
        )
        # A refusal is a refusal. This used to be tolerated when body.role was
        # "admin", from a time when set_member_access declined to narrow an
        # admin and a false meant "expected, carry on". Admins can be scoped
        # now, and the only remaining falses are an owner, a member who is not
        # there, and a scope that is not a scope. Every one of those deserves to
        # be said out loud.
        #
        # It was also reading the wrong value, in the direction that hides
        # failures rather than invents them: body.role is the role being SET,
        # not the role held, so a request that happened to carry role="admin"
        # would swallow a genuine failure and answer 200. Nothing sends both
        # today, which is luck rather than design.
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Could not change access for this member.",
            )

    await store.org_repo.record_event(
        organization_id=organization_id,
        event_type="member_access_changed",
        actor_user_id=user_id,
        subject_user_id=member_user_id,
        subject_email=await store.user_repo.get_email_from_user_id(member_user_id),
        detail={
            "role": body.role,
            "scope": body.scope,
            "workspace_ids": body.workspace_ids,
        },
    )

    # Tell them, rather than waiting for a refresh they have no reason to make.
    #
    # Their browser holds the workspace list, the document list and the
    # conversation list in memory, fetched when they signed in. Changing their
    # access changed none of that, so a member kept seeing a workspace they had
    # just lost until they happened to reload — which for a revocation is the
    # wrong way round.
    try:
        await websocket_manager.send_message(
            str(member_user_id),
            "access_changed",
            {"organization_id": organization_id},
        )
    except Exception as e:
        # They will pick it up on their next load. Not a reason to fail a
        # change that has already been made.
        logger.warning(f"Could not notify user {member_user_id} of access change: {e}")

    # Seats are unchanged: they are still one member of the organization. No
    # Stripe sync here on purpose, so moving somebody between workspaces never
    # produces an invoice.
    return {
        "message": "Updated",
        "scope": body.scope,
        "workspace_ids": body.workspace_ids,
        "role": body.role,
    }


# A reset link an administrator hands over by hand (2026-12-11).
#
# Without a mail server, "Forgot password" sends nothing, and a self-hosted
# install often has none: a member who forgot their password was locked out
# for good. This makes the same one-time token the email would carry and
# shows it to the administrator, who passes it on. It lasts a day rather than
# an hour, because it travels through a person, not an inbox.
#
# Who may issue one for whom: never for yourself (change it in Settings),
# never for an owner, and an admin only for staff. Otherwise an admin could
# reset the owner's password, or another admin's, and sign in as them.
ADMIN_RESET_LINK_TTL = timedelta(hours=24)
_ROLE_RANK = {"owner": 3, "admin": 2, "staff": 1, "member": 1}


@organizations_router.post("/{organization_id}/members/{member_user_id}/reset-link")
async def issue_member_reset_link(
    organization_id: int = Path(...),
    member_user_id: int = Path(...),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    user_id = user_data["user_id"]
    await assert_organization_capability(
        store, user_id, organization_id, Capability.CHANGE_MEMBER_ACCESS
    )
    if member_user_id == user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Change your own password in Settings.",
        )
    actor_role = await store.org_repo.get_role(organization_id, user_id)
    target_role = await store.org_repo.get_role(organization_id, member_user_id)
    if target_role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not a member of this organization.")
    if target_role == "owner" or _ROLE_RANK.get(target_role, 3) >= _ROLE_RANK.get(actor_role, 0):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only issue a reset link for someone with a lower role than yours.",
        )

    raw = secrets.token_urlsafe(32)
    await store.auth_repo.create_reset_token(
        member_user_id, hash_token(raw), ADMIN_RESET_LINK_TTL
    )
    await store.org_repo.record_event(
        organization_id=organization_id,
        event_type="password_reset_link_issued",
        actor_user_id=user_id,
        subject_user_id=member_user_id,
        subject_email=await store.user_repo.get_email_from_user_id(member_user_id),
    )
    logger.info("User %s issued a reset link for user %s", user_id, member_user_id)
    return {
        "url": f"{app_url()}/#/reset-password/{raw}",
        "expires_in_hours": int(ADMIN_RESET_LINK_TTL.total_seconds() // 3600),
    }


@organizations_router.delete("/{organization_id}/members/{member_user_id}")
async def remove_organization_member(
    organization_id: int = Path(...),
    member_user_id: int = Path(...),
    user_data: Dict = Depends(authenticate_user),
    store: RepositoryManager = Depends(get_store),
):
    """Remove somebody from the organization entirely.

    The workspace-level removal only detaches them from one workspace, which
    does nothing visible for a member whose access is organization-wide. This
    is the one that ends their access and stops their seat being charged.
    """
    user_id = user_data["user_id"]
    await assert_organization_capability(
        store, user_id, organization_id, Capability.REMOVE_MEMBER
    )

    if member_user_id == user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot remove yourself. Delete the account instead.",
        )

    # Read the name while they are still a member of it, so the message they
    # get can say which company they have lost rather than "access changed".
    organization_name = next(
        (
            m["name"]
            for m in await store.org_repo.get_memberships(member_user_id)
            if m["organization_id"] == organization_id
        ),
        "the organization",
    )

    # The address is read before the removal, because afterwards the membership
    # row it would be joined through is gone.
    subject_email = await store.user_repo.get_email_from_user_id(member_user_id)
    removed = await store.org_repo.remove_member(
        organization_id,
        member_user_id,
        actor_user_id=user_id,
        subject_email=subject_email,
    )
    if not removed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not remove this member. An organization must keep at least one owner.",
        )

    # Tell them they are out.
    #
    # Narrowing somebody's access sent this; removing them entirely did not, so
    # the stronger act was the quieter one. The rows were gone and every new
    # request would have been refused, but their browser holds the workspace,
    # document and conversation lists it fetched at sign-in, and nothing asked
    # it to look again. To the owner who had just removed them, and to the
    # person still looking at the screen, that reads as access surviving
    # removal.
    #
    # The client re-resolves the organization on this event, which now refuses
    # them, so it clears the tenant and sends them wherever they belong next.
    # Its own event, not access_changed. Being removed is a different thing
    # from having your reach narrowed, and it needs a different sentence: the
    # client can say which company is gone instead of quietly re-resolving and
    # leaving somebody to work out why the screen changed.
    try:
        await websocket_manager.send_message(
            str(member_user_id),
            "removed_from_organization",
            {"organization_id": organization_id, "organization_name": organization_name},
        )
    except Exception as e:
        # Removal has already happened and is already enforced server side.
        # Their next load picks it up regardless.
        logger.warning(f"Could not notify user {member_user_id} of removal: {e}")

    return {
        "message": "Member removed",
        "user_id": member_user_id,
        "organization_name": organization_name,
    }
