import React, { useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { resetPassword } from './api';
import { useUserContext } from './UserContext';
import { useToast } from './contexts/ToastContext';
import { Button } from '@/components/ui/button';
import { useT } from './i18n';

/**
 * Where a password reset link lands: choose a new password, once.
 *
 * The link comes from an admin (Team, api/routes/organizations.py) or by email
 * (api/routes/auth.py). Both were being sent for weeks with no page here to
 * open them: the app fell through to the home page and the old password stayed
 * (found by Osas, 2026-12-29). test_member_reset_link.py now checks that every
 * link the server makes has a page.
 */
const ResetPassword: React.FC = () => {
    const { token = '' } = useParams();
    const navigate = useNavigate();
    const { darkMode } = useUserContext();
    const { addToast } = useToast();
    const { t } = useT();
    const [next, setNext] = useState('');
    const [again, setAgain] = useState('');
    const [isWorking, setIsWorking] = useState(false);
    const [done, setDone] = useState(false);
    const [problem, setProblem] = useState('');

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (next !== again) {
            setProblem(t('The new passwords do not match.'));
            return;
        }
        setProblem('');
        setIsWorking(true);
        try {
            await resetPassword(token, next);
            setDone(true);
            addToast(t('Password changed.'), 'success');
        } catch (err) {
            setProblem(err instanceof Error ? t(err.message) : t('Could not reset your password.'));
        } finally {
            setIsWorking(false);
        }
    };

    return (
        <div className={`auth-page ${darkMode ? 'dark-mode' : ''}`}>
            <div className="auth-card">
                <h1 className="auth-title">{done ? t('Password changed.') : t('Choose your password')}</h1>
                {done ? (
                    <>
                        <p className="auth-sub">{t('Sign in with your new password. The old one no longer works.')}</p>
                        <Button className="w-full" onClick={() => navigate('/login', { replace: true })}>{t('Sign in')}</Button>
                    </>
                ) : (
                    <form onSubmit={submit}>
                        <input
                            type="password"
                            className="auth-input"
                            value={next}
                            onChange={(e) => setNext(e.target.value)}
                            placeholder={t('New password (at least 10 characters)')}
                            aria-label={t('New password (at least 10 characters)')}
                            autoComplete="new-password"
                            minLength={10}
                            required
                        />
                        <input
                            type="password"
                            className="auth-input"
                            value={again}
                            onChange={(e) => setAgain(e.target.value)}
                            placeholder={t('New password again')}
                            aria-label={t('New password again')}
                            autoComplete="new-password"
                            minLength={10}
                            required
                        />
                        {problem && <p className="auth-hint" role="alert">{problem}</p>}
                        <Button className="w-full" type="submit" disabled={isWorking}>
                            {isWorking ? t('Saving...') : t('Change password')}
                        </Button>
                    </form>
                )}
            </div>
        </div>
    );
};

export default ResetPassword;
