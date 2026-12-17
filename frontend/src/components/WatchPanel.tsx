/**
 * Settings > Watched folder: which workspace the folder named in WATCH_FOLDER
 * fills, and how the last check went (api/watch.py, api/routes/watch.py).
 * Owners and admins only; the server enforces that.
 */
import React, { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import { N_, useT } from '../i18n';
import './ToolsPanel.css';

// What the worker reports (api/watch.py), translated here.
export const SERVER_WORDS = [
    N_('The person who chose this workspace can no longer add documents to it. Choose the workspace again.'),
    N_('The folder is empty or missing, so nothing was removed. Check that WATCH_FOLDER still points to it.'),
    N_('The new version could not be read; the old one stays.'),
    N_('Many files disappeared at once, so nothing was removed. If you meant it, choose the workspace again to start afresh.'),
    N_('It is empty.'),
    N_('Recordings need the speech service, which is off.'),
    N_('It is over 100 MB.'),
    N_('Another document in the workspace has this name.'),
    N_('It could not be opened. If it is only in the cloud, make it available on this computer.'),
    N_('It could not be stored. It will be tried again.'),
];

interface Status {
    checked_at?: string;
    found?: boolean;
    files?: number;
    added?: number;
    updated?: number;
    removed?: number;
    waiting?: number;
    skipped?: { name: string; why: string }[];
    warning?: string | null;
}

const WatchPanel: React.FC = () => {
    const { t, tp } = useT();
    const [workspaces, setWorkspaces] = useState<{ id: number; name: string }[]>([]);
    const [chosen, setChosen] = useState<number | null>(null);
    const [status, setStatus] = useState<Status>({});
    const [note, setNote] = useState<string | null>(null);

    const load = () => apiFetch('/api/v1/watch')
        .then(async res => {
            if (!res.ok) { setNote(t('Could not load the settings.')); return; }
            const found = await res.json();
            setChosen(found.workspace_id);
            setStatus(found.status || {});
        })
        .catch(() => setNote(t('Could not load the settings.')));

    useEffect(() => {
        void load();
        apiFetch('/api/v1/workspaces')
            .then(res => res.ok ? res.json() : { items: [] })
            .then(data => setWorkspaces((data.items || []).filter((w: any) => w && typeof w.id === 'number')))
            .catch(() => undefined);
        // Follow the worker's checks while the panel is open.
        const every = window.setInterval(() => void load(), 15000);
        return () => window.clearInterval(every);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    const choose = async (value: string) => {
        const workspace_id = value ? Number(value) : null;
        const res = await apiFetch('/api/v1/watch', { method: 'PUT', body: JSON.stringify({ workspace_id }) })
            .catch(() => null);
        setNote(res?.ok ? t('Saved') : t('Could not save the settings.'));
        if (res?.ok) await load();
    };

    const checked = status.checked_at ? new Date(status.checked_at).toLocaleString() : null;
    return (
        <div className="section-content tools-form" style={{ maxWidth: 560 }}>
            <p className="tools-note">
                {t('Syntext can keep a workspace in step with a folder on this computer, such as your OneDrive, Dropbox or Google Drive folder. New and changed files are read, and removed files are removed. Syntext only reads the folder and never changes it.')}
            </p>
            <p className="tools-note">
                {t('To choose the folder, set WATCH_FOLDER in the .env file next to Syntext, then restart Syntext.')}
            </p>
            <div className="tools-field">
                <label htmlFor="watch-workspace">{t('Add its files to')}</label>
                <select id="watch-workspace" value={chosen ?? ''} onChange={e => void choose(e.target.value)}>
                    <option value="">{t('Not watching')}</option>
                    {workspaces.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}
                </select>
                <p className="tools-note">{t('Files are added as you. Changing the workspace starts afresh; documents already added stay.')}</p>
            </div>
            {note && <p className="tools-note" role="status">{note}</p>}
            {chosen && !checked && <p className="tools-note">{t('Waiting for the first check, within a minute.')}</p>}
            {chosen && checked && (
                <>
                    {status.warning && <p className="tools-problem" role="alert">{t(status.warning)}</p>}
                    {!status.found && !status.warning && (
                        <p className="tools-problem">{t('No folder found. Set WATCH_FOLDER in .env and restart Syntext.')}</p>
                    )}
                    {status.found && (
                        <p className="tools-note">
                            {t('Last checked {time}.', { time: checked })}{' '}
                            {tp(status.files || 0, '{count} file Syntext can read.', '{count} files Syntext can read.')}
                            {status.waiting ? ` ${tp(status.waiting, '{count} still saving.', '{count} still saving.')}` : ''}
                        </p>
                    )}
                    {(status.added || status.updated || status.removed) ? (
                        <p className="tools-note">
                            {t('That check: {added} added, {updated} updated, {removed} removed.', {
                                added: String(status.added || 0), updated: String(status.updated || 0),
                                removed: String(status.removed || 0),
                            })}
                        </p>
                    ) : null}
                    {status.skipped && status.skipped.length > 0 && (
                        <>
                            <h3 className="settings-label">{t('Not added')}</h3>
                            <ul className="tools-runs">
                                {status.skipped.map(s => (
                                    <li key={s.name} className="tools-run-head">
                                        <span className="tools-run-title" title={s.name}>{s.name}</span>
                                        <span className="tools-note">{t(s.why)}</span>
                                    </li>
                                ))}
                            </ul>
                        </>
                    )}
                </>
            )}
        </div>
    );
};

export default WatchPanel;
