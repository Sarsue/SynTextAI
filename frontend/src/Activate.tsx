import React, { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useUserContext } from './UserContext';
import { useToast } from './contexts/ToastContext';
import { provisionCheckout, resetPassword } from './api';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';

/**
 * Where Stripe sends a customer after they pay. The payment already happened;
 * this page finishes the account.
 *
 * It calls the server with the Checkout session id, which the server verifies
 * with Stripe and uses to create (or find) the account, then hands back the
 * buyer's email and a one-time token. The person sets a password, and we sign
 * them straight in. No account exists in the browser until this runs, so the
 * page is public: the verified Stripe session is the authorization.
 */
const Activate: React.FC = () => {
    const [params] = useSearchParams();
    const navigate = useNavigate();
    const { login, darkMode } = useUserContext();
    const { addToast } = useToast();

    const sessionId = params.get('session_id') || '';
    const [email, setEmail] = useState('');
    const [token, setToken] = useState('');
    const [password, setPassword] = useState('');
    const [loading, setLoading] = useState(true);
    const [failed, setFailed] = useState(false);
    const [saving, setSaving] = useState(false);

    useEffect(() => {
        let cancelled = false;
        if (!sessionId) {
            setLoading(false);
            setFailed(true);
            return;
        }
        provisionCheckout(sessionId)
            .then(info => {
                if (cancelled) return;
                setEmail(info.email);
                setToken(info.set_password_token);
            })
            .catch(() => {
                if (!cancelled) setFailed(true);
            })
            .finally(() => {
                if (!cancelled) setLoading(false);
            });
        return () => {
            cancelled = true;
        };
    }, [sessionId]);

    const onSubmit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (password.length < 10) {
            addToast('Use a password of at least 10 characters.', 'error');
            return;
        }
        setSaving(true);
        try {
            await resetPassword(token, password);
            await login(email, password);
            navigate('/chat');
        } catch (err) {
            addToast(err instanceof Error ? err.message : 'Could not finish setup.', 'error');
            setSaving(false);
        }
    };

    return (
        <div className={`activate ${darkMode ? 'dark-mode' : ''}`} style={wrap}>
            <div style={card}>
                {loading && <p>Setting up your account…</p>}

                {!loading && failed && (
                    <>
                        <h1 style={heading}>We could not finish setup</h1>
                        <p style={muted}>
                            Your payment went through. If this page did not finish, email{' '}
                            <a href="mailto:osas@osas-inc.com?subject=Syntext%20activation">
                                osas@osas-inc.com
                            </a>{' '}
                            and we will get you in.
                        </p>
                    </>
                )}

                {!loading && !failed && (
                    <>
                        <h1 style={heading}>You're in. Set a password.</h1>
                        <p style={muted}>
                            Your subscription is active for <strong>{email}</strong>. Choose a
                            password to finish.
                        </p>
                        <form onSubmit={onSubmit} style={form}>
                            <Input
                                type="password"
                                autoFocus
                                value={password}
                                placeholder="New password (10+ characters)"
                                onChange={e => setPassword(e.target.value)}
                            />
                            <Button type="submit" disabled={saving} className="home-btn-primary">
                                {saving ? 'Setting up…' : 'Enter Syntext'}
                            </Button>
                        </form>
                    </>
                )}
            </div>
        </div>
    );
};

const wrap: React.CSSProperties = {
    minHeight: '100vh',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    padding: '24px',
};
const card: React.CSSProperties = { width: '100%', maxWidth: 420 };
const heading: React.CSSProperties = { fontSize: '1.5rem', marginBottom: 8 };
const muted: React.CSSProperties = { opacity: 0.8, marginBottom: 20, lineHeight: 1.5 };
const form: React.CSSProperties = { display: 'flex', flexDirection: 'column', gap: 12 };

export default Activate;
