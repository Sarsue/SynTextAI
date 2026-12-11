import React, { useCallback, useEffect, useState } from 'react';
import { apiFetch } from '../api';
import { KeyRound, X } from 'lucide-react';

import { useUserContext } from '../UserContext';
import { useToast } from '../contexts/ToastContext';
import { parseServerTime } from '../utils/serverTime';
import { getLanguage, t, useT } from '../i18n';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
    AlertDialog,
    AlertDialogCancel,
    AlertDialogContent,
    AlertDialogFooter,
    AlertDialogHeader,
    AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';

interface Workspace {
    id: number;
    name: string;
}

interface PendingInvite {
    id: number;
    email: string;
    expires_at?: string;
}

interface OrgMember {
    user_id: number;
    email: string;
    role: string;
    scope: string;
    workspace_ids: number[];
    can_edit_access: boolean;
}

function describeTeamEvent(ev: any): string {
    const who = ev.subject_email || t('someone');
    const by = ev.actor_email ? ' ' + t('by {actor}', { actor: ev.actor_email }) : '';
    const roleName = ev.detail?.role === 'admin' ? t('Admin') : ev.detail?.role === 'staff' ? t('Staff') : ev.detail?.role;
    const role = roleName ? ' ' + t('as {role}', { role: roleName }) : '';
    switch (ev.event_type) {
        case 'invite_sent':
            return ev.detail?.email_delivered === false
                ? `${t('Invited {who}', { who })}${role}${by}, ${t('email not delivered')}`
                : `${t('Invited {who}', { who })}${role}${by}`;
        case 'invite_revoked':
            return `${t('Cancelled the invite to {who}', { who })}${by}`;
        case 'invite_accepted':
            return t('{who} joined', { who });
        case 'member_removed':
            return `${t('Removed {who}', { who })}${role}${by}`;
        case 'member_access_changed':
            return `${t('Changed access for {who}', { who })}${role}${by}`;
        default:
            return `${ev.event_type} ${who}${by}`;
    }
}

function formatEventTime(value?: string | null): string {
    const d = parseServerTime(value);
    if (!d) return '';
    return d.toLocaleString(getLanguage(), {
        month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
    });
}

/**
 * The people in this company, and what each of them can reach.
 *
 * Lifted out of a dialog in WorkspaceSelector, behaviour unchanged. It used to
 * sit behind a button beside the workspace list, which put the company's
 * members behind a control about workspaces, and left Settings with no answer
 * to "who is on my team". One home now; the workspace selector links here.
 *
 * The organization, not the workspace. An invite makes somebody a member of the
 * company, and which workspaces they reach is set per person on the rows below,
 * so naming a workspace at the top promised a scope this panel never had.
 *
 * What the dialog did on open, this does on mount. There is no open event any
 * more: arriving at the section IS the open.
 */
const TeamPanel: React.FC = () => {
    const { user, activeOrganizationId, orgContext } = useUserContext();
    const { addToast } = useToast();
    useT();
    const [workspaces, setWorkspaces]
 = useState<Workspace[]>([]);
    // existed. Removed rather than kept warm for a caller that never came.
    const [pendingInvites, setPendingInvites] = useState<PendingInvite[]>([]);
    const [cancellingInviteId, setCancellingInviteId] = useState<number | null>(null);
    // Reach belongs to the organization, not to one workspace, so it is read
    // from the organization endpoint rather than the workspace's member list.
    const [orgMembers, setOrgMembers] = useState<OrgMember[]>([]);
    const [savingAccessFor, setSavingAccessFor] = useState<number | null>(null);
    const [memberToRemove, setMemberToRemove] = useState<OrgMember | null>(null);
    // A one-time password reset link for a member, shown here for the admin to
    // pass on. Without a mail server, "Forgot password" sends nothing.
    const [resetLink, setResetLink] = useState<{ email: string; url: string; hours: number } | null>(null);
    const [issuingResetFor, setIssuingResetFor] = useState<number | null>(null);
    const [membersError, setMembersError] = useState<string | null>(null);
    // What has happened to this team, as opposed to what it looks like now.
    // Removals used to leave no trace anywhere, so somebody missing from the
    // list above had no explanation on any screen or in the database.
    const [teamEvents, setTeamEvents] = useState<any[]>([]);
    const [showTeamHistory, setShowTeamHistory] = useState(false);
    const [inviteEmail, setInviteEmail] = useState('');
    // What the invited person will be when they arrive. Decided here rather
    // than corrected in the list afterwards, which let somebody in with more
    // access than was meant and then asked the owner to go and fix it.
    const [inviteRole, setInviteRole] = useState<'staff' | 'admin'>('staff');
    const [inviteScope, setInviteScope] = useState<'organization' | 'workspace'>('organization');
    const [inviteWorkspaceIds, setInviteWorkspaceIds] = useState<number[]>([]);
    const [isSendingInvite, setIsSendingInvite] = useState(false);
    // The link for an invite whose email could not be sent. A self-hosted
    // install often has no mail server, and invites are the only way in, so the
    // admin has to be able to see and copy the link to send it themselves.
    const [unsentInvite, setUnsentInvite] = useState<{ email: string; url: string } | null>(null);

    // The workspace list, for the per-person access checkboxes. Fetched here
    // rather than passed in: this panel is reached from Settings now, and
    // Settings has no workspace list of its own to hand over.
    const loadWorkspaces = useCallback(async () => {
        const orgId = activeOrganizationId ?? orgContext?.organization_id ?? null;
        if (!user || !orgId) return;
        try {
            const res = await apiFetch(`/api/v1/workspaces?organization_id=${orgId}`, {
                
            });
            if (!res.ok) return;
            const payload = await res.json();
            // `items`, not `workspaces`: the route is typed for the shape and
            // not the key. Reading the wrong one shows an owner no workspaces.
            setWorkspaces(payload.items || []);
        } catch (err) {
            console.error('Error fetching workspaces for the team panel:', err);
        }
    }, [user, activeOrganizationId, orgContext]);

    useEffect(() => {
        loadWorkspaces();
        fetchOrgMembers();
        fetchTeamEvents();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [user, activeOrganizationId, orgContext?.organization_id]);

    const removeFromOrganization = async (memberUserId: number, email: string) => {
        const orgId = activeOrganizationId ?? orgContext?.organization_id ?? null;
        if (!user || !orgId) return;
        try {
            const res = await apiFetch(
                `/api/v1/organizations/${orgId}/members/${memberUserId}`,
                { method: 'DELETE',  },
            );
            if (res.ok) {
                // Names the outcome, not the click. "Removed" alone leaves the
                // owner wondering whether it took effect now or at renewal,
                // which is the question they had when they opened the dialog.
                addToast(t('{email} removed. They no longer have access.', { email }), 'success');
                await fetchOrgMembers();
                await fetchTeamEvents();
            } else {
                const data = await res.json().catch(() => ({}));
                addToast(data.detail || t('Could not remove member'), 'error');
            }
        } catch {
            addToast('Could not remove member', 'error');
        }
        setMemberToRemove(null);
    };

    const issueResetLink = async (memberUserId: number, email: string) => {
        const orgId = activeOrganizationId ?? orgContext?.organization_id ?? null;
        if (!user || !orgId) return;
        setIssuingResetFor(memberUserId);
        try {
            const res = await apiFetch(
                `/api/v1/organizations/${orgId}/members/${memberUserId}/reset-link`,
                { method: 'POST' },
            );
            const data = await res.json().catch(() => ({}));
            if (res.ok && data.url) {
                setResetLink({ email, url: data.url, hours: data.expires_in_hours ?? 24 });
                await fetchTeamEvents();
            } else {
                addToast(data.detail || t('Could not create a reset link.'), 'error');
            }
        } catch {
            addToast(t('Could not create a reset link.'), 'error');
        } finally {
            setIssuingResetFor(null);
        }
    };

    const cancelInvite = async (inviteId: number, email: string) => {
        const orgId = activeOrganizationId ?? orgContext?.organization_id ?? null;
        if (!user || !orgId) return;
        setCancellingInviteId(inviteId);
        try {
            const res = await apiFetch(
                `/api/v1/organizations/${orgId}/invites/${inviteId}`,
                { method: 'DELETE',  },
            );
            if (res.ok) {
                // Says what happened to the link, because that is the thing the
                // owner is actually worried about still being out there.
                addToast(t('Invite to {email} cancelled. Their link no longer works.', { email }), 'success');
                await fetchOrgMembers();
                await fetchTeamEvents();
            } else {
                const data = await res.json().catch(() => ({}));
                addToast(data.detail || t('Could not cancel the invite'), 'error');
            }
        } catch {
            addToast('Could not cancel the invite', 'error');
        }
        setCancellingInviteId(null);
    };

    const fetchTeamEvents = async () => {
        const orgId = localStorage.getItem('active_organization_id');
        if (!orgId || !user) return;
        // Not fatal to the panel, same as the pending-invite list. Failing to
        // show the history must not stop an owner managing the people here.
        try {
            const res = await apiFetch(`/api/v1/organizations/${orgId}/events`, {
                
            });
            if (res.ok) setTeamEvents((await res.json()).items || []);
        } catch (err) {
            console.error('Error fetching team history:', err);
        }
    };

    const fetchOrgMembers = async () => {
        // activeOrganizationId is set when a tenant is chosen at sign-in, but a
        // reload can reach this before that resolves. orgContext carries the
        // same id and is fetched on its own schedule, so either will do rather
        // than silently returning and leaving the panel blank.
        const orgId = activeOrganizationId ?? orgContext?.organization_id ?? null;
        if (!user || !orgId) {
            setMembersError(t('Could not work out which organization you are in. Reload and try again.'));
            return;
        }
        setMembersError(null);
        try {
            const res = await apiFetch(`/api/v1/organizations/${orgId}/members`, {
                
            });
            if (res.ok) {
                const data = await res.json();
                setOrgMembers(data.items || []);
            } else {
                const data = await res.json().catch(() => ({}));
                setMembersError(data.detail || t('Could not load the team.'));
            }
        } catch (err) {
            console.error('Error fetching organization members:', err);
            setMembersError(t('Could not load the team.'));
        }

        // Who has been invited and not yet arrived. Read from the organization
        // rather than from a workspace: an invite to the company names no
        // workspace, so the workspace listing returned none of them and an
        // invited person appeared on no screen at all until they signed in.
        //
        // Not fatal to the panel. Failing to list who is coming should not stop
        // an owner managing the people already here.
        try {
            const res = await apiFetch(`/api/v1/organizations/${orgId}/invites`, {
                
            });
            if (res.ok) {
                const data = await res.json();
                setPendingInvites(data.items || []);
            }
        } catch (err) {
            console.error('Error fetching pending invites:', err);
        }
    };


    /** Move somebody between "every workspace" and a chosen set. */
    const updateMemberAccess = async (
        memberUserId: number,
        scope: 'organization' | 'workspace' | null,
        workspaceIds: number[],
        role?: 'member' | 'admin',
    ) => {
        const orgId = activeOrganizationId ?? orgContext?.organization_id ?? null;
        if (!user || !orgId) return;
        setSavingAccessFor(memberUserId);
        try {
            const res = await apiFetch(
                `/api/v1/organizations/${orgId}/members/${memberUserId}/access`,
                {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    // Role and access travel together: they are one decision to
                    // the person making it, and sending them separately leaves a
                    // moment where the two disagree.
                    body: JSON.stringify({
                        scope,
                        workspace_ids: workspaceIds,
                        ...(role ? { role } : {}),
                    }),
                },
            );
            if (res.ok) {
                addToast(t('Access updated'), 'success');
                await fetchOrgMembers();
                await fetchTeamEvents();
            } else {
                const data = await res.json().catch(() => ({}));
                addToast(data.detail || t('Could not change access'), 'error');
            }
        } catch {
            addToast('Could not change access', 'error');
        } finally {
            setSavingAccessFor(null);
        }
    };

    const handleSendInvite = async () => {
        if (!inviteEmail.trim() || !user || !activeOrganizationId) return;
        setIsSendingInvite(true);
        try {
            // The invitation carries the decision: what they may do, and how
            // far they can see. Both remain changeable in the list below, but
            // they no longer start as a guess the owner has to correct.
            const orgId = activeOrganizationId ?? orgContext?.organization_id ?? null;
            const url = `/api/v1/organizations/${orgId}/invites`;
            const res = await apiFetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    email: inviteEmail.trim(),
                    role: inviteRole,
                    scope: inviteScope,
                    workspace_ids: inviteScope === 'workspace' ? inviteWorkspaceIds : [],
                }),
            });
            if (res.ok) {
                const data = await res.json().catch(() => ({}));
                // The backend reports whether the mail actually went out. It
                // used to always claim success, so a refused send still read as
                // 'Invite sent' and the invite sat there unmentioned.
                if (data.email_sent === false && data.invite_url) {
                    setUnsentInvite({ email: inviteEmail.trim(), url: data.invite_url });
                    addToast(t('Invite created. Email is not set up, so send the link yourself.'), 'warning');
                } else {
                    setUnsentInvite(null);
                    addToast(t('Invite sent to {email}', { email: inviteEmail }), 'success');
                }
                setInviteEmail('');
                setInviteRole('staff');
                setInviteScope('organization');
                setInviteWorkspaceIds([]);
                await fetchOrgMembers();
                await fetchTeamEvents();
            } else {
                const data = await res.json().catch(() => ({}));
                addToast(data.detail || t('Failed to send invite'), 'error');
            }
        } catch {
            addToast('Failed to send invite', 'error');
        } finally {
            setIsSendingInvite(false);
        }
    };

    return (
        <div className="team-panel">
            {/* Removing somebody ends their access straight away, so it asks
                first and says what it actually does. */}
            <AlertDialog open={!!memberToRemove} onOpenChange={(open) => { if (!open) setMemberToRemove(null); }}>
                <AlertDialogContent>
                    <AlertDialogHeader>
                        <AlertDialogTitle>{t('Remove {email}?', { email: memberToRemove?.email ?? '' })}</AlertDialogTitle>
                    </AlertDialogHeader>
                    <div className="warning-message">
                        <p>{t('They lose access to every workspace in this organization straight away.')}</p>
                        <p>{t('Nothing they uploaded is deleted.')}</p>
                    </div>
                    <AlertDialogFooter>
                        <AlertDialogCancel>{t('Cancel')}</AlertDialogCancel>
                        <Button
                            variant="destructive"
                            onClick={() => memberToRemove && removeFromOrganization(memberToRemove.user_id, memberToRemove.email)}
                        >
                            {t('Remove')}
                        </Button>
                    </AlertDialogFooter>
                </AlertDialogContent>
            </AlertDialog>


                    <div className="form-group" style={{ display: 'flex', gap: 8 }}>
                        <Input
                            type="email"
                            placeholder={t('colleague@company.com')}
                            value={inviteEmail}
                            onChange={e => setInviteEmail(e.target.value)}
                            onKeyDown={e => e.key === 'Enter' && handleSendInvite()}
                            disabled={isSendingInvite}
                            style={{ flex: 1 }}
                        />
                        <Button onClick={handleSendInvite} disabled={isSendingInvite || !inviteEmail.trim()}>
                            {isSendingInvite ? t('Sending...') : t('Invite')}
                        </Button>
                    </div>

                    {/* What they will be, chosen before they are let in. */}
                    <div style={{ marginTop: 12, display: 'flex', alignItems: 'center', gap: 8 }}>
                        <span style={{ fontSize: 13, minWidth: 44 }}>{t('Role')}</span>
                        <Select
                            value={inviteRole}
                            disabled={isSendingInvite}
                            onValueChange={(v) => setInviteRole(v as 'staff' | 'admin')}
                        >
                            <SelectTrigger className="h-8 w-[9rem] text-xs">
                                <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                                <SelectItem value="staff">{t('Staff')}</SelectItem>
                                <SelectItem value="admin">{t('Admin')}</SelectItem>
                            </SelectContent>
                        </Select>
                        <span style={{ fontSize: 12, color: '#888' }}>
                            {inviteRole === 'admin'
                                ? t('Uploads, deletes, manages people.')
                                : t('Reads and asks questions.')}
                        </span>
                    </div>

                    {/* How far it reaches. Applies to admins too: admin says
                        what they may do, not how much they can see. */}
                    <div style={{ marginTop: 10 }}>
                        <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer' }}>
                            <input
                                type="checkbox"
                                checked={inviteScope === 'organization'}
                                disabled={isSendingInvite}
                                onChange={(e) => {
                                    setInviteScope(e.target.checked ? 'organization' : 'workspace');
                                    setInviteWorkspaceIds(e.target.checked ? [] : workspaces.map(w => w.id));
                                }}
                            />
                            <span>{t('Every workspace, including new ones')}</span>
                        </label>

                        {inviteScope === 'workspace' && (
                            <div style={{ paddingLeft: 22, marginTop: 4 }}>
                                {workspaces.map(ws => {
                                    const checked = inviteWorkspaceIds.includes(ws.id);
                                    return (
                                        <label
                                            key={ws.id}
                                            style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer', padding: '2px 0' }}
                                        >
                                            <input
                                                type="checkbox"
                                                checked={checked}
                                                disabled={isSendingInvite}
                                                onChange={() => setInviteWorkspaceIds(
                                                    checked
                                                        ? inviteWorkspaceIds.filter(id => id !== ws.id)
                                                        : [...inviteWorkspaceIds, ws.id],
                                                )}
                                            />
                                            <span>{ws.name}</span>
                                        </label>
                                    );
                                })}
                            </div>
                        )}
                    </div>

                    <p className="text-xs text-muted-foreground mt-2">
                        {t('You can change both from the list below at any time.')}
                    </p>

                    {unsentInvite && (
                        <div className="mt-3 rounded-md border p-3 text-sm">
                            <p className="mb-2">
                                {t('Send this link to {email}. It lets them create their account.', { email: unsentInvite.email })}
                            </p>
                            <div className="flex items-center gap-2">
                                <input
                                    readOnly
                                    value={unsentInvite.url}
                                    onFocus={(e) => e.currentTarget.select()}
                                    className="flex-1 rounded border px-2 py-1 text-xs font-mono"
                                    aria-label={t('Invite link')}
                                />
                                <Button
                                    size="sm"
                                    variant="outline"
                                    onClick={async () => {
                                        try {
                                            await navigator.clipboard.writeText(unsentInvite.url);
                                            addToast(t('Link copied'), 'success');
                                        } catch {
                                            addToast(t('Could not copy. Select the link and copy it.'), 'error');
                                        }
                                    }}
                                >
                                    {t('Copy')}
                                </Button>
                            </div>
                        </div>
                    )}

                    {resetLink && (
                        <div className="mt-3 rounded-md border p-3 text-sm">
                            <p className="mb-2">
                                {t('Send this link to {email}. It lets them choose a new password, once, within {hours} hours.', { email: resetLink.email, hours: resetLink.hours })}
                            </p>
                            <div className="flex items-center gap-2">
                                <input
                                    readOnly
                                    value={resetLink.url}
                                    onFocus={(e) => e.currentTarget.select()}
                                    className="flex-1 rounded border px-2 py-1 text-xs font-mono"
                                    aria-label={t('Password reset link')}
                                />
                                <Button
                                    size="sm"
                                    variant="outline"
                                    onClick={async () => {
                                        try {
                                            await navigator.clipboard.writeText(resetLink.url);
                                            addToast(t('Link copied'), 'success');
                                        } catch {
                                            addToast(t('Could not copy. Select the link and copy it.'), 'error');
                                        }
                                    }}
                                >
                                    {t('Copy')}
                                </Button>
                                <Button size="icon-sm" variant="ghost" onClick={() => setResetLink(null)} aria-label={t('Close')}>
                                    <X className="size-3.5" />
                                </Button>
                            </div>
                        </div>
                    )}

                    {/* Current members, with what each of them can see.
                        Reach used to be fixed at invite time, so moving
                        somebody between workspaces meant removing and
                        re-inviting them, which churned the seat count for a
                        change that costs nothing. */}
                    {(
                        <div style={{ marginTop: 20 }}>
                            <div style={{ fontSize: 12, fontWeight: 600, textTransform: 'uppercase', color: '#888', marginBottom: 8 }}>{t('Members')}</div>
                            {membersError && (
                                <div className="error-message" style={{ fontSize: 13, marginBottom: 8 }}>{membersError}</div>
                            )}
                            {!membersError && orgMembers.length === 0 && (
                                <div style={{ fontSize: 13, color: '#888' }}>
                                    {t('Nobody else yet. Invite someone above.')}
                                </div>
                            )}
                            {orgMembers.map(m => {
                                const isSaving = savingAccessFor === m.user_id;
                                // One workspace selected, or every workspace.
                                // A multi-select belongs here eventually; until
                                // then this covers the two reaches the backend
                                // actually distinguishes.
                                const value = m.scope === 'organization'
                                    ? 'organization'
                                    : (m.workspace_ids[0] != null ? String(m.workspace_ids[0]) : 'none');
                                return (
                                    <div key={m.user_id} style={{ padding: '10px 0', borderBottom: '1px solid rgba(128,128,128,0.15)' }}>
                                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                                            <span style={{ fontSize: 14 }}>{m.email}</span>
                                            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                                                {m.role === 'owner' ? (
                                                    <span style={{ fontSize: 12, color: '#888' }}>{t('Owner')}</span>
                                                ) : (
                                                    /* What they may do, next to what they may
                                                       see, because an owner deciding one is
                                                       usually deciding both. */
                                                    <Select
                                                        // Anything that is not admin reads as staff,
                                                        // so a row still carrying the old word does
                                                        // not render an empty control.
                                                        value={m.role === 'admin' ? 'admin' : 'staff'}
                                                        disabled={isSaving}
                                                        onValueChange={(v) =>
                                                            updateMemberAccess(
                                                                m.user_id,
                                                                null,
                                                                [],
                                                                v as 'member' | 'admin',
                                                            )
                                                        }
                                                    >
                                                        <SelectTrigger className="h-7 w-[8.5rem] text-xs">
                                                            <SelectValue />
                                                        </SelectTrigger>
                                                        <SelectContent>
                                                            {/* The role by name, with what it
                                                                means underneath. Naming the
                                                                effect instead ("Can read only")
                                                                gave one role a different name on
                                                                every screen, and none of them
                                                                matched the word support, the
                                                                database and the docs use. */}
                                                            <SelectItem value="staff">{t('Staff')}</SelectItem>
                                                            <SelectItem value="admin">{t('Admin')}</SelectItem>
                                                        </SelectContent>
                                                    </Select>
                                                )}
                                                {m.role !== 'owner' && (
                                                    <Button
                                                        variant="ghost"
                                                        size="icon-sm"
                                                        disabled={issuingResetFor === m.user_id}
                                                        onClick={() => issueResetLink(m.user_id, m.email)}
                                                        title={t('Create a password reset link')}
                                                        aria-label={t('Create a password reset link')}
                                                    >
                                                        <KeyRound className="size-3.5" />
                                                    </Button>
                                                )}
                                                {m.role !== 'owner' && (
                                                    <Button
                                                        variant="ghost"
                                                        size="icon-sm"
                                                        onClick={() => setMemberToRemove(m)}
                                                        title={t('Remove from the organization')}
                                                    >
                                                        <X className="size-3.5" />
                                                    </Button>
                                                )}
                                            </div>
                                        </div>

                                        {m.can_edit_access ? (
                                            <div style={{ marginTop: 8 }}>
                                                {/* Access is a staff question and only a staff
                                                    question. An admin runs the company, so they
                                                    see all of it whatever this said, which is
                                                    why the backend reports can_edit_access false
                                                    for them and this whole block is absent.
                                                    Somebody who should be held to two
                                                    workspaces is staff. */}
                                                {/* Describes this row, not the branch it sits in.
                                                    This said "Reads and asks questions" for
                                                    everybody, because only staff could reach here
                                                    when it was written. Admins can be scoped now,
                                                    so an admin was told they change nothing while
                                                    holding the controls that prove otherwise. */}
                                                <div style={{ fontSize: 12, color: '#888', marginBottom: 6 }}>
                                                    {m.role === 'admin'
                                                        ? t('Uploads, deletes, and manages people, in the workspaces below.')
                                                        : t('Reads and asks questions. Changes nothing.')}
                                                </div>
                                                {/* Said plainly rather than left
                                                    to be inferred from a column
                                                    of empty boxes. This is the
                                                    person the panel exists to
                                                    act on, and they used to be
                                                    the one it hid. */}
                                                {m.scope !== 'organization' && m.workspace_ids.length === 0 && (
                                                    <div style={{ fontSize: 12, color: '#b45309', marginBottom: 6 }}>
                                                        {t('No workspace yet, so they can see no documents. Tick one below.')}
                                                    </div>
                                                )}
                                                {/* Checkboxes, not one-of-many: access is a
                                                    set. Somebody can belong to three of five
                                                    workspaces, which a single select cannot
                                                    express. "Every workspace" is the state
                                                    where all are ticked, and it keeps
                                                    including workspaces created later. */}
                                                <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer', marginBottom: 4 }}>
                                                    <input
                                                        type="checkbox"
                                                        checked={m.scope === 'organization'}
                                                        disabled={isSaving}
                                                        onChange={(e) =>
                                                            e.target.checked
                                                                ? updateMemberAccess(m.user_id, 'organization', [])
                                                                : updateMemberAccess(m.user_id, 'workspace', workspaces.map(w => w.id))
                                                        }
                                                    />
                                                    <span style={{ fontWeight: 500 }}>
                                                        {t('Every workspace, including new ones')}
                                                    </span>
                                                </label>

                                                {m.scope !== 'organization' && (
                                                    <div style={{ paddingLeft: 22 }}>
                                                        {workspaces.map(ws => {
                                                            const checked = m.workspace_ids.includes(ws.id);
                                                            return (
                                                                <label
                                                                    key={ws.id}
                                                                    style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer', padding: '2px 0' }}
                                                                >
                                                                    <input
                                                                        type="checkbox"
                                                                        checked={checked}
                                                                        disabled={isSaving}
                                                                        onChange={() => {
                                                                            const next = checked
                                                                                ? m.workspace_ids.filter(id => id !== ws.id)
                                                                                : [...m.workspace_ids, ws.id];
                                                                            if (next.length === 0) {
                                                                                addToast(
                                                                                    t('Keep at least one workspace, or remove them from the organization.'),
                                                                                    'warning',
                                                                                );
                                                                                return;
                                                                            }
                                                                            updateMemberAccess(m.user_id, 'workspace', next);
                                                                        }}
                                                                    />
                                                                    <span>{ws.name}</span>
                                                                </label>
                                                            );
                                                        })}
                                                    </div>
                                                )}
                                            </div>
                                        ) : (
                                            <div style={{ marginTop: 4, fontSize: 12, color: '#888' }}>
                                                {/* Says why there is no workspace picker here,
                                                    rather than leaving a control that appears
                                                    for one person and not another with no
                                                    explanation. */}
                                                {m.role === 'owner'
                                                    ? t('Sees every workspace. Manages the company and its people.')
                                                    : t('Sees every workspace. Uploads, deletes, and manages people.')}
                                            </div>
                                        )}
                                    </div>
                                );
                            })}

                        </div>
                    )}

                    {/* Pending invites */}
                    {pendingInvites.length > 0 && (
                        <div style={{ marginTop: 20 }}>
                            <div style={{ fontSize: 12, fontWeight: 600, textTransform: 'uppercase', color: '#888', marginBottom: 8 }}>{t('Pending Invites')}</div>
                            {pendingInvites.map(inv => (
                                <div key={inv.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid rgba(128,128,128,0.15)' }}>
                                    <span style={{ fontSize: 14 }}>{inv.email}</span>
                                    <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                                        <span style={{ fontSize: 12, color: '#888' }}>
                                            {cancellingInviteId === inv.id ? t('Cancelling...') : t('Pending')}
                                        </span>
                                        <Button
                                            variant="ghost"
                                            size="icon-sm"
                                            disabled={cancellingInviteId === inv.id}
                                            onClick={() => cancelInvite(inv.id, inv.email)}
                                            title={t('Cancel this invite')}
                                        >
                                            <X className="size-3.5" />
                                        </Button>
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}

                    {/* History.
                        Collapsed, because the common visit to this panel is to
                        invite somebody and the list above is the answer to that.
                        It is here rather than in Settings because the question
                        it answers, "why is this person not in the list", is
                        asked while looking at the list. */}
                    {teamEvents.length > 0 && (
                        <div style={{ marginTop: 20 }}>
                            <button
                                type="button"
                                onClick={() => setShowTeamHistory(v => !v)}
                                style={{ fontSize: 12, fontWeight: 600, textTransform: 'uppercase', color: '#888', background: 'none', border: 0, padding: 0, cursor: 'pointer' }}
                            >
                                {t('History')} {showTeamHistory ? '▾' : '▸'}
                            </button>
                            {showTeamHistory && (
                                <div style={{ marginTop: 8, maxHeight: 220, overflowY: 'auto' }}>
                                    {teamEvents.map(ev => (
                                        <div key={ev.id} style={{ display: 'flex', justifyContent: 'space-between', gap: 12, padding: '6px 0', borderBottom: '1px solid rgba(128,128,128,0.12)' }}>
                                            <span style={{ fontSize: 13 }}>{describeTeamEvent(ev)}</span>
                                            <span style={{ fontSize: 12, color: '#888', whiteSpace: 'nowrap' }}>
                                                {formatEventTime(ev.created_at)}
                                            </span>
                                        </div>
                                    ))}
                                </div>
                            )}
                        </div>
                    )}

        </div>
    );
};

export default TeamPanel;
