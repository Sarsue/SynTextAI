import React, { useState } from 'react';
import { requestPasswordReset } from '../api';
import { Button } from '@/components/ui/button';
import { useT } from '../i18n';

/**
 * "Forgot password?" on the sign-in page.
 *
 * With email set up it sends the one-hour link that ResetPassword.tsx opens. Without
 * it, it says who can help instead of promising a message that never comes. It never
 * says whether an address has an account.
 */
const ForgotPassword: React.FC<{ email: string; canEmail: boolean; onBack: () => void }> = ({ email: typed, canEmail, onBack }) => {
    const { t } = useT();
    const [email, setEmail] = useState(typed);
    const [isWorking, setIsWorking] = useState(false);
    const [sent, setSent] = useState(false);
    const [problem, setProblem] = useState('');

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        setProblem('');
        setIsWorking(true);
        try {
            await requestPasswordReset(email.trim());
            setSent(true);
        } catch (err) {
            setProblem(err instanceof Error ? t(err.message) : t('Could not send the link. Try again in a minute.'));
        } finally {
            setIsWorking(false);
        }
    };

    return (
        <div className="auth-card">
            <h1 className="auth-title">{t('Forgot your password?')}</h1>
            {!canEmail ? (
                <p className="auth-sub">
                    {t('This Syntext does not send email. Ask an owner or admin of your company for a reset link: they make one under Team, and it lets you choose a new password.')}
                </p>
            ) : sent ? (
                <p className="auth-sub" role="status">
                    {t('If {email} has an account, a link is on its way. It works once, for one hour. Look in your spam folder too.', { email: email.trim() })}
                </p>
            ) : (
                <>
                <p className="auth-sub">{t('We will send you a link to choose a new one.')}</p>
                <form className="auth-form" onSubmit={submit}>
                    <input
                        className="auth-input"
                        type="email"
                        placeholder={t('Email')}
                        aria-label={t('Email')}
                        value={email}
                        onChange={e => setEmail(e.target.value)}
                        autoComplete="email"
                        required
                    />
                    {problem && <p className="auth-hint" role="alert">{problem}</p>}
                    <Button type="submit" className="w-full" disabled={isWorking}>{isWorking ? t('Sending...') : t('Send the link')}</Button>
                </form>
                </>
            )}
            <p className="auth-hint">
                <button type="button" className="auth-link" onClick={onBack}>{t('Back to sign in')}</button>
            </p>
        </div>
    );
};

export default ForgotPassword;
