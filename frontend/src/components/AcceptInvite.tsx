import React, { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import { useParams, useNavigate } from 'react-router-dom';
import { useUserContext } from '../UserContext';
import '../index.css';
import { Button } from '@/components/ui/button';
import { useT } from '../i18n';

type InviteStatus = 'loading' | 'ready' | 'invalid' | 'accepting' | 'done' | 'error';

interface InviteInfo {
    workspace_id: number;
    workspace_name: string;
    organization_name?: string | null;
    email: string;
    status: string;
}

const AcceptInvite: React.FC = () => {
    const { token } = useParams<{ token: string }>();
    const { user, darkMode, setActiveOrganization } = useUserContext();
    const navigate = useNavigate();
    const { t } = useT();

    const [pageStatus, setPageStatus] = useState<InviteStatus>('loading');
    const [inviteInfo, setInviteInfo] = useState<InviteInfo | null>(null);
    const [errorMsg, setErrorMsg] = useState('');

    // Validate the token on load
    useEffect(() => {
        if (!token) { setPageStatus('invalid'); return; }
        fetch(`/api/v1/workspaces/invites/${token}`)
            .then(async res => {
                if (res.status === 410 && user) {
                    // Already used, by this person, moments ago.
                    //
                    // Signing in accepts every invite waiting for the address,
                    // because the link is how somebody learns they were invited
                    // and not a step the join depends on. So the ordinary path
                    // through this page — click accept, get sent to sign in,
                    // come back — returns to a token that sign-in has already
                    // consumed. Reading that as a broken link told somebody who
                    // had just successfully joined that their invite was
                    // unavailable, and left them on a dead end.
                    setPageStatus('done');
                    navigate('/select-organization', { replace: true });
                    return;
                }
                if (!res.ok) {
                    const data = await res.json().catch(() => ({}));
                    setErrorMsg(data.detail || t('This invite link is invalid or has expired.'));
                    setPageStatus('invalid');
                } else {
                    setInviteInfo(await res.json());
                    setPageStatus('ready');
                }
            })
            .catch(() => { setErrorMsg(t('Could not reach the server.')); setPageStatus('invalid'); });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [token, user, navigate]);

    const handleAccept = async () => {
        if (!user) {
            // Store token and redirect to login; login will redirect back
            sessionStorage.setItem('pending_invite_token', token || '');
            navigate('/login');
            return;
        }

        setPageStatus('accepting');
        try {
            // The session cookie authenticates this. A signed-in browser always
            // has a real account now (a session cannot exist without one), so
            // the old "register then retry" recovery for a missing account is
            // gone with it.
            const res = await apiFetch(`/api/v1/workspaces/invites/${token}/accept`, {
                method: 'POST',
            });

            if (res.ok) {
                // Enter the organization we just joined, rather than bouncing
                // through the chooser to rediscover it.
                const data = await res.json().catch(() => ({}));
                if (data.organization_id) {
                    await setActiveOrganization(data.organization_id);
                }
                setPageStatus('done');
                setTimeout(() => navigate('/chat'), 1800);
            } else {
                const data = await res.json().catch(() => ({}));
                setErrorMsg(data.detail || t('Could not accept the invite.'));
                setPageStatus('error');
            }
        } catch {
            setErrorMsg(t('Something went wrong. Please try again.'));
            setPageStatus('error');
        }
    };

    if (pageStatus === 'loading') {
        return (
            <div className="auth-page">
                <div className="invite-card"><p className="auth-loading">{t('Checking invite...')}</p></div>
            </div>
        );
    }

    if (pageStatus === 'invalid' || pageStatus === 'error') {
        // An invite that reads "already accepted" to somebody not signed in
        // means they joined and are simply not signed in on this device. "Go
        // home" is the one thing that cannot help them, so offer the sign-in
        // that can. Anything genuinely dead still gets Go home.
        const alreadyAccepted = /accepted/i.test(errorMsg);
        return (
            <div className="auth-page">
                <div className="invite-card">
                    <h2 className="invite-title">
                        {alreadyAccepted ? t('You have already joined') : t('Invite unavailable')}
                    </h2>
                    <p className="invite-sub">
                        {alreadyAccepted
                            ? t('This invite has been used. Sign in to reach your team.')
                            : errorMsg}
                    </p>
                    {alreadyAccepted ? (
                        <Button variant="outline" className="w-full" onClick={() => navigate('/login')}>{t('Sign in')}</Button>
                    ) : (
                        <Button variant="outline" className="w-full" onClick={() => navigate('/')}>{t('Go home')}</Button>
                    )}
                </div>
            </div>
        );
    }

    if (pageStatus === 'done') {
        return (
            <div className="auth-page">
                <div className="invite-card">
                    <h2 className="invite-title">{t("You're in")}</h2>
                    <p className="invite-sub">{t("You've joined {name}. Redirecting...", { name: inviteInfo?.organization_name || inviteInfo?.workspace_name || '' })}</p>
                </div>
            </div>
        );
    }

    return (
        <div className="auth-page">
            <div className="invite-card">
                <h2 className="invite-title">{t("You've been invited")}</h2>
                <p className="invite-sub">
                    {t('Join {name} on Syntext', { name: inviteInfo?.organization_name || inviteInfo?.workspace_name || '' })}
                </p>
                {!user && (
                    <p className="invite-hint">{t('New here? You will create your account next, with the email this invite was sent to. Already have one? Just sign in.')}</p>
                )}
                <Button
                    variant="outline"
                    className="w-full mt-2"
                    onClick={handleAccept}
                    disabled={pageStatus === 'accepting'}
                >
                    {pageStatus === 'accepting' ? t('Joining...') : t('Accept invite')}

                </Button>
            </div>
        </div>
    );
};

export default AcceptInvite;
