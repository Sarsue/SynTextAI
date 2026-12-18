/**
 * Settings > Homepage demo: turn it on, and remove a link visitors added
 * (api/routes/demo.py). Owners and admins only; the server enforces that.
 */
import React, { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import { N_, useT } from '../i18n';
import { SchemaInput, SchemaField, SchemaValues } from './SchemaFields';
import './ToolsPanel.css';

interface Loaded {
    schema: { properties: Record<string, SchemaField> };
    values: SchemaValues;
    available: boolean;
    links: { id: string; title: string; url: string }[];
}

// The settings' words come from the server (api/demo.py SCHEMA).
export const SERVER_WORDS = [
    N_('Let visitors try Syntext on the homepage'),
    N_('Anyone can add a file or a link and see its summary, written by your AI model. Their files are deleted once read.'),
    N_('Show the last 10 public links visitors added'),
    N_('Only YouTube and web page links, never files.'),
];

const DemoPanel: React.FC = () => {
    const { t } = useT();
    const [loaded, setLoaded] = useState<Loaded | null>(null);
    const [note, setNote] = useState<string | null>(null);

    const load = () => apiFetch('/api/v1/demo/settings')
        .then(async res => { if (res.ok) setLoaded(await res.json()); else setNote(t('Could not load the settings.')); })
        .catch(() => setNote(t('Could not load the settings.')));
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useEffect(() => { void load(); }, []);

    const change = async (values: SchemaValues) => {
        const res = await apiFetch('/api/v1/demo/settings', { method: 'PUT', body: JSON.stringify(values) }).catch(() => null);
        setNote(res?.ok ? t('Saved') : t('Could not save the settings.'));
        if (res?.ok) await load();
    };
    const remove = async (id: string) => {
        await apiFetch(`/api/v1/demo/links/${id}`, { method: 'DELETE' }).catch(() => null);
        await load();
    };

    if (!loaded) return note ? <p className="tools-note">{note}</p> : null;
    return (
        <div className="section-content tools-form" style={{ maxWidth: 520 }}>
            {!loaded.available && <p className="tools-problem">{t('The demo needs Redis, which is not running.')}</p>}
            {Object.entries(loaded.schema.properties).map(([key, f]) => (
                <div key={key} className="tools-field tools-field--check">
                    <label htmlFor={`demo-${key}`}>{t(f.title || key)}</label>
                    <SchemaInput id={`demo-${key}`} field={f} value={loaded.values[key]} disabled={!loaded.available}
                        onChange={v => void change({ ...loaded.values, [key]: v })} />
                    {f.description && <p className="tools-note">{t(f.description)}</p>}
                </div>
            ))}
            {note && <p className="tools-note" role="status">{note}</p>}
            {loaded.links.length > 0 && (
                <>
                    <h3 className="settings-label">{t('Links people tried')}</h3>
                    <ul className="tools-runs">
                        {loaded.links.map(l => (
                            <li key={l.id} className="tools-run-head">
                                <span className="tools-run-title" title={l.url}>{l.title}</span>
                                <button type="button" className="tools-link" onClick={() => void remove(l.id)}
                                    aria-label={t('Remove {name}', { name: l.title })}>{t('Remove')}</button>
                            </li>
                        ))}
                    </ul>
                </>
            )}
        </div>
    );
};

export default DemoPanel;
