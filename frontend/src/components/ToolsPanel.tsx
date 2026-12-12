/**
 * The Tools menu: tools this install's add-ons offer, in each workspace.
 *
 * Approved by Osas, 2026-12-12 (step 4 of add-on contract v1;
 * api/addon/tools.py). Pick a tool, fill in the form Syntext draws from the
 * tool's JSON Schema, press Run, and watch it. The server checks every value
 * again; the form's own checks are only there to answer faster.
 *
 * With no tools installed, and no runs to show, the panel renders nothing, so a
 * free install looks exactly as it did. On a phone it sits in the Knowledge tab,
 * because it lives in the left column. Live progress arrives on the same socket
 * as upload progress (UserContext, 'addon_job'); the list also reloads on focus.
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Wrench, Square, FileText, Loader2 } from 'lucide-react';
import { apiFetch } from '../api';
import { useT } from '../i18n';
import { useUserContext } from '../UserContext';
import './DraftsPanel.css';
import './ToolsPanel.css';

type Field = {
    type: 'string' | 'number' | 'integer' | 'boolean';
    title?: string;
    description?: string;
    default?: unknown;
    enum?: string[];
    minimum?: number;
    maximum?: number;
    maxLength?: number;
    format?: 'document';
    accept?: string[];
};

type FieldWords = { title?: string; description?: string };
type Words = { title?: string; description?: string; fields?: Record<string, FieldWords> };

interface Tool {
    addon: string;
    name: string;
    title: string;
    description: string;
    form: { properties: Record<string, Field>; required?: string[] };
    produces: 'draft' | 'file' | 'nothing';
    translations: Record<string, Words>;
}

interface Run {
    id: string;
    addon: string;
    job: string;
    status: 'waiting' | 'running' | 'done' | 'failed' | 'stopped';
    stopping: boolean;
    progress: { done: number; total: number | null; message: string } | null;
    outputs: { kind: 'draft' | 'file'; id: number }[];
    error: string | null;
    started_by_name: string | null;
    mine: boolean;
}

interface Doc { id: number; file_name: string }

export const ADDON_JOB_EVENT = 'syntext:addon-job';

interface ToolsPanelProps {
    workspaceId: number | null;
    onOpenDraft: (draftId: number) => void;
    onOpenFile: (fileId: number) => void;
    /** A run finished and made something: reload that list. */
    onResults: (kinds: ('draft' | 'file')[]) => void;
}

const FINAL = new Set(['done', 'failed', 'stopped']);

const ToolsPanel: React.FC<ToolsPanelProps> = ({ workspaceId, onOpenDraft, onOpenFile, onResults }) => {
    const { user } = useUserContext();
    const { t, language } = useT();
    const [tools, setTools] = useState<Tool[]>([]);
    const [runs, setRuns] = useState<Run[]>([]);
    const [open, setOpen] = useState(false);
    const [picked, setPicked] = useState<Tool | null>(null);
    const [values, setValues] = useState<Record<string, unknown>>({});
    const [docs, setDocs] = useState<Doc[]>([]);
    const [problem, setProblem] = useState<string | null>(null);
    const [starting, setStarting] = useState(false);

    const words = useCallback((tool: Tool): Words => tool.translations?.[language] || {}, [language]);
    const titleOf = useCallback((tool: Tool) => words(tool).title || tool.title, [words]);
    const fieldTitle = useCallback((tool: Tool, key: string) =>
        words(tool).fields?.[key]?.title || tool.form.properties[key]?.title || key, [words]);

    const load = useCallback(async () => {
        if (!user || workspaceId === null) { setTools([]); setRuns([]); return; }
        try {
            const [toolsRes, runsRes] = await Promise.all([
                apiFetch(`/api/v1/workspaces/${workspaceId}/tools`),
                apiFetch(`/api/v1/workspaces/${workspaceId}/tool-runs`),
            ]);
            setTools(toolsRes.ok ? (await toolsRes.json()).tools || [] : []);
            setRuns(runsRes.ok ? (await runsRes.json()).runs || [] : []);
        } catch {
            setTools([]);
            setRuns([]);
        }
    }, [user, workspaceId]);

    useEffect(() => { setPicked(null); load(); }, [load]);

    useEffect(() => {
        const onFocus = () => { if (!document.hidden) load(); };
        document.addEventListener('visibilitychange', onFocus);
        window.addEventListener('focus', onFocus);
        return () => {
            document.removeEventListener('visibilitychange', onFocus);
            window.removeEventListener('focus', onFocus);
        };
    }, [load]);

    // Live progress for runs this person started.
    useEffect(() => {
        const onUpdate = async (event: Event) => {
            const update = (event as CustomEvent).detail as
                { job_id: string; status: Run['status']; progress: Run['progress']; error: string | null };
            setRuns(prev => prev.map(r => r.id !== update.job_id ? r : {
                ...r,
                status: update.status,
                progress: update.progress ?? r.progress,
                error: update.error ?? r.error,
            }));
            if (FINAL.has(update.status) && workspaceId !== null) {
                // The outputs are on the run, not in the live update.
                const res = await apiFetch(`/api/v1/workspaces/${workspaceId}/tool-runs`).catch(() => null);
                if (!res?.ok) return;
                const fresh: Run[] = (await res.json()).runs || [];
                setRuns(fresh);
                const done = fresh.find(r => r.id === update.job_id);
                if (done?.outputs.length) onResults(Array.from(new Set(done.outputs.map(o => o.kind))));
            }
        };
        window.addEventListener(ADDON_JOB_EVENT, onUpdate);
        return () => window.removeEventListener(ADDON_JOB_EVENT, onUpdate);
    }, [workspaceId, onResults]);

    const documentFields = useMemo(() => picked
        ? Object.entries(picked.form.properties).filter(([, f]) => f.format === 'document')
        : [], [picked]);

    useEffect(() => {
        if (!documentFields.length || workspaceId === null) { setDocs([]); return; }
        apiFetch(`/api/v1/files?workspace_id=${workspaceId}&page=1&page_size=100`)
            .then(res => res.ok ? res.json() : { items: [] })
            .then(data => setDocs(data.items || []))
            .catch(() => setDocs([]));
    }, [documentFields, workspaceId]);

    const choose = (tool: Tool) => {
        const start: Record<string, unknown> = {};
        Object.entries(tool.form.properties).forEach(([key, f]) => {
            if (f.default !== undefined) start[key] = f.default;
            else if (f.type === 'boolean') start[key] = false;
        });
        setValues(start);
        setProblem(null);
        setPicked(tool);
    };

    const run = async () => {
        if (!picked || workspaceId === null) return;
        const missing = (picked.form.required || []).find(k => values[k] === undefined || values[k] === '');
        if (missing) { setProblem(t('Fill in {field}.', { field: fieldTitle(picked, missing) })); return; }
        setStarting(true);
        setProblem(null);
        try {
            const res = await apiFetch(`/api/v1/workspaces/${workspaceId}/tools/${picked.addon}/${picked.name}/runs`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(values),
            });
            if (!res.ok) {
                const body = await res.json().catch(() => ({}));
                setProblem(typeof body.detail === 'string' ? body.detail : t('Could not start the tool.'));
                return;
            }
            setPicked(null);
            await load();
        } catch {
            setProblem(t('Could not start the tool.'));
        } finally {
            setStarting(false);
        }
    };

    const stop = async (id: string) => {
        setRuns(prev => prev.map(r => r.id === id ? { ...r, stopping: true } : r));
        await apiFetch(`/api/v1/addon-jobs/${id}/stop`, { method: 'POST' }).catch(() => null);
        await load();
    };

    if (tools.length === 0 && runs.length === 0) return null;

    const toolFor = (run: Run) => tools.find(x => x.addon === run.addon && x.name === run.job);
    const statusWord: Record<Run['status'], string> = {
        waiting: t('Waiting'), running: t('Running'), done: t('Done'), failed: t('Failed'), stopped: t('Stopped'),
    };

    const input = (key: string, f: Field) => {
        const set = (v: unknown) => setValues(prev => ({ ...prev, [key]: v }));
        const id = `tool-field-${key}`;
        if (f.format === 'document') {
            const accept = (f.accept || []).map(a => a.toLowerCase());
            const choices = docs.filter(d => !accept.length || accept.some(a => d.file_name.toLowerCase().endsWith(a)));
            return choices.length ? (
                <select id={id} value={String(values[key] ?? '')} onChange={e => set(e.target.value ? Number(e.target.value) : undefined)}>
                    <option value="">{t('Pick a document')}</option>
                    {choices.map(d => <option key={d.id} value={d.id}>{d.file_name}</option>)}
                </select>
            ) : <p className="tools-note">{t('No documents of this type here yet.')}</p>;
        }
        if (f.enum) {
            return (
                <select id={id} value={String(values[key] ?? '')} onChange={e => set(e.target.value || undefined)}>
                    <option value="">{t('Choose')}</option>
                    {f.enum.map(v => <option key={v} value={v}>{v}</option>)}
                </select>
            );
        }
        if (f.type === 'boolean') {
            return <input id={id} type="checkbox" checked={Boolean(values[key])} onChange={e => set(e.target.checked)} />;
        }
        if (f.type === 'number' || f.type === 'integer') {
            return (
                <input id={id} type="number" inputMode="decimal" min={f.minimum} max={f.maximum}
                    step={f.type === 'integer' ? 1 : 'any'} value={values[key] === undefined ? '' : String(values[key])}
                    onChange={e => set(e.target.value === '' ? undefined : Number(e.target.value))} />
            );
        }
        return (
            <input id={id} type="text" maxLength={f.maxLength} value={String(values[key] ?? '')}
                onChange={e => set(e.target.value)} />
        );
    };

    return (
        <div className="drafts-panel tools-panel">
            <button type="button" className="drafts-panel-header" onClick={() => setOpen(o => !o)} aria-expanded={open}>
                <Wrench className="size-4" />
                <span>{t('Tools')}</span>
                {runs.some(r => !FINAL.has(r.status)) && <Loader2 className="size-3.5 tools-spin" aria-label={t('Running')} />}
            </button>

            {open && (
                <div className="drafts-panel-body">
                    {picked ? (
                        <form className="tools-form" onSubmit={e => { e.preventDefault(); run(); }}>
                            <h4>{titleOf(picked)}</h4>
                            {(words(picked).description || picked.description) &&
                                <p className="tools-note">{words(picked).description || picked.description}</p>}
                            {Object.entries(picked.form.properties).map(([key, f]) => (
                                <div key={key} className={`tools-field${f.type === 'boolean' ? ' tools-field--check' : ''}`}>
                                    <label htmlFor={`tool-field-${key}`}>{fieldTitle(picked, key)}</label>
                                    {input(key, f)}
                                    {(words(picked).fields?.[key]?.description || f.description) &&
                                        <p className="tools-note">{words(picked).fields?.[key]?.description || f.description}</p>}
                                </div>
                            ))}
                            {problem && <p className="tools-problem" role="alert">{problem}</p>}
                            <div className="tools-actions">
                                <button type="submit" className="tools-run" disabled={starting}>{t('Run')}</button>
                                <button type="button" className="tools-cancel" onClick={() => setPicked(null)}>{t('Cancel')}</button>
                            </div>
                        </form>
                    ) : (
                        <ul className="drafts-list tools-list">
                            {tools.map(tool => (
                                <li key={`${tool.addon}.${tool.name}`}>
                                    <button type="button" onClick={() => choose(tool)}>
                                        <Wrench className="size-3.5" />
                                        <span className="drafts-list-title">{titleOf(tool)}</span>
                                    </button>
                                </li>
                            ))}
                        </ul>
                    )}

                    {runs.length > 0 && (
                        <ul className="tools-runs" aria-label={t('Recent runs')}>
                            {runs.map(r => {
                                const tool = toolFor(r);
                                const live = !FINAL.has(r.status);
                                return (
                                    <li key={r.id} className={`tools-run-row is-${r.status}`}>
                                        <div className="tools-run-head">
                                            <span className="tools-run-title">{tool ? titleOf(tool) : r.job}</span>
                                            <span className="tools-run-status">
                                                {r.stopping && live ? t('Stopping') : statusWord[r.status]}
                                            </span>
                                        </div>
                                        {live && r.progress?.message && <p className="tools-note">{r.progress.message}</p>}
                                        {live && r.progress?.total ? (
                                            <progress max={r.progress.total} value={r.progress.done} />
                                        ) : null}
                                        {r.status === 'failed' && r.error && <p className="tools-problem">{r.error}</p>}
                                        {!r.mine && r.started_by_name && (
                                            <p className="tools-note">{t('Run by {name}', { name: r.started_by_name })}</p>
                                        )}
                                        <div className="tools-run-actions">
                                            {r.outputs.map(o => (
                                                <button key={`${o.kind}-${o.id}`} type="button" className="tools-link"
                                                    onClick={() => o.kind === 'draft' ? onOpenDraft(o.id) : onOpenFile(o.id)}>
                                                    <FileText className="size-3" />
                                                    {o.kind === 'draft' ? t('Open the draft') : t('Open the file')}
                                                </button>
                                            ))}
                                            {live && r.mine && !r.stopping && (
                                                <button type="button" className="tools-link" onClick={() => stop(r.id)}>
                                                    <Square className="size-3" /> {t('Stop')}
                                                </button>
                                            )}
                                        </div>
                                    </li>
                                );
                            })}
                        </ul>
                    )}
                </div>
            )}
        </div>
    );
};

export default ToolsPanel;
