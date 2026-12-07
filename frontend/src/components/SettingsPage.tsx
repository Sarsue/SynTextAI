import React from 'react';
import { apiFetch, AuthUser } from '../api';
import { useNavigate, useParams } from 'react-router-dom';
import { X } from 'lucide-react';
import DarkModeToggle from './DarkModeToggle';
import './SettingsPage.css'; // Import the CSS file

import { useUserContext } from '../UserContext';
import UsagePanel from './UsagePanel';
import ConnectionsPanel from './ConnectionsPanel';
import ChangePasswordForm from './ChangePasswordForm';
import LanguageSetting, { InterfaceLanguageSetting } from './LanguageSetting';
import { useT } from '../i18n';
import TeamPanel from './TeamPanel';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import ConfirmDialog from './ConfirmDialog';
import { useToast } from '../contexts/ToastContext';

interface SettingsPageProps {
    user: AuthUser | null;
}

const SettingsPage: React.FC<SettingsPageProps> = ({ user }) => {
    const navigate = useNavigate();
    const { darkMode, setDarkMode, setUser, orgContext, activeOrganizationId, setActiveOrganization, clearActiveOrganization, logout } = useUserContext();

    const { section } = useParams<{ section?: string }>();
    const { t, tp } = useT();

    /* Every section, in the order they are worth reading: what you are paying
       for, who you are, who else is here, what they have been doing, what is
       connected, then the two that are settings in the ordinary sense.

       `when` decides whether the row appears. It mirrors what the API already
       enforces, so a hidden row is never the only thing standing between
       somebody and a panel they may not open. */
    const SECTIONS = [
        { id: 'organization', label: t('Organization'), when: !!orgContext?.can_rename_organization },
        { id: 'team', label: t('Team'), when: !!orgContext?.can_manage_members },
        { id: 'usage', label: t('Usage'), when: !!orgContext?.can_manage_members },
        { id: 'connections', label: t('Connections'), when: !!orgContext?.can_manage_members },
        { id: 'language', label: t('Language'), when: true },
        { id: 'password', label: t('Password'), when: true },
        { id: 'theme', label: t('Theme'), when: true },
        { id: 'account', label: t('Delete Account'), when: true },
    ];
    const visibleSections = SECTIONS.filter((s) => s.when);

    /* An unknown or hidden section falls back to the first visible one rather
       than rendering an empty panel. That covers a stale bookmark, a link to a
       section this person cannot see, and /settings with nothing after it. */
    const active = visibleSections.some((s) => s.id === section)
        ? (section as string)
        : (visibleSections[0]?.id ?? 'theme');
    const { addToast } = useToast();
    const [orgName, setOrgName] = React.useState('');
    const [isRenaming, setIsRenaming] = React.useState(false);
    const [confirmingDelete, setConfirmingDelete] = React.useState(false);

    // Self-hosted: nothing gates /chat, so settings can always be closed.
    const canLeaveSettings = true;

    // How many other organizations this person could switch to. Fetched only
    // when they are stuck, so the way out is offered only when there is one.
    // What deleting this account would actually destroy.
    //
    // The copy below used to promise that documents in a shared company stay
    // with the company. That stopped being true: every company you own goes,
    // other members included, because you hold the card and your leaving ends
    // the subscription. Saying so in general terms would be alarming for
    // somebody who owns nothing and vague for somebody who owns a team, so the
    // real numbers are fetched and named.
    const [impact, setImpact] = React.useState<any>(null);
    React.useEffect(() => {
        if (!user) return;
        let cancelled = false;
        (async () => {
            try {
                const res = await apiFetch('/api/v1/users/deletion-impact', {
                    
                });
                if (!res.ok) return;
                const data = await res.json();
                if (!cancelled) setImpact(data);
            } catch {
                // The generic warning below still stands. Better a vaguer
                // caution than a confident number we could not fetch.
            }
        })();
        return () => { cancelled = true; };
    }, [user]);

    const [otherOrganizations, setOtherOrganizations] = React.useState(0);
    React.useEffect(() => {
        if (canLeaveSettings || !user) return;
        let cancelled = false;
        (async () => {
            try {
                const res = await apiFetch('/api/v1/organizations', {
                    
                });
                if (!res.ok) return;
                const data = await res.json();
                const others = (data.items || []).filter(
                    (o: any) => o.organization_id !== orgContext?.organization_id
                );
                if (!cancelled) setOtherOrganizations(others.length);
            } catch {
                // Leaves the link off. Better than offering a way out that
                // might loop straight back here.
            }
        })();
        return () => { cancelled = true; };
    }, [canLeaveSettings, user, orgContext?.organization_id]);

    // Seed the field once the organization context arrives.
    React.useEffect(() => {
        if (orgContext?.name) setOrgName(orgContext.name);
    }, [orgContext?.name]);

    const handleRenameOrganization = async () => {
        const name = orgName.trim();
        if (!name || !user || !activeOrganizationId) return;
        setIsRenaming(true);
        try {
            const res = await apiFetch(`/api/v1/organizations/${activeOrganizationId}`, {
                method: 'PATCH',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({ name }),
            });
            if (res.ok) {
                // Re-read the context so the new name is reflected everywhere.
                await setActiveOrganization(activeOrganizationId);
            } else {
                addToast(t('Could not rename the organization. Please try again.'), 'error');
            }
        } catch (e) {
            console.error('Error renaming organization', e);
            addToast(t('Could not rename the organization. Please try again.'), 'error');
        } finally {
            setIsRenaming(false);
        }
    };

    const handleDeleteAccount = async () => {
        setConfirmingDelete(false);

        if (!user) {
            addToast(t('No user found.'), 'error');
            return;
        }

        try {
            const response = await apiFetch('/api/v1/users', {
                method: 'DELETE',
                headers: {
                    'Content-Type': 'application/json',
                },
                mode: 'cors',
                credentials: 'include',
            });

            if (response.ok) {
                addToast(t('Your account has been deleted.'), 'success');
                // The active organization is persisted, so without clearing it
                // a fresh signup would resolve back to the deleted account's
                // organization.
                clearActiveOrganization();
                // Same clean slate the normal sign-out gives, so nothing
                // outlives the account: the parked auth intent, cached ids,
                // anything else stashed for the session.
                sessionStorage.clear();

                // End the Firebase session, not just the React state.
                //
                // setUser(null) alone left the session live, so
                // onAuthStateChanged fired again and signed the deleted account
                // straight back in — against a user row that no longer exists.
                // Every subsequent request then failed, and the organization
                // chooser had nothing to show.
                try {
                    await logout();
                } catch (signOutError) {
                    // Already gone, or offline. The account is deleted either
                    // way, so leaving is still the right outcome.
                    console.error('Sign out after deletion failed:', signOutError);
                }
                // replace, so Back cannot return to a settings page belonging
                // to an account that no longer exists.
                navigate('/', { replace: true });
            } else {
                const errorData = await response.json().catch(() => ({}));
                console.error("Delete error:", errorData);
                // FastAPI returns {"detail": ...}, never {"error": ...}, so
                // reading .error showed 'Unknown error' for every real message.
                const detail = errorData?.detail ?? errorData?.error;
                addToast(
                    t('Failed to delete account: {reason}', { reason: typeof detail === 'string' ? detail : t('Unknown error') }),
                    'error',
                );
            }
        } catch (error) {
            console.error("Error deleting account:", error);
            addToast(t('A network error occurred. Please try again later.'), 'error');
        }
    };


    return (
        <div className={`settings-container ${darkMode ? 'dark-mode' : ''}`}>
            {/* Close, only when there is somewhere to go.

                /chat requires the organization to be entitled, so before a trial
                exists this button navigated to /chat and was bounced straight
                back here. It read as an unresponsive button when it was really a
                redirect loop. Hide it until closing actually leads somewhere, and
                say why below. */}
            {canLeaveSettings && (
                <Button
                    variant="ghost"
                    size="icon-sm"
                    className="close-button"
                    onClick={() => navigate('/chat')}
                    aria-label={t('Close settings')}
                >
                    <X className="size-4" />
                </Button>
            )}

            {/* A rail of sections, one panel at a time.

                This was one page with seven headings stacked down it, so Team
                did not fit and lived in a dialog beside the workspace list
                instead. A section per panel gives every one of them a name, a
                URL, and room to grow.

                The rail lists only what this person may actually open. Hiding a
                row is a courtesy, not the control: every panel behind it asks
                the API, which refuses on its own. */}
            <div className="settings-shell">
                <nav className="settings-rail" aria-label={t('Settings sections')}>
                    {visibleSections.map((s) => (
                        <button
                            key={s.id}
                            type="button"
                            className={`settings-rail-item${s.id === active ? ' is-active' : ''}`}
                            aria-current={s.id === active ? 'page' : undefined}
                            onClick={() => navigate(`/settings/${s.id}`)}
                        >
                            {s.label}
                        </button>
                    ))}
                </nav>

                <div className="settings-panel">
                    {!canLeaveSettings && (
                        <div className="settings-section">
                            <p className="text-sm">
                                {t('{organization} has no plan yet. Choose one below to start using it.', { organization: orgContext?.name || t('This organization') })}
                            </p>
                            {/* An exit. Somebody who signed up for their own company
                                while already belonging to another was trapped here:
                                closing goes to /chat, /chat requires a plan, and it
                                bounced straight back with nothing to click. Only
                                offered when there is somewhere else to go, or the
                                chooser would auto-resolve and return them here. */}
                            {otherOrganizations > 0 && (
                                <p className="text-sm text-muted-foreground" style={{ marginTop: 8 }}>
                                    <button
                                        type="button"
                                        className="auth-link"
                                        onClick={() => navigate('/select-organization')}
                                    >
                                        {t('Or switch to another organization you belong to.')}
                                    </button>
                                </p>
                            )}
                        </div>
                    )}

                    {active === 'organization' && (
                        <>
                            {/* Organization, for owners and admins.

                                Organizations are created with a name derived from the signup
                                email, so they start out reading as "drsmith's Organization".
                                That is what teammates see in the chooser and what invite
                                emails announce, so it needs to be editable here and not only
                                during onboarding, which is easy to skip. */}
                            {orgContext?.can_rename_organization && (
                                <div className="settings-section">
                                    <h2 className="section-title">{t('Organization')}</h2>
                                    <div className="section-content">
                                        <label className="settings-label" htmlFor="org-name-input">
                                            {t('Company name')}
                                        </label>
                                        <div className="settings-inline-form">
                                            <Input
                                                id="org-name-input"
                                                value={orgName}
                                                onChange={(e) => setOrgName(e.target.value)}
                                                placeholder="Bayview Dental"
                                            />
                                            <Button
                                                onClick={handleRenameOrganization}
                                                disabled={
                                                    isRenaming ||
                                                    !orgName.trim() ||
                                                    orgName.trim() === (orgContext.name || '')
                                                }
                                            >
                                                {isRenaming ? t('Saving...') : t('Save')}
                                            </Button>
                                        </div>
                                        <p className="text-sm text-muted-foreground">
                                            {t('Your team sees this name when you invite them.')}
                                        </p>
                                        <p className="text-sm text-muted-foreground">
                                            {orgContext.seat_limit
                                                ? tp(orgContext.seats_used, '{count} member of {limit} seats', '{count} members of {limit} seats', { limit: orgContext.seat_limit })
                                                : tp(orgContext.seats_used, '{count} member', '{count} members')}
                                        </p>
                                    </div>
                                </div>
                            )}
                        </>
                    )}

                    {active === 'team' && (
                        <div className="settings-section">
                            <h2 className="section-title">{t('Team')}</h2>
                            <TeamPanel />
                        </div>
                    )}

                    {active === 'usage' && (
                            <div className="settings-section">
                                <h2 className="section-title">{t('Usage')}</h2>
                                <UsagePanel />
                            </div>
                    )}

                    {active === 'connections' && (
                        <>
                                {/* Under Usage rather than beside Organization: what has access
                                    and what it has been doing are the same question, and this
                                    is the screen somebody is already on when they ask it. */}
                                <div className="settings-section">
                                    <h2 className="section-title">{t('Connections')}</h2>
                                    <ConnectionsPanel />
                                </div>
                        </>
                    )}

                    {active === 'language' && (
                            <div className="settings-section">
                                <h2 className="section-title">{t('Language')}</h2>
                                <div className="section-content" style={{ maxWidth: 360 }}>
                                    <h3 className="settings-label">{t('Interface language')}</h3>
                                    <InterfaceLanguageSetting />
                                    <h3 className="settings-label" style={{ marginTop: 20 }}>{t('Answer language')}</h3>
                                    <LanguageSetting />
                                </div>
                            </div>
                    )}

                    {active === 'password' && (
                            <div className="settings-section">
                                <h2 className="section-title">{t('Password')}</h2>
                                <div className="section-content" style={{ maxWidth: 360 }}>
                                    <ChangePasswordForm />
                                </div>
                            </div>
                    )}

                    {active === 'theme' && (
                            <div className="settings-section">
                                <h2 className="section-title">{t('Theme')}</h2>
                                <div className="section-content">
                                    <DarkModeToggle darkMode={darkMode} setDarkMode={setDarkMode} />
                                </div>
                            </div>
                    )}

                    {active === 'account' && (
                        <>
                                {/* Account Management Section */}
                                <div className="settings-section">
                                    <h2 className="section-title text-destructive">{t('Delete Account')}</h2>
                                    <div className="section-content">
                                        {/* Says what actually happens. It promised to erase
                                            "uploaded files" full stop, which is wrong for a
                                            document sitting in a company workspace: that
                                            document belongs to the company, and erasing it
                                            would mean one person leaving takes their
                                            colleagues' knowledge base with them. */}
                                        <p className="text-sm text-muted-foreground">
                                            {t('This permanently erases:')}
                                        </p>
                                        <ul className="list-disc ml-5 text-sm text-muted-foreground">
                                            <li>{t('Your account, sign-in and payment details')}</li>
                                            <li>{t('Your chat history')}</li>
                                            {(impact?.organizations || []).map((o: any) => (
                                                <li key={o.organization_id}>
                                                    <strong>{o.name}</strong>
                                                    {o.documents > 0 && tp(o.documents, ', and its {count} document', ', and its {count} documents')}
                                                    {o.other_members > 0 && tp(o.other_members, '. {count} other person loses access', '. {count} other people lose access')}
                                                </li>
                                            ))}
                                            {!impact && <li>{t('Any company you own, and everything in it')}</li>}
                                        </ul>
                                        {impact?.loses_access > 0 && (
                                            <p className="text-sm text-destructive">
                                                {t('You own a company other people are using. Deleting your account ends it for them too: you hold the card, so the subscription goes with you and nobody can take it over.')}
                                            </p>
                                        )}
                                        <p className="text-sm text-muted-foreground">
                                            {t('Documents in a company you only belong to stay with that company. It cannot be undone.')}
                                        </p>
                                        <Button variant="destructive" onClick={() => setConfirmingDelete(true)} className="w-fit">
                                            {t('Delete My Account')}
                                        </Button>
                                    </div>
                                </div>
                        </>
                    )}
                </div>
            </div>

            <ConfirmDialog
                open={confirmingDelete}
                title={t('Delete your account?')}
                // The last screen before it happens says the number, not a
                // category. "3 people lose access to 12 documents" is a
                // sentence somebody can weigh; "uploaded documents" is not.
                description={
                    impact?.loses_access > 0
                        ? [
                            t('This deletes {organizations}.', { organizations: impact.organizations.map((o: any) => o.name).join(', ') }),
                            tp(impact.loses_access, '{count} other person loses access.', '{count} other people lose access.'),
                            impact.documents_deleted > 0
                                ? tp(impact.documents_deleted, '{count} document is deleted.', '{count} documents are deleted.')
                                : '',
                            t('It cannot be undone.'),
                          ].filter(Boolean).join(' ')
                        : t('This permanently removes your payment details, chat history, uploaded documents and account credentials. It cannot be undone.')
                }
                confirmLabel={t('Delete my account')}

                destructive
                onConfirm={handleDeleteAccount}
                onCancel={() => setConfirmingDelete(false)}
            />
        </div>
    );
};

export default SettingsPage;
