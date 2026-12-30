/**
 * The Tools menu: tools this install's add-ons offer, in each workspace.
 *
 * Approved by Osas, 2026-12-12 (step 4 of add-on contract v1;
 * api/addon/tools.py). Pick a tool, fill in the form Syntext draws from the
 * tool's JSON Schema, press Run, and watch it. The server checks every value
 * again; the form's own checks are only there to answer faster.
 *
 * Step 7 (Osas, 2026-12-12, "layout A"): everything is a tool. Chat, Find and
 * Write are in this list with the rest; they have their own screens in ChatApp.
 * Every other tool's form and results are drawn in the main area (`stage`, through
 * a portal, so the tool keeps its state while its name stays in this list). On a
 * phone the list is in the Knowledge tab and picking a tool opens the main tab.
 * An add-on's own pages are here too (2026-12-13), each in a frame that knows the
 * workspace and the language.
 *
 * Three groups (Osas, 2026-12-29): the list grew with every tool, so the menu is
 * now what a person wants to do, and stays three long. Ask: Chat and Find. Change:
 * pick a file, then see only what works on that type. Create: Write and Make a video.
 * Each tool says its group (api/addon/tools.py). Ask and Create show their tools as
 * buttons over the main area (`bar`); Change shows its own under the file.
 * Live progress arrives on the same socket as upload progress (UserContext,
 * 'addon_job'); the list also reloads on focus.
 *
 * Step 6 (2026-12-12): behaviour people tune without code. A tool's saved
 * settings are drawn from its settings schema, in the same way as its form, and
 * a filled-in form can be saved as a named recipe and picked again next time.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Wrench, Square, FileText, Loader2, MessageSquare, PenLine } from 'lucide-react';
import { apiFetch } from '../api';
import { useT } from '../i18n';
import { useUserContext } from '../UserContext';
import { SchemaInput, SchemaField, SchemaDoc, SchemaValues, cleanValues } from './SchemaFields';
import TextResult, { TextAnswer } from './TextResult';
import './DraftsPanel.css';
import './ToolsPanel.css';

type Field = SchemaField;

type FieldWords = { title?: string; description?: string };
type Words = { title?: string; description?: string; fields?: Record<string, FieldWords> };

type Group = 'ask' | 'change' | 'create';

interface Tool {
    group: Group;
    addon: string;
    name: string;
    title: string;
    description: string;
    form: { properties: Record<string, Field>; required?: string[] };
    settings: { properties: Record<string, Field> } | null;
    produces: 'draft' | 'file' | 'text' | 'nothing';
    translations: Record<string, Words>;
}

/** An add-on's own page (api/addon/pages.py), shown in a frame. */
interface Page {
    group: Group;
    addon: string;
    name: string;
    title: string;
    url: string;
    translations: Record<string, { title?: string }>;
}

interface Run {
    id: string;
    addon: string;
    job: string;
    status: 'waiting' | 'running' | 'done' | 'failed' | 'stopped';
    stopping: boolean;
    progress: { done: number; total: number | null; message: string } | null;
    outputs: { kind: 'draft' | 'file'; id: number }[];
    text: TextAnswer | null;
    error: string | null;
    started_by_name: string | null;
    mine: boolean;
}

type Doc = SchemaDoc;

interface Recipe { id: string; title: string; inputs: Record<string, unknown> }

type Values = SchemaValues;

export const ADDON_JOB_EVENT = 'syntext:addon-job';

interface ToolsPanelProps {
    workspaceId: number | null;
    onOpenDraft: (draftId: number) => void;
    onOpenFile: (fileId: number) => void;
    /** A run finished and made something: reload that list. */
    onResults: (kinds: ('draft' | 'file')[]) => void;
    /** The open tool: 'chat', 'find', 'write' or '<addon>.<name>'. 'change' is
     *  Change before anything was picked in it. */
    active: string;
    onActivate: (key: string, title: string) => void;
    /** Writing a document needs the same permission as an upload. */
    canWrite: boolean;
    /** Where the open tool's form and results are drawn. */
    stage: HTMLElement | null;
    /** The workspace's files. When they change, a new one can be picked at once. */
    files: unknown;
    /** Where the buttons of the open group are drawn, over the main area. */
    bar: HTMLElement | null;
    /** A run opened from History: shown first, above the recent runs. */
    openedRun?: string | null;
    /** Goes up when someone presses New: the form starts again, empty. */
    fresh?: number;
    /** A run was started here. */
    onStarted?: () => void;
}

const keyOf = (tool: { addon: string; name: string }) => `${tool.addon}.${tool.name}`;

const FINAL = new Set(['done', 'failed', 'stopped']);

const ToolsPanel: React.FC<ToolsPanelProps> = ({
    workspaceId, onOpenDraft, onOpenFile, onResults, active, onActivate, canWrite, stage, bar, files, openedRun = null, fresh = 0, onStarted,
}) => {
    const { user } = useUserContext();
    const { t, language } = useT();
    const [tools, setTools] = useState<Tool[]>([]);
    const [pages, setPages] = useState<Page[]>([]);
    // What a tool's result asked a page to open with, such as a phrase.
    const [pageQuery, setPageQuery] = useState('');
    const [runs, setRuns] = useState<Run[]>([]);
    const [picked, setPicked] = useState<Tool | null>(null);
    const [values, setValues] = useState<Record<string, unknown>>({});
    const [docs, setDocs] = useState<Doc[]>([]);
    // Change: the file picked first. It fills the open tool's document field.
    const [file, setFile] = useState<number | undefined>();
    const [problem, setProblem] = useState<string | null>(null);
    const [opened, setOpened] = useState<Run | null>(null);
    const openedRow = useRef<HTMLLIElement | null>(null);
    const [starting, setStarting] = useState(false);
    const [recipes, setRecipes] = useState<Recipe[]>([]);
    const [recipeId, setRecipeId] = useState('');
    const [canEdit, setCanEdit] = useState(false);
    const [naming, setNaming] = useState<string | null>(null);
    const [showSettings, setShowSettings] = useState(false);
    const [settings, setSettings] = useState<Values>({});
    const [settingsNote, setSettingsNote] = useState<string | null>(null);

    const words = useCallback((tool: Tool): Words => tool.translations?.[language] || {}, [language]);
    const titleOf = useCallback((tool: Tool) => words(tool).title || tool.title, [words]);
    const fieldTitle = useCallback((tool: Tool, key: string) =>
        words(tool).fields?.[key]?.title || tool.form.properties[key]?.title || key, [words]);

    const load = useCallback(async () => {
        if (!user || workspaceId === null) { setTools([]); setPages([]); setRuns([]); return; }
        try {
            const [toolsRes, runsRes] = await Promise.all([
                apiFetch(`/api/v1/workspaces/${workspaceId}/tools`),
                apiFetch(`/api/v1/workspaces/${workspaceId}/tool-runs`),
            ]);
            const offered = toolsRes.ok ? await toolsRes.json() : {};
            setTools(offered.tools || []);
            setPages(offered.pages || []);
            setRuns(runsRes.ok ? (await runsRes.json()).runs || [] : []);
        } catch {
            setTools([]);
            setPages([]);
            setRuns([]);
        }
    }, [user, workspaceId]);

    useEffect(() => { setPicked(null); setFile(undefined); load(); }, [load]);

    // The open tool follows `active`. One this workspace does not offer gives way to Chat.
    useEffect(() => {
        if (['chat', 'find', 'write', 'change'].includes(active)) { setPicked(null); return; }
        if (pages.some(x => keyOf(x) === active)) { setPicked(null); return; }
        const tool = tools.find(x => keyOf(x) === active);
        if (!tool) { if (tools.length) onActivate('chat', t('Chat')); return; }
        if (!picked || keyOf(picked) !== active) void choose(tool);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [active, tools, pages]);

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

    // A run from History may be older than the recent ones, so ask for it by id.
    useEffect(() => {
        setOpened(null);
        if (!openedRun) return;
        setFile(undefined);
        let left = false;
        apiFetch(`/api/v1/addon-jobs/${openedRun}`)
            .then(res => res.ok ? res.json() : Promise.reject(res))
            .then(run => { if (!left) setOpened({ ...run, mine: true, started_by_name: null }); })
            .catch(() => { if (!left) setProblem(t('Could not open that result.')); });
        return () => { left = true; };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [openedRun]);

    useEffect(() => {
        if (opened) openedRow.current?.scrollIntoView({ block: 'start' });
    }, [opened]);

    useEffect(() => {
        if (fresh) setFile(undefined);
        if (fresh && picked) void choose(picked);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [fresh]);

    const documentFields = useMemo(() => picked
        ? Object.entries(picked.form.properties).filter(([, f]) => f.format === 'document')
        : [], [picked]);

    const changing = active === 'change' || picked?.group === 'change';
    // The field the picked file fills. Any other document field is asked for in the form.
    const fileKey = changing ? documentFields[0]?.[0] : undefined;
    const filled = fileKey ? { ...values, [fileKey]: file } : values;

    const needsDocs = changing || documentFields.length > 0;
    useEffect(() => {
        if (!needsDocs || workspaceId === null) { setDocs([]); return; }
        apiFetch(`/api/v1/files?workspace_id=${workspaceId}&page=1&page_size=100`)
            .then(res => res.ok ? res.json() : { items: [] })
            .then(data => setDocs(data.items || []))
            .catch(() => setDocs([]));
    }, [needsDocs, workspaceId, files]);

    const toolPath = (tool: Tool) => `/api/v1/workspaces/${workspaceId}/tools/${tool.addon}/${tool.name}`;

    const loadRecipes = useCallback(async (tool: Tool) => {
        const res = await apiFetch(`${toolPath(tool)}/recipes`).catch(() => null);
        setRecipes(res?.ok ? (await res.json()).recipes || [] : []);
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [workspaceId]);

    const choose = async (tool: Tool) => {
        const start: Values = {};
        Object.entries(tool.form.properties).forEach(([key, f]) => {
            if (f.default !== undefined) start[key] = f.default;
            else if (f.type === 'boolean') start[key] = false;
        });
        setValues(start);
        setProblem(null);
        setRecipeId('');
        setNaming(null);
        setShowSettings(false);
        setSettingsNote(null);
        setPicked(tool);
        loadRecipes(tool);
        const res = await apiFetch(`${toolPath(tool)}/settings`).catch(() => null);
        const body = res?.ok ? await res.json() : { values: {}, can_change: false };
        setSettings(body.values || {});
        setCanEdit(Boolean(body.can_change));
    };

    const useRecipe = (id: string) => {
        setRecipeId(id);
        const recipe = recipes.find(r => r.id === id);
        if (!recipe || !picked) return;
        // Keep the documents already picked: a recipe never holds one.
        setValues(prev => {
            const kept: Values = {};
            Object.entries(picked.form.properties).forEach(([key, f]) => {
                if (f.format === 'document' && prev[key] !== undefined) kept[key] = prev[key];
            });
            return { ...kept, ...recipe.inputs };
        });
    };

    const saveRecipe = async () => {
        if (!picked || naming === null) return;
        const res = await apiFetch(`${toolPath(picked)}/recipes`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ title: naming, inputs: cleanValues(values) }),
        }).catch(() => null);
        if (!res?.ok) {
            const body = await res?.json().catch(() => ({}));
            setProblem(typeof body?.detail === 'string' ? body.detail : t('Could not save the recipe.'));
            return;
        }
        const { recipe } = await res.json();
        setNaming(null);
        setProblem(null);
        await loadRecipes(picked);
        setRecipeId(recipe.id);
    };

    const deleteRecipe = async () => {
        if (!picked || !recipeId) return;
        await apiFetch(`${toolPath(picked)}/recipes/${recipeId}`, { method: 'DELETE' }).catch(() => null);
        setRecipeId('');
        await loadRecipes(picked);
    };

    const saveSettings = async () => {
        if (!picked) return;
        const clean = cleanValues(settings);
        const res = await apiFetch(`${toolPath(picked)}/settings`, {
            method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(clean),
        }).catch(() => null);
        if (!res?.ok) {
            const body = await res?.json().catch(() => ({}));
            setSettingsNote(typeof body?.detail === 'string' ? body.detail : t('Could not save the settings.'));
            return;
        }
        setSettings((await res.json()).values || {});
        setSettingsNote(t('Saved'));
    };

    const run = async () => {
        if (!picked || workspaceId === null) return;
        if (fileKey && file === undefined && picked.form.required?.includes(fileKey)) { setProblem(t('Pick a file first.')); return; }
        const missing = (picked.form.required || []).find(k => filled[k] === undefined || filled[k] === '');
        if (missing) { setProblem(t('Fill in {field}.', { field: fieldTitle(picked, missing) })); return; }
        setStarting(true);
        setProblem(null);
        // Lists go without their blank lines.
        const sent = cleanValues(filled);
        try {
            const res = await apiFetch(`${toolPath(picked)}/runs`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(sent),
            });
            if (!res.ok) {
                const body = await res.json().catch(() => ({}));
                setProblem(typeof body.detail === 'string' ? body.detail : t('Could not start the tool.'));
                return;
            }
            setOpened(null);
            onStarted?.();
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

    const live = (key: string) => runs.some(r => `${r.addon}.${r.job}` === key && !FINAL.has(r.status));
    const toolOf = (r: Run) => tools.find(x => keyOf(x) === `${r.addon}.${r.job}`);
    // Translate is two tools with one title, for a document and for a video: one list of runs.
    const isActive = (r: Run) => {
        const tool = toolOf(r);
        if (!tool) return false;
        return picked ? tool.addon === picked.addon && tool.title === picked.title : changing && tool.group === 'change';
    };
    // The live copy of the opened run when it is also a recent one.
    const first = opened && isActive(opened) ? runs.find(r => r.id === opened.id) || opened : null;
    const openRuns = [...(first ? [first] : []), ...runs.filter(r => isActive(r) && r.id !== first?.id)];
    const pageTitle = (page: Page) => page.translations?.[language]?.title || page.title;
    const openPage = (page: Page, query = '') => { setPageQuery(query); onActivate(keyOf(page), pageTitle(page)); };
    const page = pages.find(x => keyOf(x) === active);
    const pageAddress = page && (() => {
        const query = new URLSearchParams(pageQuery);
        query.set('workspace', String(workspaceId));
        query.set('language', language);
        return `${page.url}?${query}`;
    })();
    // A result's link to one of the pages opens it here, not in a new place.
    const followLink = (event: React.MouseEvent) => {
        const link = (event.target as Element).closest('a');
        const to = link && link.origin === window.location.origin && pages.find(x => x.url === link.pathname);
        if (!to || event.metaKey || event.ctrlKey || event.shiftKey) return;
        event.preventDefault();
        openPage(to, link.search);
    };
    const choices: { key: string; title: string; group: Group; open: () => void }[] = [
        ...[
            { key: 'chat', title: t('Chat'), group: 'ask' as const },
            { key: 'find', title: t('Find'), group: 'ask' as const },
            ...(canWrite ? [{ key: 'write', title: t('Write a document'), group: 'create' as const }] : []),
        ].map(x => ({ ...x, open: () => onActivate(x.key, x.title) })),
        ...tools.map(x => ({ key: keyOf(x), title: titleOf(x), group: x.group, open: () => onActivate(keyOf(x), titleOf(x)) })),
        ...pages.map(x => ({ key: keyOf(x), title: pageTitle(x), group: x.group, open: () => openPage(x) })),
    ];
    const group: Group = changing ? 'change' : choices.find(x => x.key === active)?.group || 'ask';
    const openChange = () => onActivate('change', t('Change'));
    const groups = [
        { key: 'ask' as const, title: t('Ask'), icon: MessageSquare },
        { key: 'change' as const, title: t('Change'), icon: Wrench },
        { key: 'create' as const, title: t('Create'), icon: PenLine },
    ].map(g => ({ ...g, choices: choices.filter(x => x.group === g.key) })).filter(g => g.choices.length);

    // What Change can do with a file: the tools whose first document field takes that type.
    const takes = (tool: Tool, id: number | undefined) => {
        const field = Object.values(tool.form.properties).find(f => f.format === 'document');
        if (!field) return true;
        const name = docs.find(d => d.id === id)?.file_name.toLowerCase();
        return name !== undefined && (!field.accept?.length || field.accept.some(a => name.endsWith(a.toLowerCase())));
    };
    const offered = choices.filter(x => {
        const tool = tools.find(y => keyOf(y) === x.key);
        return x.group === 'change' && (!tool || x.key === active || takes(tool, file));
    });
    const pickFile = (id: number | undefined) => {
        setFile(id);
        setProblem(null);
        if (!picked || id === undefined || takes(picked, id)) return;
        // From a document to a video, Translate stays Translate.
        const same = tools.find(x => x.addon === picked.addon && x.title === picked.title && takes(x, id));
        if (same) onActivate(keyOf(same), titleOf(same)); else openChange();
    };
    const buttons = (list: typeof choices, label: string) => (
        <div className="tools-choices" role="group" aria-label={label}>
            {list.map(x => (
                <button key={x.key} type="button" aria-pressed={active === x.key} onClick={x.open}>
                    {x.title}
                    {live(x.key) && <Loader2 className="size-3.5 tools-spin" aria-label={t('Running')} />}
                </button>
            ))}
        </div>
    );
    const shown = groups.find(g => g.key === group);
    const statusWord: Record<Run['status'], string> = {
        waiting: t('Waiting'), running: t('Running'), done: t('Done'), failed: t('Failed'), stopped: t('Stopped'),
    };

    const input = (key: string, f: Field, vals: Values = values,
                   setVals: React.Dispatch<React.SetStateAction<Values>> = setValues,
                   disabled = false, prefix = 'tool-field') => (
        <SchemaInput id={`${prefix}-${key}`} field={f} value={vals[key]} disabled={disabled} docs={docs}
            onChange={v => setVals(prev => ({ ...prev, [key]: v }))} />
    );

    return (
        <nav className="tools-panel" aria-label={t('Tools')}>
            <h4 className="tools-heading">{t('Tools')}</h4>
            <ul className="drafts-list tools-list">
                {groups.map(({ key, title, icon: Icon, choices: list }) => (
                    <li key={key}>
                        <button type="button" aria-current={group === key} onClick={key === 'change' ? openChange : list[0].open}>
                            <Icon className="size-3.5" />
                            <span className="drafts-list-title">{title}</span>
                            {list.some(x => live(x.key)) && <Loader2 className="size-3.5 tools-spin" aria-label={t('Running')} />}
                        </button>
                    </li>
                ))}
            </ul>

            {bar && shown && group !== 'change' && shown.choices.length > 1 && createPortal(buttons(shown.choices, shown.title), bar)}

            {page && stage && createPortal(
                // The key starts the page again when New is pressed.
                <iframe key={`${pageAddress} ${fresh}`} className="tools-page" src={pageAddress} title={pageTitle(page)} />, stage)}

            {(picked || changing) && stage && createPortal(
                <div className="tools-stage">
                    {changing && (
                        <div className="tools-change">
                            <h2>{t('Change a file')}</h2>
                            <p className="tools-note">{t('Your file stays as it is. What you make from it is new.')}</p>
                            <div className="tools-field">
                                <label htmlFor="tools-file">{t('File')}</label>
                                {docs.length ? (
                                    <select id="tools-file" value={file ?? ''}
                                        onChange={e => pickFile(e.target.value ? Number(e.target.value) : undefined)}>
                                        <option value="">{t('Pick a file')}</option>
                                        {docs.map(d => <option key={d.id} value={d.id}>{d.file_name}</option>)}
                                    </select>
                                ) : <p className="tools-note">{t('There are no files here yet. Add one first.')}</p>}
                            </div>
                            {offered.length > 0 && buttons(offered, t('What to do with it'))}
                            {file !== undefined && docs.length > 0 && !offered.length &&
                                <p className="tools-note">{t('Nothing here works on that type of file.')}</p>}
                        </div>
                    )}
                    {picked && <form className="tools-form" onSubmit={e => { e.preventDefault(); run(); }}>
                        {!changing && <h2>{titleOf(picked)}</h2>}
                        {(words(picked).description || picked.description) &&
                            <p className="tools-note">{words(picked).description || picked.description}</p>}
                        {recipes.length > 0 && (
                            <div className="tools-field tools-recipes">
                                <label htmlFor="tool-recipe">{t('Start from a recipe')}</label>
                                <div className="tools-recipe-row">
                                    <select id="tool-recipe" value={recipeId} onChange={e => useRecipe(e.target.value)}>
                                        <option value="">{t('None')}</option>
                                        {recipes.map(r => <option key={r.id} value={r.id}>{r.title}</option>)}
                                    </select>
                                    {canEdit && recipeId && (
                                        <button type="button" className="tools-link" onClick={deleteRecipe}>{t('Delete')}</button>
                                    )}
                                </div>
                            </div>
                        )}
                        {Object.entries(picked.form.properties).filter(([key]) => key !== fileKey).map(([key, f]) => (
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
                        </div>
                        {canEdit && (naming === null ? (
                            <button type="button" className="tools-link" onClick={() => setNaming(recipes.find(r => r.id === recipeId)?.title || '')}>
                                {t('Save as a recipe')}
                            </button>
                        ) : (
                            <div className="tools-field">
                                <label htmlFor="tool-recipe-name">{t('Recipe name')}</label>
                                <div className="tools-recipe-row">
                                    <input id="tool-recipe-name" type="text" maxLength={80} value={naming}
                                        placeholder={t('Monthly card statement for my accountant')}
                                        onChange={e => setNaming(e.target.value)} />
                                    <button type="button" className="tools-link" onClick={saveRecipe}>{t('Save')}</button>
                                    <button type="button" className="tools-link" onClick={() => setNaming(null)}>{t('Cancel')}</button>
                                </div>
                                <p className="tools-note">{t('Saved without its documents, so you can pick a new file next time.')}</p>
                            </div>
                        ))}
                        {picked.settings && Object.keys(picked.settings.properties).length > 0 && (
                            <div className="tools-settings">
                                <button type="button" className="tools-link" aria-expanded={showSettings}
                                    onClick={() => { setShowSettings(v => !v); setSettingsNote(null); }}>
                                    {t('Settings for this workspace')}
                                </button>
                                {showSettings && (
                                    <div className="tools-settings-body">
                                        {!canEdit && <p className="tools-note">{t('Only people who can edit this workspace can change these.')}</p>}
                                        {Object.entries(picked.settings.properties).map(([key, f]) => (
                                            <div key={key} className={`tools-field${f.type === 'boolean' ? ' tools-field--check' : ''}`}>
                                                <label htmlFor={`tool-setting-${key}`}>{words(picked).fields?.[key]?.title || f.title || key}</label>
                                                {input(key, f, settings, setSettings, !canEdit, 'tool-setting')}
                                                {(words(picked).fields?.[key]?.description || f.description) &&
                                                    <p className="tools-note">{words(picked).fields?.[key]?.description || f.description}</p>}
                                            </div>
                                        ))}
                                        {canEdit && (
                                            <button type="button" className="tools-link" onClick={saveSettings}>
                                                {t('Save settings')}
                                            </button>
                                        )}
                                        {settingsNote && <p className="tools-note" role="status">{settingsNote}</p>}
                                    </div>
                                )}
                            </div>
                        )}
                    </form>}
                    {openRuns.length > 0 && (
                        <ul className="tools-runs" aria-label={t('Recent runs')}>
                            {openRuns.map((r, i) => {
                                const live = !FINAL.has(r.status);
                                return (
                                    <li key={r.id} ref={r.id === first?.id ? openedRow : undefined}
                                        className={`tools-run-row is-${r.status}`}>
                                        <div className="tools-run-head">
                                            <span className="tools-run-title">{r.text?.title || titleOf(toolOf(r)!)}</span>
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
                                        {r.text && (
                                            <details open={i === 0} onClick={followLink}>
                                                <summary className="tools-note">{t('Result')}</summary>
                                                <TextResult answer={r.text} />
                                            </details>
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
                </div>, stage)}
        </nav>
    );
};

export default ToolsPanel;
