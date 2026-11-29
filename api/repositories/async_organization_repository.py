"""Organization (tenant) queries.

The organization is the billing entity and the security boundary. Membership is
recorded in organization_members rather than inferred from how many workspaces
somebody happens to own, which is what the earlier "owns zero workspaces means
they are an invitee" proxy did.
"""
from typing import Any, Dict, List, Optional
import logging

from sqlalchemy import select, func
from sqlalchemy.orm import aliased

from .async_base_repository import AsyncBaseRepository
from ..models.orm_models import (
    Organization,
    OrganizationEvent,
    OrganizationMember,
    Workspace as WorkspaceORM,
)

logger = logging.getLogger(__name__)

# Ranked so the strongest role wins when a user somehow holds several.
_ROLE_RANK = {"owner": 3, "admin": 2, "staff": 1, "member": 1}


class AsyncOrganizationRepository(AsyncBaseRepository):
    """Async repository for organization and membership operations."""

    async def create_organization(self, name: str, owner_user_id: int) -> Optional[int]:
        """Create an organization and record its owner. Returns the new id."""
        async with self.get_async_session() as session:
            try:
                org = Organization(name=name)
                session.add(org)
                await session.flush()
                session.add(
                    OrganizationMember(
                        organization_id=org.id,
                        user_id=owner_user_id,
                        role="owner",
                    )
                )
                await session.commit()
                logger.info(f"Created organization {org.id} ('{name}') owned by user {owner_user_id}")
                return org.id
            except Exception as e:
                await session.rollback()
                logger.error(f"Error creating organization '{name}': {e}", exc_info=True)
                return None

    async def rename_organization(self, organization_id: int, name: str) -> bool:
        """Rename an organization. Authorization is the caller's responsibility."""
        async with self.get_async_session() as session:
            try:
                org = await session.get(Organization, organization_id)
                if not org:
                    return False
                org.name = name
                await session.commit()
                logger.info(f"Renamed organization {organization_id} to '{name}'")
                return True
            except Exception as e:
                await session.rollback()
                logger.error(f"Error renaming organization {organization_id}: {e}", exc_info=True)
                return False

    async def set_status(self, organization_id: int, status: str) -> bool:
        """Set a tenant to "active" or "suspended". Caller authorizes.

        Suspended blocks sign-in for every member of the org on their next
        request (the check is live in resolve_session), while leaving all of the
        org's data in place. Setting it back to "active" restores access with
        nothing lost. This is the whole access switch for the hosted service.
        """
        if status not in ("active", "suspended"):
            raise ValueError(f"Unknown organization status: {status!r}")
        async with self.get_async_session() as session:
            try:
                org = await session.get(Organization, organization_id)
                if not org:
                    return False
                org.status = status
                await session.commit()
                logger.info("Set organization %s status to %s", organization_id, status)
                return True
            except Exception as e:
                await session.rollback()
                logger.error(
                    "Error setting organization %s status: %s",
                    organization_id,
                    e,
                    exc_info=True,
                )
                return False

    async def set_stripe_ids(
        self,
        organization_id: int,
        stripe_customer_id: Optional[str],
        stripe_subscription_id: Optional[str],
    ) -> bool:
        """Record the Stripe customer and subscription behind a tenant, so a
        later lifecycle webhook can find this org by its customer id."""
        async with self.get_async_session() as session:
            try:
                org = await session.get(Organization, organization_id)
                if not org:
                    return False
                org.stripe_customer_id = stripe_customer_id
                org.stripe_subscription_id = stripe_subscription_id
                await session.commit()
                return True
            except Exception as e:
                await session.rollback()
                logger.error(
                    "Error setting stripe ids on organization %s: %s",
                    organization_id,
                    e,
                    exc_info=True,
                )
                return False

    async def get_org_id_by_stripe_customer(self, stripe_customer_id: str) -> Optional[int]:
        """The organization a Stripe customer belongs to, or None.

        Keyed by customer id, which a subscription webhook always carries. One
        customer maps to one org here, because the hosted flow creates exactly
        one org per checkout.
        """
        if not stripe_customer_id:
            return None
        async with self.get_async_session() as session:
            return (
                await session.execute(
                    select(Organization.id).where(
                        Organization.stripe_customer_id == stripe_customer_id
                    )
                )
            ).scalars().first()

    async def delete_organization(self, organization_id: int) -> bool:
        """Delete an organization and everything cascading from it."""
        async with self.get_async_session() as session:
            try:
                org = await session.get(Organization, organization_id)
                if not org:
                    return False
                await session.delete(org)
                await session.commit()
                logger.info(f"Deleted organization {organization_id}")
                return True
            except Exception as e:
                await session.rollback()
                logger.error(f"Error deleting organization {organization_id}: {e}", exc_info=True)
                return False

    async def list_organizations(self) -> List[Dict[str, Any]]:
        """Every tenant with its status and member count, for the admin CLI.

        Small-scale on purpose: this is an operator command run by hand, not a
        request path, so a per-row count is fine.
        """
        async with self.get_async_session() as session:
            try:
                rows = (
                    await session.execute(
                        select(Organization).order_by(Organization.id)
                    )
                ).scalars().all()
                out: List[Dict[str, Any]] = []
                for org in rows:
                    count = (
                        await session.execute(
                            select(func.count(OrganizationMember.id)).where(
                                OrganizationMember.organization_id == org.id
                            )
                        )
                    ).scalar_one()
                    out.append(
                        {
                            "organization_id": org.id,
                            "name": org.name,
                            "status": org.status,
                            "members": count,
                        }
                    )
                return out
            except Exception as e:
                logger.error("Error listing organizations: %s", e, exc_info=True)
                return []

    async def get_memberships(self, user_id: int) -> List[Dict[str, Any]]:
        """Every organization this user belongs to, with their role in each."""
        async with self.get_async_session() as session:
            try:
                stmt = (
                    select(Organization, OrganizationMember.role)
                    .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
                    .where(OrganizationMember.user_id == user_id)
                    .order_by(Organization.id)
                )
                rows = (await session.execute(stmt)).all()
                return [
                    {"organization_id": org.id, "name": org.name, "role": role}
                    for org, role in rows
                ]
            except Exception as e:
                logger.error(f"Error listing memberships for user {user_id}: {e}", exc_info=True)
                return []

    async def get_role(self, organization_id: int, user_id: int) -> Optional[str]:
        """The user's role in an organization, or None if they are not a member."""
        async with self.get_async_session() as session:
            try:
                stmt = select(OrganizationMember.role).where(
                    OrganizationMember.organization_id == organization_id,
                    OrganizationMember.user_id == user_id,
                )
                return (await session.execute(stmt)).scalar_one_or_none()
            except Exception as e:
                logger.error(
                    f"Error getting role for user {user_id} in org {organization_id}: {e}",
                    exc_info=True,
                )
                return None

    async def add_member(self, organization_id: int, user_id: int, role: str = "staff") -> bool:
        """Add a member, leaving an existing membership untouched."""
        async with self.get_async_session() as session:
            try:
                existing = (
                    await session.execute(
                        select(OrganizationMember).where(
                            OrganizationMember.organization_id == organization_id,
                            OrganizationMember.user_id == user_id,
                        )
                    )
                ).scalar_one_or_none()
                if existing:
                    return True
                session.add(
                    OrganizationMember(
                        organization_id=organization_id,
                        user_id=user_id,
                        role=role,
                    )
                )
                await session.commit()
                logger.info(f"Added user {user_id} to org {organization_id} as {role}")
                return True
            except Exception as e:
                await session.rollback()
                logger.error(
                    f"Error adding user {user_id} to org {organization_id}: {e}", exc_info=True
                )
                return False

    async def remove_member(
        self,
        organization_id: int,
        user_id: int,
        actor_user_id: Optional[int] = None,
        subject_email: Optional[str] = None,
    ) -> bool:
        """Remove somebody from an organization entirely. Refuses the last owner.

        actor_user_id and subject_email are for the record this writes, not for
        authorization, which is the route's job. Both default to None so a
        caller that does not know them still removes the member rather than
        failing, and the event simply says less.

        Also clears their workspace assignments inside this organization.
        Deleting only the organization_members row left the workspace_members
        rows behind, and access is granted by either, so a "removed" member
        kept every workspace they had been assigned to — and got them back
        silently if they were ever re-added.
        """
        async with self.get_async_session() as session:
            try:
                member = (
                    await session.execute(
                        select(OrganizationMember).where(
                            OrganizationMember.organization_id == organization_id,
                            OrganizationMember.user_id == user_id,
                        )
                    )
                ).scalar_one_or_none()
                if not member:
                    return False

                if member.role == "owner":
                    owners = (
                        await session.execute(
                            select(func.count(OrganizationMember.id)).where(
                                OrganizationMember.organization_id == organization_id,
                                OrganizationMember.role == "owner",
                            )
                        )
                    ).scalar() or 0
                    if owners <= 1:
                        logger.warning(
                            f"Refusing to remove the last owner of org {organization_id}"
                        )
                        return False

                from ..models.orm_models import WorkspaceMember

                assignments = (await session.execute(
                    select(WorkspaceMember)
                    .join(WorkspaceORM, WorkspaceORM.id == WorkspaceMember.workspace_id)
                    .where(
                        WorkspaceMember.user_id == user_id,
                        WorkspaceORM.organization_id == organization_id,
                    )
                )).scalars().all()
                for assignment in assignments:
                    await session.delete(assignment)

                # What they were, captured before the row goes. After the
                # delete there is nothing left to read it from, and "removed a
                # member" without saying which role tells the reader almost
                # nothing a year later.
                removed_role = member.role
                removed_scope = member.scope

                await session.delete(member)

                # Same transaction as the delete, deliberately. An event that can
                # commit without the change, or a change without the event, is
                # worse than no event at all: invites marked accepted while
                # creating no membership is exactly that, and it stranded two of
                # the first four people invited here.
                session.add(OrganizationEvent(
                    organization_id=organization_id,
                    actor_user_id=actor_user_id,
                    subject_user_id=user_id,
                    subject_email=subject_email,
                    event_type="member_removed",
                    detail={
                        "role": removed_role,
                        "scope": removed_scope,
                        "workspace_assignments_cleared": len(assignments),
                    },
                ))

                await session.commit()
                logger.info(
                    f"Removed user {user_id} from org {organization_id} "
                    f"and {len(assignments)} workspace assignment(s)"
                )
                return True
            except Exception as e:
                await session.rollback()
                logger.error(
                    f"Error removing user {user_id} from org {organization_id}: {e}", exc_info=True
                )
                return False

    async def deletion_impact(self, user_id: int) -> Dict[str, Any]:
        """What deleting this account destroys, for saying so before it happens.

        The owner holds the card and the Stripe customer, so their leaving ends
        the subscription whatever else is true. An organization with no payer
        cannot be used at all, which is why ownership is not handed on: it would
        give somebody a company nobody can pay for. The honest thing is to say
        plainly what goes and let them decide.

        Read-only. Nothing here changes anything.
        """
        from ..models.orm_models import File as FileORM

        organizations: List[Dict[str, Any]] = []
        async with self.get_async_session() as session:
            for membership in await self.get_memberships(user_id):
                if membership["role"] != "owner":
                    continue
                org_id = membership["organization_id"]

                others = [
                    m for m in await self.list_members(org_id)
                    if m["user_id"] != user_id
                ]
                workspace_ids = (await session.execute(
                    select(WorkspaceORM.id).where(WorkspaceORM.organization_id == org_id)
                )).scalars().all()
                documents = 0
                if workspace_ids:
                    documents = (await session.execute(
                        select(func.count(FileORM.id)).where(
                            FileORM.workspace_id.in_(workspace_ids)
                        )
                    )).scalar() or 0

                organizations.append({
                    "organization_id": org_id,
                    "name": membership["name"],
                    # Counted rather than listed. Somebody deciding whether to
                    # delete needs the size of what they are about to destroy,
                    # not their colleagues' addresses.
                    "other_members": len(others),
                    "documents": documents,
                    "workspaces": len(workspace_ids),
                })

        return {
            "organizations": organizations,
            "loses_access": sum(o["other_members"] for o in organizations),
            "documents_deleted": sum(o["documents"] for o in organizations),
        }

    async def record_event(
        self,
        organization_id: int,
        event_type: str,
        actor_user_id: Optional[int] = None,
        subject_user_id: Optional[int] = None,
        subject_email: Optional[str] = None,
        detail: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record something that happened to this team.

        For callers whose change is already committed and cannot share a
        transaction, such as a route that just sent an email. Where the change
        and the record CAN share one, they must: see remove_member.

        Never raises. Losing the audit line is bad; failing the invite or the
        removal because the audit line failed is worse, and the caller has
        already done the thing by the time most of these are written.
        """
        try:
            async with self.get_async_session() as session:
                session.add(OrganizationEvent(
                    organization_id=organization_id,
                    actor_user_id=actor_user_id,
                    subject_user_id=subject_user_id,
                    subject_email=subject_email,
                    event_type=event_type,
                    detail=detail or {},
                ))
                await session.commit()
        except Exception as e:
            logger.error(
                f"Could not record {event_type} for org {organization_id}: {e}",
                exc_info=True,
            )

    async def list_events(
        self, organization_id: int, limit: int = 50
    ) -> List[Dict[str, Any]]:
        """This team's history, newest first.

        The actor's address is joined in rather than stored, so a rename shows
        the current one. The subject's address IS stored, because an invite
        names an address that may never become an account.
        """
        from ..models.orm_models import User

        async with self.get_async_session() as session:
            actor = aliased(User)
            rows = (await session.execute(
                select(
                    OrganizationEvent.id,
                    OrganizationEvent.event_type,
                    OrganizationEvent.subject_email,
                    OrganizationEvent.detail,
                    OrganizationEvent.created_at,
                    actor.email.label("actor_email"),
                )
                .outerjoin(actor, actor.id == OrganizationEvent.actor_user_id)
                .where(OrganizationEvent.organization_id == organization_id)
                .order_by(OrganizationEvent.created_at.desc(), OrganizationEvent.id.desc())
                .limit(limit)
            )).all()

        return [
            {
                "id": r.id,
                "event_type": r.event_type,
                "subject_email": r.subject_email,
                "actor_email": r.actor_email,
                "detail": r.detail or {},
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]

    async def list_members(self, organization_id: int) -> List[Dict[str, Any]]:
        """Members of an organization with their roles, strongest role first."""
        from ..models.orm_models import User

        async with self.get_async_session() as session:
            try:
                stmt = (
                    select(
                        User.id,
                        User.email,
                        OrganizationMember.role,
                        OrganizationMember.joined_at,
                        OrganizationMember.scope,
                    )
                    .join(OrganizationMember, OrganizationMember.user_id == User.id)
                    .where(OrganizationMember.organization_id == organization_id)
                )
                rows = (await session.execute(stmt)).all()

                # Which workspaces each member is explicitly assigned to. Needed
                # to render, and to edit, the reach of somebody already in the
                # organization: without it the UI can only set access at invite
                # time and never change it afterwards.
                from ..models.orm_models import WorkspaceMember
                assignment_rows = (await session.execute(
                    select(WorkspaceMember.user_id, WorkspaceMember.workspace_id)
                    .join(WorkspaceORM, WorkspaceORM.id == WorkspaceMember.workspace_id)
                    .where(WorkspaceORM.organization_id == organization_id)
                )).all()
                assigned: Dict[int, List[int]] = {}
                for uid, wid in assignment_rows:
                    assigned.setdefault(uid, []).append(wid)

                members = [
                    {
                        "user_id": uid,
                        "email": email,
                        "role": role,
                        "joined_at": joined,
                        # The owner's reach is the whole company, whatever the
                        # column says, because the company is theirs. An admin's
                        # is whatever they were given: admin describes what they
                        # may do, not how far they can see, so an admin confined
                        # to two workspaces now reports two.
                        "scope": "organization" if role == "owner" else scope,
                        "workspace_ids": sorted(assigned.get(uid, [])),
                        # Only the owner's reach is fixed. Everyone else's is the
                        # owner's to set, which is the whole point of the picker.
                        "can_edit_access": role != "owner",
                    }
                    for uid, email, role, joined, scope in rows
                ]
                members.sort(key=lambda m: (-_ROLE_RANK.get(m["role"], 0), m["email"] or ""))
                return members
            except Exception as e:
                logger.error(f"Error listing members of org {organization_id}: {e}", exc_info=True)
                return []

    async def set_member_access(
        self,
        organization_id: int,
        user_id: int,
        scope: str,
        workspace_ids: Optional[List[int]] = None,
    ) -> bool:
        """Change how far an existing member's access reaches.

        scope='organization' gives them every workspace in the tenant, now and
        later. scope='workspace' limits them to workspace_ids, replacing
        whatever they had.

        Refuses to touch an owner, whose reach is the company itself.

        Admins can be scoped. This refused them too, on the reasoning that
        narrowing an administrator would leave somebody who manages the
        organization without seeing it — which mistook admin for a second kind
        of owner. Admin says what you may do inside a workspace: upload, delete,
        assign staff. How many workspaces that covers is a separate question,
        and it is the owner's to answer. The refusal made "an admin for the
        Dentist workspace only" impossible to express, and it did so silently:
        the picker appeared, the change was sent, and the answer came back false.
        """
        from ..models.orm_models import WorkspaceMember

        if scope not in ("organization", "workspace"):
            logger.error(f"Invalid scope {scope!r}")
            return False

        async with self.get_async_session() as session:
            try:
                member = (await session.execute(
                    select(OrganizationMember).where(
                        OrganizationMember.organization_id == organization_id,
                        OrganizationMember.user_id == user_id,
                    )
                )).scalar_one_or_none()
                if not member:
                    return False
                if member.role == "owner":
                    logger.warning(
                        f"Refusing to scope user {user_id}, who owns org {organization_id}"
                    )
                    return False

                member.scope = scope

                # Only workspaces in this organization may be assigned, so a
                # crafted request cannot grant access to another tenant's.
                allowed = set((await session.execute(
                    select(WorkspaceORM.id).where(WorkspaceORM.organization_id == organization_id)
                )).scalars().all())
                requested = {int(w) for w in (workspace_ids or [])} & allowed

                existing = (await session.execute(
                    select(WorkspaceMember)
                    .join(WorkspaceORM, WorkspaceORM.id == WorkspaceMember.workspace_id)
                    .where(
                        WorkspaceMember.user_id == user_id,
                        WorkspaceORM.organization_id == organization_id,
                    )
                )).scalars().all()
                have = {row.workspace_id: row for row in existing}

                if scope == "organization":
                    # Reach no longer comes from assignments. Clear them so
                    # narrowing later starts from a blank slate rather than
                    # silently restoring an old set.
                    for row in existing:
                        await session.delete(row)
                else:
                    for wid in have.keys() - requested:
                        await session.delete(have[wid])
                    # The assignment carries the role they hold in the company.
                    #
                    # Hardcoding "staff" here demoted an admin the moment their
                    # reach was narrowed: they kept the admin badge in the
                    # members list and lost the ability to upload into the very
                    # workspace they had just been given, because the assignment
                    # row is what the workspace role check reads. Narrowing is
                    # about how far, never about what.
                    for wid in requested - have.keys():
                        session.add(WorkspaceMember(
                            workspace_id=wid, user_id=user_id, role=member.role
                        ))
                    # And keep the ones they already had in step, for the same
                    # reason: a member promoted to admin while workspace-scoped
                    # would otherwise stay staff everywhere it counts.
                    for wid in requested & have.keys():
                        have[wid].role = member.role

                await session.commit()
                logger.info(
                    f"Set user {user_id} in org {organization_id} to {scope} "
                    f"({sorted(requested) if scope == 'workspace' else 'all workspaces'})"
                )
                return True
            except Exception as e:
                await session.rollback()
                logger.error(
                    f"Error setting access for user {user_id} in org {organization_id}: {e}",
                    exc_info=True,
                )
                return False

    async def set_member_role(self, organization_id: int, user_id: int, role: str) -> bool:
        """Change somebody's role within an organization.

        Only 'member' and 'admin' are settable. Ownership is not handed over
        through this path: transferring it is a different, rarer act that
        should be deliberate, and allowing it here would let an admin quietly
        promote themselves.

        Refuses to change an owner's role at all, which also means the last
        owner cannot demote themselves and leave a tenant nobody can bill for.
        """
        if role not in ("staff", "admin"):
            logger.error(f"Refusing to set unsupported role {role!r}")
            return False

        async with self.get_async_session() as session:
            try:
                member = (await session.execute(
                    select(OrganizationMember).where(
                        OrganizationMember.organization_id == organization_id,
                        OrganizationMember.user_id == user_id,
                    )
                )).scalar_one_or_none()
                if not member:
                    return False
                if member.role == "owner":
                    logger.warning(
                        f"Refusing to change the role of owner {user_id} in org {organization_id}"
                    )
                    return False

                member.role = role

                # Their workspace assignments carry the role too, so promoting
                # a workspace-scoped member actually promotes them.
                #
                # The workspace role check reads the assignment row, not the
                # organization one, for anybody confined to a set of
                # workspaces. Left behind, a staff member promoted to admin
                # kept the admin badge in the members list and still could not
                # upload anywhere, and an admin demoted to staff kept
                # uploading. The badge and the behaviour have to move together.
                from ..models.orm_models import WorkspaceMember

                assignments = (await session.execute(
                    select(WorkspaceMember)
                    .join(WorkspaceORM, WorkspaceORM.id == WorkspaceMember.workspace_id)
                    .where(
                        WorkspaceMember.user_id == user_id,
                        WorkspaceORM.organization_id == organization_id,
                    )
                )).scalars().all()
                for assignment in assignments:
                    assignment.role = role

                await session.commit()
                logger.info(
                    f"User {user_id} is now {role} in org {organization_id} "
                    f"({len(assignments)} workspace assignment(s) updated)"
                )
                return True
            except Exception as e:
                await session.rollback()
                logger.error(
                    f"Error setting role for user {user_id} in org {organization_id}: {e}",
                    exc_info=True,
                )
                return False

    async def workspace_ids_in_organization(self, organization_id: int) -> List[int]:
        """Every workspace belonging to this organization.

        Used to check that workspaces named in a request actually belong to the
        tenant doing the naming. Ids arriving in a request body are just
        integers; without this an owner could grant their invitee access to a
        workspace in somebody else's company.
        """
        async with self.get_async_session() as session:
            try:
                rows = await session.execute(
                    select(WorkspaceORM.id).where(
                        WorkspaceORM.organization_id == organization_id
                    )
                )
                return list(rows.scalars().all())
            except Exception as e:
                logger.error(
                    f"Error listing workspaces for org {organization_id}: {e}", exc_info=True
                )
                return []

    async def count_members(self, organization_id: int) -> int:
        """Seats consumed by this organization."""
        async with self.get_async_session() as session:
            try:
                stmt = select(func.count(OrganizationMember.id)).where(
                    OrganizationMember.organization_id == organization_id
                )
                return int((await session.execute(stmt)).scalar() or 0)
            except Exception as e:
                logger.error(f"Error counting members of org {organization_id}: {e}", exc_info=True)
                return 0

    async def accessible_workspace_ids(self, user_id: int) -> List[int]:
        """Every workspace the user may read, via organization membership.

        Access follows the tenant: belonging to an organization grants access to
        that organization's workspaces.
        """
        async with self.get_async_session() as session:
            try:
                stmt = (
                    select(WorkspaceORM.id)
                    .join(
                        OrganizationMember,
                        OrganizationMember.organization_id == WorkspaceORM.organization_id,
                    )
                    .where(OrganizationMember.user_id == user_id)
                )
                return sorted({r for r in (await session.execute(stmt)).scalars().all()})
            except Exception as e:
                logger.error(
                    f"Error listing accessible workspaces for user {user_id}: {e}", exc_info=True
                )
                return []

    async def get_organization_for_workspace(self, workspace_id: int) -> Optional[int]:
        """The organization that owns a workspace."""
        async with self.get_async_session() as session:
            try:
                stmt = select(WorkspaceORM.organization_id).where(WorkspaceORM.id == workspace_id)
                return (await session.execute(stmt)).scalar_one_or_none()
            except Exception as e:
                logger.error(f"Error resolving org for workspace {workspace_id}: {e}", exc_info=True)
                return None
