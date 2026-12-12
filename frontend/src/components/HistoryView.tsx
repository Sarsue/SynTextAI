/**
 * History: your own chats, searches and tool runs, newest first.
 *
 * Approved by Osas, 2026-12-12 ("chat history becomes tool history"). One list
 * for every tool, each row with its tool's icon and name; a row opens in the
 * tool that made it (openHistoryItem in ChatApp). The list can follow the open
 * tool, and New starts something new in it. Only your own work is here
 * (api/history.py); what colleagues ran is under each tool.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2, MessageSquare, PenLine, Plus, Search, Wrench, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { apiFetch } from '../api';
import { useToast } from '../contexts/ToastContext';
import { useUserContext } from '../UserContext';
import { useT } from '../i18n';
import ConfirmDialog from './ConfirmDialog';
import { ADDON_JOB_EVENT } from './ToolsPanel';
import './HistoryView.css';

export interface HistoryItem {
    kind: 'chat' | 'search' | 'run';
    id: string;
    /** 'chat', 'find', 'write' or '<addon>.<name>', as in ToolsPanel. */
    tool: string;
    tool_title: string | null;
    tool_titles: Record<string, string>;
    /** False when its plug-in is gone or it does not run on this device. */
    offered: boolean;
    title: string;
    words: string | null;
    status: 'waiting' | 'running' | 'done' | 'failed' | 'stopped';
    outputs: { kind: 'draft' | 'file'; id: number }[];
    at: string;
}

interface HistoryViewProps {
    workspaceId: number | null;
    /** The open tool. */
    tool: { key: string; title: string };
    /** Goes up when something was added or changed here. */
    refreshKey: number;
    /** The item on screen, as 'kind:id'. */
    selected: string | null;
    onOpen: (item: HistoryItem, toolTitle: string) => void;
    onNew: () => void;
    onDeleted: (item: HistoryItem) => void;
}

const PAGE = 50;
const MOST = 500;
const ICONS: Record<string, typeof Search> = { chat: MessageSquare, find: Search, write: PenLine };
const GOING = new Set(['waiting', 'running']);

const HistoryView: React.FC<HistoryViewProps> = ({
    workspaceId, tool, refreshKey, selected, onOpen, onNew, onDeleted,
}) => {
    const { darkMode } = useUserContext();
    const { t, language } = useT();
    const { addToast } = useToast();
    const [items, setItems] = useState<HistoryItem[]>([]);
    const [more, setMore] = useState(false);
    const [limit, setLimit] = useState(PAGE);
    const [loaded, setLoaded] = useState(false);
    const [onlyTool, setOnlyTool] = useState(false);
    const [pendingDelete, setPendingDelete] = useState<HistoryItem | null>(null);
    const asked = useRef(0);

    const filter = onlyTool ? tool.key : null;

    const load = useCallback(async () => {
        const turn = ++asked.current;
        if (workspaceId === null) { setItems([]); setMore(false); return; }
        const params = new URLSearchParams({ limit: String(limit), ...(filter ? { tool: filter } : {}) });
        const res = await apiFetch(`/api/v1/workspaces/${workspaceId}/history?${params}`).catch(() => null);
        const body = res?.ok ? await res.json().catch(() => null) : null;
        // A slower, older answer must not replace a newer one. A failed reload
        // keeps the list that is already there.
        if (turn !== asked.current || !body) return;
        setItems(body.items);
        setMore(body.more);
        setLoaded(true);
    }, [workspaceId, filter, limit]);

    useEffect(() => { void load(); }, [load, refreshKey]);

    // Another workspace's items never stay on screen while these load.
    useEffect(() => { setItems([]); setMore(false); setLoaded(false); setLimit(PAGE); }, [workspaceId, filter]);

    // A run that starts, ends or appears while this is open.
    useEffect(() => {
        const onUpdate = (event: Event) => {
            const { job_id, status } = (event as CustomEvent).detail as { job_id: string; status: HistoryItem['status'] };
            const known = items.find(i => i.id === job_id);
            if (known && known.status === status) return;
            if (GOING.has(status) && known) setItems(prev => prev.map(i => i.id === job_id ? { ...i, status } : i));
            else void load();
        };
        window.addEventListener(ADDON_JOB_EVENT, onUpdate);
        return () => window.removeEventListener(ADDON_JOB_EVENT, onUpdate);
    }, [items, load]);

    const toolName = (item: HistoryItem) => {
        const own: Record<string, string> = { chat: t('Chat'), find: t('Find'), write: t('Write') };
        return own[item.tool] || item.tool_titles[language] || item.tool_title || item.tool.split('.')[0];
    };

    const when = (at: string) => {
        const date = new Date(at);
        const now = new Date();
        const options: Intl.DateTimeFormatOptions = date.toDateString() === now.toDateString()
            ? { hour: 'numeric', minute: '2-digit' }
            : { month: 'short', day: 'numeric', ...(date.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }) };
        return new Intl.DateTimeFormat(language, options).format(date);
    };

    const newLabel = ({
        chat: t('New chat'), find: t('New search'), write: t('New document'), 'syntext.summarize': t('New summary'),
    } as Record<string, string>)[tool.key] || t('New');

    const remove = async (item: HistoryItem) => {
        setPendingDelete(null);
        const res = await apiFetch(`/api/v1/workspaces/${workspaceId}/history/${item.kind}/${item.id}`,
            { method: 'DELETE' }).catch(() => null);
        if (!res?.ok) {
            addToast(res?.status === 409 ? t('Stop it first, then delete it.') : t('Could not delete that.'), 'error');
            return;
        }
        setItems(prev => prev.filter(i => i.id !== item.id || i.kind !== item.kind));
        onDeleted(item);
    };

    const deleteNote = pendingDelete && {
        chat: t('The conversation and its answers will be removed. This cannot be undone.'),
        search: t('Only the search is removed. Your documents stay.'),
        run: t('Its result is removed for everyone in this workspace. Documents and files it made stay.'),
    }[pendingDelete.kind];

    return (
        <section className={`history-container ${darkMode ? 'dark-mode' : ''}`} aria-label={t('History')}>
            <Button onClick={onNew} className="w-full">
                <Plus className="size-4" /> {newLabel}
            </Button>

            <div className="history-filter" role="group" aria-label={t('History')}>
                <button type="button" aria-pressed={!onlyTool} onClick={() => setOnlyTool(false)}>{t('Everything')}</button>
                <button type="button" aria-pressed={onlyTool} onClick={() => setOnlyTool(true)}>{tool.title || t('Chat')}</button>
            </div>

            {loaded && !items.length && <p className="history-empty">{t('Nothing here yet.')}</p>}
            <ul className="history-list">
                {items.map(item => {
                    const Icon = ICONS[item.tool] || Wrench;
                    const key = `${item.kind}:${item.id}`;
                    return (
                        <li key={key} className={`history-item ${selected === key ? 'selected' : ''}`}>
                            <button type="button" className="history-open" aria-current={selected === key}
                                onClick={() => onOpen(item, toolName(item))}>
                                <Icon className="size-3.5 history-icon" />
                                <span className="history-words">
                                    <span className="history-title">{item.title || toolName(item)}</span>
                                    <span className="history-meta">
                                        {toolName(item)} · {when(item.at)}
                                        {item.status === 'failed' && <> · {t('Failed')}</>}
                                        {item.status === 'stopped' && <> · {t('Stopped')}</>}
                                    </span>
                                </span>
                                {GOING.has(item.status) && <Loader2 className="size-3.5 tools-spin" aria-label={t('Running')} />}
                            </button>
                            <Button variant="ghost" size="icon-sm" className="history-delete shrink-0"
                                onClick={() => setPendingDelete(item)} aria-label={t('Delete from history')}>
                                <X className="size-4" />
                            </Button>
                        </li>
                    );
                })}
            </ul>
            {more && limit < MOST && (
                <Button variant="ghost" size="sm" onClick={() => setLimit(n => n + PAGE)}>{t('Show more')}</Button>
            )}

            <ConfirmDialog
                open={pendingDelete !== null}
                title={pendingDelete?.kind === 'chat' ? t('Delete this conversation?') : t('Delete this from your history?')}
                description={deleteNote || ''}
                confirmLabel={t('Delete')}
                destructive
                onConfirm={() => { if (pendingDelete) void remove(pendingDelete); }}
                onCancel={() => setPendingDelete(null)}
            />
        </section>
    );
};

export default HistoryView;
