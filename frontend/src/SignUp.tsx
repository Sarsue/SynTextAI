import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useUserContext } from './UserContext';
import { useToast } from './contexts/ToastContext';
import { Button } from '@/components/ui/button';
import { registrationOpen } from './api';

/**
 * Creating an account.
 *
 * Its own route, not a mode on the sign-in page: signing in enters a company
 * you belong to, signing up creates one you own. Local accounts do it in one
 * step: email, password, and the company name become an account that owns a
 * fresh organization, and the browser is signed in.
 *
 * Someone who already has an account does not register again; if they land here
 * signed in, they are sent on into the app. Being invited into another company
 * is an invitation, not a second sign-up.
 */
const SignUp: React.FC = () => {
    const navigate = useNavigate();
    const { user, darkMode, register } = useUserContext();
    const { addToast } = useToast();
    const [isWorking, setIsWorking] = useState(false);
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [companyName, setCompanyName] = useState('');
    // null while we are still asking the server; then true (open) or false
    // (invite-only). We do not show the form until we know, so a closed instance
    // never flashes a sign-up form that would be refused.
    const [open, setOpen] = useState<boolean | null>(null);

    useEffect(() => {
        registrationOpen().then(setOpen).catch(() => setOpen(true));
    }, []);

    // Already signed in? Registration is for new accounts only, so send them in.
    useEffect(() => {
        if (user) navigate('/select-organization', { replace: true });
    }, [user, navigate]);

    const createAccount = useCallback(async (e: React.FormEvent) => {
        e.preventDefault();
        const trimmedCompany = companyName.trim();
        if (!trimmedCompany) {
            addToast('What is your company called?', 'error');
            return;
        }
        setIsWorking(true);
        try {
            await register(email.trim(), password, trimmedCompany);
            // register signs the browser in; the effect above forwards once the
            // user is set, and /select-organization lands on the new company.
            navigate('/select-organization', { replace: true });
        } catch (err) {
            addToast(err instanceof Error ? err.message : 'Could not create your account.', 'error');
        } finally {
            setIsWorking(false);
        }
    }, [email, password, companyName, register, navigate, addToast]);

    if (open === null) {
        return (
            <div className={`auth-page ${darkMode ? 'dark-mode' : ''}`}>
                <div className="auth-card">
                    <span className="auth-loading">Loading...</span>
                </div>
            </div>
        );
    }

    // Invite-only instance: creating a new company is closed. People invited to
    // join a team come in through their invite link, not this page.
    if (open === false) {
        return (
            <div className={`auth-page ${darkMode ? 'dark-mode' : ''}`}>
                <div className="auth-card">
                    <h1 className="auth-title">Syntext</h1>
                    <p className="auth-sub">Sign-ups are by invitation.</p>
                    <p className="auth-hint">
                        New accounts on this instance are created by invitation only. If you
                        were invited to join a team, use the invite link from your email.
                        Otherwise, get in touch and we will set you up.
                    </p>
                    <p className="auth-hint">
                        Already have an account?{' '}
                        <button type="button" className="auth-link" onClick={() => navigate('/login')}>
                            Sign in
                        </button>
                    </p>
                </div>
            </div>
        );
    }

    return (
        <div className={`auth-page ${darkMode ? 'dark-mode' : ''}`}>
            <div className="auth-card">
                <h1 className="auth-title">Syntext</h1>
                <p className="auth-sub">Create your company account.</p>

                <form onSubmit={createAccount}>
                    <input
                        type="email"
                        className="auth-input"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder="Email"
                        autoComplete="email"
                        required
                    />
                    <input
                        type="password"
                        className="auth-input"
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        placeholder="Password (at least 10 characters)"
                        autoComplete="new-password"
                        minLength={10}
                        required
                    />
                    <input
                        type="text"
                        className="auth-input"
                        value={companyName}
                        onChange={(e) => setCompanyName(e.target.value)}
                        placeholder="Company name"
                        maxLength={100}
                        required
                    />
                    <p className="auth-hint auth-hint-quiet">
                        The company name is what your team sees and what your invites say.
                        You can change it later.
                    </p>
                    <Button className="w-full" type="submit" disabled={isWorking}>
                        {isWorking ? 'Setting up...' : 'Create my company account'}
                    </Button>
                </form>

                <p className="auth-hint">
                    Already have an account?{' '}
                    <button type="button" className="auth-link" onClick={() => navigate('/login')}>
                        Sign in
                    </button>
                </p>
                <p className="auth-hint auth-hint-quiet">
                    Joining a team? Use the invite link your colleague sent you. You do not
                    need a company account of your own.
                </p>
            </div>
        </div>
    );
};

export default SignUp;
