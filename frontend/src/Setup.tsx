import React, { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import { apiFetch } from './api';
import { useT } from './i18n';

// First-run setup (api/routes/setup.py). Opened from the link start.sh prints,
// which carries the setup code. Creates the company and the owner, takes the
// model key when the server has none, and signs the owner in.
interface Status {
    needs_setup: boolean;
    code_ok: boolean;
    model_key_needed: boolean;
    provider: string;
}

const Setup: React.FC = () => {
    const { t } = useT();
    const navigate = useNavigate();
    const [params] = useSearchParams();
    const code = params.get('code') || '';
    const [status, setStatus] = useState<Status | null>(null);
    const [company, setCompany] = useState('');
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [modelKey, setModelKey] = useState('');
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');

    useEffect(() => {
        apiFetch(`/api/v1/setup/status?code=${encodeURIComponent(code)}`)
            .then(r => r.json())
            .then(setStatus)
            .catch(() => setStatus({ needs_setup: false, code_ok: false, model_key_needed: false, provider: '' }));
    }, [code]);

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        setBusy(true);
        setError('');
        try {
            const res = await apiFetch('/api/v1/setup', {
                method: 'POST',
                body: JSON.stringify({ code, company, email, password, model_key: modelKey || null }),
            });
            if (!res.ok) {
                const body = await res.json().catch(() => ({}));
                setError(body.detail || t('Setup did not finish. Try again.'));
                return;
            }
            // The session cookie is set; a full load picks the owner up.
            window.location.assign('/welcome');
        } finally {
            setBusy(false);
        }
    };

    if (!status) return <div className="auth-page" />;

    if (!status.needs_setup || !status.code_ok) {
        return (
            <div className="auth-page">
                <div className="auth-card">
                    <h1 className="auth-title">Syntext</h1>
                    <p className="auth-sub">
                        {status.needs_setup
                            ? t('This setup link is not valid. Open the link the start command printed.')
                            : t('This install is already set up.')}
                    </p>
                    {!status.needs_setup && (
                        <Button className="w-full" onClick={() => navigate('/login')}>{t('Go to sign in')}</Button>
                    )}
                </div>
            </div>
        );
    }

    const provider = (() => {
        try { return new URL(status.provider).hostname.replace(/^api\./, ''); } catch { return status.provider; }
    })();

    return (
        <div className="auth-page">
            <div className="auth-card">
                <h1 className="auth-title">{t('Set up Syntext')}</h1>
                <p className="auth-sub">{t('Create your company and your account. You can invite your team after.')}</p>
                <form className="auth-form" onSubmit={submit}>
                    <input className="auth-input" placeholder={t('Company name')} value={company}
                        onChange={e => setCompany(e.target.value)} required autoComplete="organization" />
                    <input className="auth-input" type="email" placeholder={t('Your email')} value={email}
                        onChange={e => setEmail(e.target.value)} required autoComplete="email" />
                    <input className="auth-input" type="password" placeholder={t('Choose a password (at least 10 characters)')}
                        value={password} onChange={e => setPassword(e.target.value)} required minLength={10}
                        autoComplete="new-password" />
                    {status.model_key_needed && (
                        <>
                            <input className="auth-input" type="password" placeholder={t('Model API key')} value={modelKey}
                                onChange={e => setModelKey(e.target.value)} required autoComplete="off" />
                            <p className="auth-hint">
                                {t('Search and answers run on {provider}. Paste your API key from there.', { provider })}
                            </p>
                        </>
                    )}
                    {error && <p className="auth-hint" role="alert">{error}</p>}
                    <Button type="submit" className="w-full" disabled={busy}>
                        {busy ? t('Setting up...') : t('Finish setup')}
                    </Button>
                </form>
            </div>
        </div>
    );
};

export default Setup;
