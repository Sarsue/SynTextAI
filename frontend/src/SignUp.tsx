import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useUserContext } from './UserContext';
import { useToast } from './contexts/ToastContext';
import { Button } from '@/components/ui/button';
import { installState } from './api';
import { useT } from './i18n';

/**
 * Creating an account, for somebody who was invited.
 *
 * A self-hosted install is one company, and people join it only by invitation
 * from Team. So there is no company name here and no way to start a company:
 * the server joins the account to whoever invited that email, with the role and
 * access they chose, and refuses an address nobody invited. The company itself
 * is created once, from the owner details in .env on first start.
 */
const SignUp: React.FC = () => {
    const navigate = useNavigate();
    const { user, darkMode, register } = useUserContext();
    const { addToast } = useToast();
    const { t } = useT();
    const [isWorking, setIsWorking] = useState(false);
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');

    // A fresh install has nobody to be invited by yet; the sign-in page says
    // how to set it up.
    useEffect(() => {
        installState().then(({ needsSetup: needed }) => {
            if (needed) navigate('/login', { replace: true });
        });
    }, [navigate]);

    // Already signed in? Registration is for new accounts only, so send them in.
    useEffect(() => {
        if (user) navigate('/select-organization', { replace: true });
    }, [user, navigate]);

    const createAccount = useCallback(async (e: React.FormEvent) => {
        e.preventDefault();
        setIsWorking(true);
        try {
            await register(email.trim(), password);
            // Registering accepted every invite waiting for this email, so a
            // parked invite link has nothing left to do and would only report
            // "already accepted".
            sessionStorage.removeItem('pending_invite_token');
            navigate('/select-organization', { replace: true });
        } catch (err) {
            addToast(err instanceof Error ? err.message : t('Could not create your account.'), 'error');
        } finally {
            setIsWorking(false);
        }
    }, [email, password, register, navigate, addToast, t]);

    return (
        <div className={`auth-page ${darkMode ? 'dark-mode' : ''}`}>
            <div className="auth-card">
                <h1 className="auth-title">Syntext</h1>
                <p className="auth-sub">{t('Create your account.')}</p>

                <form onSubmit={createAccount}>
                    <input
                        type="email"
                        className="auth-input"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder={t('The email you were invited at')}
                        autoComplete="email"
                        required
                    />
                    <input
                        type="password"
                        className="auth-input"
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        placeholder={t('Password (at least 10 characters)')}
                        autoComplete="new-password"
                        minLength={10}
                        required
                    />
                    <p className="auth-hint auth-hint-quiet">
                        {t('Accounts are by invitation. Use the email address your invite was sent to.')}
                    </p>
                    <Button className="w-full" type="submit" disabled={isWorking}>
                        {isWorking ? t('Creating...') : t('Create account')}
                    </Button>
                </form>

                <p className="auth-hint">
                    {t('Already have an account?')}{' '}
                    <button type="button" className="auth-link" onClick={() => navigate('/login')}>
                        {t('Sign in')}

                    </button>
                </p>
            </div>
        </div>
    );
};

export default SignUp;
