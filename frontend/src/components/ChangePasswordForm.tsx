import React, { useState } from 'react';
import { useUserContext } from '../UserContext';
import { useToast } from '../contexts/ToastContext';
import { Button } from '@/components/ui/button';
import { useT } from '../i18n';

/**
 * Change your own password: current, new, and the new one again.
 *
 * Used in two places: forced on the owner's first sign-in (to replace the
 * starting password from .env), and in Settings > Password for anyone. The
 * password lives only in the database; this is the one way to change it.
 */
const ChangePasswordForm: React.FC<{ onDone?: () => void; submitLabel?: string }> = ({
    onDone,
    submitLabel,
}) => {
    const { t } = useT();
    const { changePassword } = useUserContext();
    const { addToast } = useToast();
    const [current, setCurrent] = useState('');
    const [next, setNext] = useState('');
    const [again, setAgain] = useState('');
    const [isWorking, setIsWorking] = useState(false);

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (next !== again) {
            addToast(t('The new passwords do not match.'), 'error');
            return;
        }
        setIsWorking(true);
        try {
            await changePassword(current, next);
            setCurrent('');
            setNext('');
            setAgain('');
            addToast(t('Password changed.'), 'success');
            onDone?.();
        } catch (err) {
            addToast(err instanceof Error ? err.message : t('Could not change your password.'), 'error');
        } finally {
            setIsWorking(false);
        }
    };

    return (
        <form onSubmit={submit}>
            <input
                type="password"
                className="auth-input"
                value={current}
                onChange={(e) => setCurrent(e.target.value)}
                placeholder={t('Current password')}
                autoComplete="current-password"
                required
            />
            <input
                type="password"
                className="auth-input"
                value={next}
                onChange={(e) => setNext(e.target.value)}
                placeholder={t('New password (at least 10 characters)')}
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
                autoComplete="new-password"
                minLength={10}
                required
            />
            <Button className="w-full" type="submit" disabled={isWorking}>
                {isWorking ? t('Saving...') : (submitLabel ?? t('Change password'))}

            </Button>
        </form>
    );
};

export default ChangePasswordForm;
