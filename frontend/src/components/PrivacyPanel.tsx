/**
 * Settings > Privacy: what the privacy filter hides before text leaves the
 * install (api/privacy.py). Drawn from the schema the server sends, with the
 * same fields tools use (SchemaFields). Owners and admins only; the server
 * enforces that, this only hides the screen.
 */
import React, { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import { useT } from '../i18n';
import { SchemaInput, SchemaField, SchemaValues, cleanValues } from './SchemaFields';
import './ToolsPanel.css';

interface Loaded {
    schema: { properties: Record<string, SchemaField> };
    values: SchemaValues;
    local: { chat: boolean; indexing: boolean };
    hidden_last_7_days: Record<string, number>;
}

interface Preview { sent: string; found: { kind: string; action: string }[] }

const KIND_WORDS: Record<string, string> = {
    card: 'Card numbers', bank: 'Bank account numbers', gov_id: 'Government ID numbers', email: 'Email addresses',
    phone: 'Phone numbers', term: 'Your own words', pattern: 'Your own number formats',
};

const PrivacyPanel: React.FC = () => {
    const { t } = useT();
    const [loaded, setLoaded] = useState<Loaded | null>(null);
    const [values, setValues] = useState<SchemaValues>({});
    const [note, setNote] = useState<string | null>(null);
    const [sample, setSample] = useState('');
    const [preview, setPreview] = useState<Preview | null>(null);
    const [problem, setProblem] = useState<string | null>(null);

    useEffect(() => {
        apiFetch('/api/v1/privacy').then(async res => {
            if (!res.ok) { setProblem(t('Only an owner or admin can see or change privacy settings.')); return; }
            const body: Loaded = await res.json();
            setLoaded(body);
            setValues(body.values);
        }).catch(() => setProblem(t('Could not load the privacy settings.')));
    }, [t]);

    const choice = (v: string) => ({ hide: t('Hide'), refuse: t('Refuse to send'), off: t('Off') }[v] || v);

    const save = async () => {
        setNote(null);
        const res = await apiFetch('/api/v1/privacy', {
            method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cleanValues(values)),
        }).catch(() => null);
        if (!res?.ok) {
            const body = await res?.json().catch(() => ({}));
            setNote(typeof body?.detail === 'string' ? body.detail : t('Could not save the settings.'));
            return;
        }
        setValues((await res.json()).values);
        setNote(t('Saved'));
    };

    const test = async () => {
        const res = await apiFetch('/api/v1/privacy/preview', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text: sample, values: cleanValues(values) }),
        }).catch(() => null);
        setPreview(res?.ok ? await res.json() : null);
    };

    if (problem) return <p className="tools-note">{problem}</p>;
    if (!loaded) return null;

    const fields = loaded.schema.properties;
    const field = (key: string) => fields[key] && (
        <div key={key} className={`tools-field${fields[key].type === 'boolean' ? ' tools-field--check' : ''}`}>
            <label htmlFor={`privacy-${key}`}>{t(fields[key].title || key)}</label>
            <SchemaInput id={`privacy-${key}`} field={fields[key]} value={values[key]} choiceLabel={choice}
                onChange={v => setValues(prev => ({ ...prev, [key]: v }))} />
            {fields[key].description && <p className="tools-note">{t(fields[key].description as string)}</p>}
        </div>
    );
    const hidden = Object.entries(loaded.hidden_last_7_days || {}).filter(([, n]) => n > 0);

    return (
        <div className="section-content tools-form privacy-panel" style={{ maxWidth: 520 }}>
            <p className="tools-note">
                {t('Before text goes to an AI service outside this install, these details are hidden. Answers put them back, so people see the real values. The details are never stored.')}
            </p>
            {loaded.local.chat && loaded.local.indexing && (
                <p className="tools-note">{t('Your AI models run on this install, so nothing leaves it. You can still turn this on.')}</p>
            )}

            <h3 className="settings-label">{t('Where')}</h3>
            {['chat', 'indexing'].map(field)}

            <h3 className="settings-label">{t('What')}</h3>
            {['card', 'bank', 'gov_id', 'email', 'phone'].map(field)}
            <p className="tools-note">
                {t('Hide swaps the detail for a placeholder. Refuse to send stops a question or a tool that includes it. Details in your own documents are always hidden, never refused.')}
            </p>

            <h3 className="settings-label">{t('Your own')}</h3>
            {['terms', 'terms_action', 'patterns', 'patterns_action'].map(field)}

            <div className="tools-actions">
                <button type="button" className="tools-run" onClick={save}>{t('Save')}</button>
            </div>
            {note && <p className="tools-note" role="status">{note}</p>}

            <h3 className="settings-label">{t('Try it')}</h3>
            <div className="tools-field">
                <label htmlFor="privacy-sample">{t('Paste some text to see what would be sent')}</label>
                <textarea id="privacy-sample" rows={4} value={sample} onChange={e => setSample(e.target.value)} />
            </div>
            <button type="button" className="tools-link" onClick={test} disabled={!sample.trim()}>{t('Show what would be sent')}</button>
            {preview && (
                <div className="tools-field">
                    <pre className="privacy-preview">{preview.sent}</pre>
                    {preview.found.length === 0
                        ? <p className="tools-note">{t('Nothing would be hidden.')}</p>
                        : <p className="tools-note">{preview.found.map(f => `${t(KIND_WORDS[f.kind] || f.kind)}: ${choice(f.action)}`).join(' · ')}</p>}
                </div>
            )}

            <h3 className="settings-label">{t('Last 7 days')}</h3>
            <p className="tools-note">
                {hidden.length
                    ? hidden.map(([k, n]) => `${t(KIND_WORDS[k] || k)}: ${n.toLocaleString()}`).join(' · ')
                    : t('Nothing hidden yet.')}
            </p>
        </div>
    );
};

export default PrivacyPanel;
