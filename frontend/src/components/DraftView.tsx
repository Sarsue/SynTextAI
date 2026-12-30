/**
 * A document SyntextAI wrote, open for a person to edit and then approve.
 *
 * Two things about this screen are load-bearing rather than decorative.
 *
 * It says a machine wrote it, at the top, every time, and it keeps saying so
 * after the text has been edited. A document that looks like it came from the
 * business is the failure mode: somebody prints it, hands it to staff, and the
 * one wrong figure in it is now policy.
 *
 * And "Add to knowledge base" is a separate, deliberate action rather than
 * something that happens on save. Until it is pressed this document cannot
 * answer a single question, which is enforced in the database rather than here:
 * drafts live in their own table and retrieval never joins it. See
 * api/routes/drafts.py.
 */
import React, { useState, useEffect, useCallback } from 'react';
import { apiFetch } from '../api';
import { ADDON_JOB_EVENT } from './ToolsPanel';
import ReactMarkdown, { defaultUrlTransform } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Sparkles, Save, Library, Trash2, X, Loader2, FileText, Download, Clapperboard } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useUserContext } from '../UserContext';
import { useToast } from '../contexts/ToastContext';
import ConfirmDialog from './ConfirmDialog';
import './DraftView.css';
import { useT } from '../i18n';


/** The name the server chose, or a usable fallback.
 *
 * The header is already stripped to safe characters server-side; this only has
 * to read it, and fall back when a proxy drops the header entirely. */
function filenameFrom(disposition: string | null, title: string, extension: string): string {
    const match = disposition?.match(/filename="([^"]+)"/);
    if (match) return match[1];
    const cleaned = (title || 'document').replace(/[^\w\s.-]/g, '').trim() || 'document';
    return `${cleaned}.${extension}`;
}

interface DraftSource {
    segment: number;
    file_id: number | null;
    file_name: string | null;
    page_number: number | null;
}

interface Draft {
    id: number;
    workspace_id: number;
    title: string;
    prompt: string;
    content: string;
    sources: DraftSource[];
    status: 'draft' | 'ingested';
    ingested_file_id: number | null;
    /** Addresses of the draft's own pictures, videos and downloads, by "kind:name" (api/services/draft_files.py). */
    files?: Record<string, string>;
    /** Made from the person's own Word template: Word downloads that, filled in. */
    template?: boolean;
    created_at: string | null;
}

interface DraftViewProps {
    draftId: number;
    onClose: () => void;
    /** So the document list refreshes once a draft becomes a real document. */
    onIngested?: () => void;
    onDeleted?: () => void;
}

const DraftView: React.FC<DraftViewProps> = ({ draftId, onClose, onIngested, onDeleted }) => {
    const { user } = useUserContext();
    const { addToast } = useToast();
    const { t, tp } = useT();

    const [draft, setDraft] = useState<Draft | null>(null);
    const [title, setTitle] = useState('');
    const [content, setContent] = useState('');
    const [mode, setMode] = useState<'edit' | 'preview'>('preview');
    const [loading, setLoading] = useState(true);
    const [saving, setSaving] = useState(false);
    const [ingesting, setIngesting] = useState(false);
    const [confirmIngest, setConfirmIngest] = useState(false);
    const [confirmDelete, setConfirmDelete] = useState(false);
    const [exporting, setExporting] = useState<'docx' | 'pdf' | null>(null);

    // What the server last agreed the document says. Comparing against this is
    // how the Save button knows whether there is anything to save, so an
    // untouched draft cannot be "saved" into an identical revision.
    const [saved, setSaved] = useState({ title: '', content: '' });
    // A draft made by Translate a video can be made again from its corrected lines.
    const [remaking, setRemaking] = useState<{ id: string; share: number } | null>(null);
    const dirty = title !== saved.title || content !== saved.content;

    // Escape closes the document. The X is in the corner and a toast can sit on
    // top of it, which is how this was found: there was a moment with no
    // reachable way back to the chat.
    useEffect(() => {
        const onKey = (e: KeyboardEvent) => {
            if (e.key !== 'Escape') return;
            // Not while a confirmation is up: Escape belongs to the dialog then.
            if (confirmIngest || confirmDelete) return;
            const el = document.activeElement as HTMLElement | null;
            // Not while editing, or Escape would throw away what they typed
            // with no warning.
            if (el && (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT')) {
                el.blur();
                return;
            }
            onClose();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [onClose, confirmIngest, confirmDelete]);

    const authFetch = useCallback(async (url: string, init: RequestInit = {}) => {
        return fetch(url, {
            ...init,
            headers: {
                'Content-Type': 'application/json',
                ...(init.headers || {}),
            },
        });
    }, [user]);

    useEffect(() => {
        let cancelled = false;
        (async () => {
            if (!user) return;
            setLoading(true);
            try {
                const res = await authFetch(`/api/v1/drafts/${draftId}`);
                if (!res.ok) throw new Error(String(res.status));
                const data: Draft = await res.json();
                if (cancelled) return;
                setDraft(data);
                setTitle(data.title);
                setContent(data.content);
                setSaved({ title: data.title, content: data.content });
            } catch {
                if (!cancelled) addToast(t('Could not open that document'), 'error');
            } finally {
                if (!cancelled) setLoading(false);
            }
        })();
        return () => { cancelled = true; };
    }, [draftId, user, authFetch, addToast]);

    const handleSave = async () => {
        if (!dirty) return;
        setSaving(true);
        try {
            const res = await authFetch(`/api/v1/drafts/${draftId}`, {
                method: 'PATCH',
                body: JSON.stringify({ title, content }),
            });
            if (!res.ok) {
                const data = await res.json();
                addToast(data.detail || t('Could not save'), 'error');
                return;
            }
            setSaved({ title, content });
            addToast(t('Saved'), 'success');
        } catch {
            addToast(t('Could not save'), 'error');
        } finally {
            setSaving(false);
        }
    };

    const remakes = Boolean(draft?.files?.['file:subtitles.srt']);

    const handleRemake = async () => {
        if (!draft) return;
        setRemaking({ id: '', share: 0 });
        try {
            if (dirty) {
                const saveRes = await authFetch(`/api/v1/drafts/${draftId}`, {
                    method: 'PATCH', body: JSON.stringify({ title, content }),
                });
                if (!saveRes.ok) throw new Error(t('Could not save'));
                setSaved({ title, content });
            }
            const res = await authFetch(`/api/v1/workspaces/${draft.workspace_id}/tools/syntext/translate_video_again/runs`, {
                method: 'POST', body: JSON.stringify({ draft: draft.id }),
            });
            const body = await res.json();
            if (!res.ok) throw new Error(typeof body.detail === 'string' ? body.detail : t('Could not start the tool.'));
            setRemaking({ id: body.job_id, share: 0 });
        } catch (e) {
            setRemaking(null);
            addToast((e as Error).message || t('Could not start the tool.'), 'error');
        }
    };

    // Told as it goes, and asked for now and then in case a message was missed.
    const remakingId = remaking?.id;
    useEffect(() => {
        if (!remakingId) return;
        let over = false;
        const look = async () => {
            const res = await authFetch(`/api/v1/addon-jobs/${remakingId}`).catch(() => null);
            if (!res?.ok || over) return;
            const run = await res.json();
            if (over) return;
            if (run.status === 'waiting' || run.status === 'running') {
                setRemaking({ id: remakingId, share: run.progress?.done ?? 0 });
                return;
            }
            over = true;
            setRemaking(null);
            if (run.status !== 'done') {
                addToast(run.error || t('Stopped'), 'error');
                return;
            }
            const fresh = await authFetch(`/api/v1/drafts/${draftId}`).catch(() => null);
            if (!fresh?.ok) return;
            const data: Draft = await fresh.json();
            setDraft(data);
            setContent(data.content);
            setSaved(s => ({ ...s, content: data.content }));
            setMode('preview');
            addToast(t('The video is ready'), 'success');
        };
        const told = (e: Event) => { if ((e as CustomEvent).detail?.job_id === remakingId) void look(); };
        window.addEventListener(ADDON_JOB_EVENT, told);
        const timer = setInterval(look, 5000);
        return () => { over = true; clearInterval(timer); window.removeEventListener(ADDON_JOB_EVENT, told); };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [remakingId, draftId]);

    const handleExport = async (format: 'docx' | 'pdf') => {
        setExporting(format);
        try {
            // Save first. Downloading the server's copy while the person is
            // looking at an edited one hands them a file that does not match
            // what is on their screen.
            if (dirty) {
                const saveRes = await authFetch(`/api/v1/drafts/${draftId}`, {
                    method: 'PATCH',
                    body: JSON.stringify({ title, content }),
                });
                if (!saveRes.ok) {
                    addToast(t('Could not save your edits, so nothing was downloaded'), 'error');
                    return;
                }
                setSaved({ title, content });
            }

            const res = await authFetch(`/api/v1/drafts/${draftId}/export?format=${format}`);
            if (!res.ok) {
                addToast(format === 'pdf' ? t('Could not build the PDF') : t('Could not build the Word document'), 'error');
                return;
            }
            // The endpoint needs the auth header, so this cannot be a plain
            // link: fetch it, then hand the bytes to the browser.
            const blob = await res.blob();
            const url = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = filenameFrom(res.headers.get('content-disposition'), title, format);
            document.body.appendChild(link);
            link.click();
            link.remove();
            // Revoked on the next tick rather than immediately: Safari has not
            // started reading the blob by the time click() returns.
            setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch {
            addToast(format === 'pdf' ? t('Could not build the PDF') : t('Could not build the Word document'), 'error');
        } finally {
            setExporting(null);
        }
    };

    const handleIngest = async () => {
        setConfirmIngest(false);
        setIngesting(true);
        try {
            // Save first. Approving the version on the server while the person
            // is looking at an edited one would put a document they never read
            // into the knowledge base.
            if (dirty) {
                const saveRes = await authFetch(`/api/v1/drafts/${draftId}`, {
                    method: 'PATCH',
                    body: JSON.stringify({ title, content }),
                });
                if (!saveRes.ok) {
                    addToast(t('Could not save your edits, so nothing was added'), 'error');
                    return;
                }
                setSaved({ title, content });
            }

            const res = await authFetch(`/api/v1/drafts/${draftId}/ingest`, { method: 'POST' });
            const data = await res.json();
            if (!res.ok) {
                addToast(data.detail || t('Could not add it to the knowledge base'), 'error');
                return;
            }
            addToast(t('Added to the knowledge base. It can answer questions once processed.'), 'success');
            setDraft(d => (d ? { ...d, status: 'ingested', ingested_file_id: data.file_id } : d));
            onIngested?.();
        } catch {
            addToast(t('Could not add it to the knowledge base'), 'error');
        } finally {
            setIngesting(false);
        }
    };

    const handleDelete = async () => {
        setConfirmDelete(false);
        try {
            const res = await authFetch(`/api/v1/drafts/${draftId}`, { method: 'DELETE' });
            if (!res.ok) {
                addToast(t('Could not delete it'), 'error');
                return;
            }
            addToast(t('Deleted'), 'success');
            onDeleted?.();
            onClose();
        } catch {
            addToast(t('Could not delete it'), 'error');
        }
    };

    if (loading) {
        return (
            <div className="draft-view draft-view-loading">
                <Loader2 className="size-5 animate-spin" />
                <span>{t('Opening the document')}</span>
            </div>
        );
    }
    if (!draft) {
        return (
            <div className="draft-view draft-view-loading">
                <span>{t('That document could not be opened.')}</span>
                <Button variant="ghost" onClick={onClose}>{t('Close')}</Button>
            </div>
        );
    }

    // "In the knowledge base" is both fields, matching the server's check in
    // routes/drafts.py. Deleting the approved document nulls ingested_file_id
    // through ON DELETE SET NULL while status stays 'ingested', and the server
    // will happily approve it again; reading status alone would hide the button
    // that does so and strand the draft.
    const inKnowledgeBase = draft.status === 'ingested' && draft.ingested_file_id !== null;

    // One name per document rather than one per retrieved page, because a
    // twelve-page manual contributing eight passages is one source to a reader.
    const sourceNames = Array.from(
        new Set((draft.sources || []).map(s => s.file_name).filter(Boolean) as string[])
    );

    return (
        <div className="draft-view">
            <header className="draft-header">
                <input
                    className="draft-title-input"
                    value={title}
                    onChange={e => setTitle(e.target.value)}
                    aria-label={t('Document title')}
                    placeholder={t('Untitled document')}
                />
                <Button variant="ghost" size="icon-sm" onClick={onClose} title={t('Close')}>
                    <X className="size-4" />
                </Button>
            </header>

            {/* Stated every time, and it stays after editing. A document that
                looks like the business wrote it is the dangerous one. */}
            <div className="draft-provenance">
                <Sparkles className="size-3.5" />
                <span>
                    {t("Written by SyntextAI from this workspace's documents. Check it before anyone relies on it.")}
                </span>
            </div>

            {/* What was asked for. Somebody reviewing a document a colleague
                generated cannot judge it without knowing the request it
                answers, and the draft has carried this since it was written. */}
            {draft.prompt && (
                <details className="draft-request">
                    <summary>{t('What this was asked for')}</summary>
                    <p>{draft.prompt}</p>
                </details>
            )}

            {inKnowledgeBase ? (
                <div className="draft-ingested-note">
                    <Library className="size-3.5" />
                    {t('In the knowledge base. This document can answer questions.')}
                </div>
            ) : (
                <div className="draft-not-ingested-note">
                    {t('Not in the knowledge base yet, so it does not answer any questions.')}
                </div>
            )}

            <div className="draft-toolbar">
                <div className="draft-mode-toggle" role="group" aria-label={t('Edit or preview')}>
                    <button
                        type="button"
                        className={mode === 'preview' ? 'active' : ''}
                        onClick={() => setMode('preview')}
                    >
                        {t('Read')}
                    </button>
                    <button
                        type="button"
                        className={mode === 'edit' ? 'active' : ''}
                        onClick={() => setMode('edit')}
                    >
                        {t('Edit')}
                    </button>
                </div>

                <div className="draft-actions">
                    <Button variant="ghost" size="sm" onClick={handleSave} disabled={!dirty || saving}>
                        {saving ? <Loader2 className="size-3.5 animate-spin" /> : <Save className="size-3.5" />}
                        {dirty ? t('Save') : t('Saved')}
                    </Button>
                    <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleExport('docx')}
                        disabled={exporting !== null}
                        title={draft.template ? t('Your template, filled in as this page reads') : t('Download as a Word document')}
                    >
                        {exporting === 'docx'
                            ? <Loader2 className="size-3.5 animate-spin" />
                            : <Download className="size-3.5" />}
                        Word
                    </Button>
                    {!draft.template && <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleExport('pdf')}
                        disabled={exporting !== null}
                        title={t('Download as a PDF')}
                    >
                        {exporting === 'pdf'
                            ? <Loader2 className="size-3.5 animate-spin" />
                            : <Download className="size-3.5" />}
                        PDF
                    </Button>}
                    {remakes && (
                        <Button variant="ghost" size="sm" onClick={handleRemake} disabled={remaking !== null}
                            title={t('With the lines and voices as they are here')}>
                            {remaking ? <Loader2 className="size-3.5 animate-spin" /> : <Clapperboard className="size-3.5" />}
                            {remaking ? t('Making the video {share}%', { share: remaking.share }) : t('Make the video again')}
                        </Button>
                    )}
                    {!inKnowledgeBase && (
                        <Button size="sm" onClick={() => setConfirmIngest(true)} disabled={ingesting}>
                            {ingesting ? <Loader2 className="size-3.5 animate-spin" /> : <Library className="size-3.5" />}
                            {t('Add to knowledge base')}
                        </Button>
                    )}
                    <Button variant="ghost" size="icon-sm" onClick={() => setConfirmDelete(true)} title={t('Delete document')}>
                        <Trash2 className="size-3.5" />
                    </Button>
                </div>
            </div>

            <div className="draft-body">
                {mode === 'edit' ? (
                    <textarea
                        className="draft-editor"
                        value={content}
                        onChange={e => setContent(e.target.value)}
                        spellCheck
                        disabled={remaking !== null}
                        aria-label={t('Document text')}
                    />
                ) : (
                    <article className="draft-rendered">
                        <ReactMarkdown
                            remarkPlugins={[remarkGfm]}
                            urlTransform={url => /^(picture|video|audio|file):/.test(url) ? url : defaultUrlTransform(url)}
                            components={{
                                img: ({ src = '', alt }) => {
                                    const at = draft.files?.[src as string];
                                    if (!at) return <img src={/^(picture|video|audio):/.test(src as string) ? undefined : src} alt={alt} />;
                                    if ((src as string).startsWith('video:')) return <video src={at} controls playsInline preload="metadata" aria-label={alt} />;
                                    if ((src as string).startsWith('audio:')) return <audio src={at} controls preload="metadata" aria-label={alt} />;
                                    return <img src={at} alt={alt} />;
                                },
                                a: ({ href = '', children }) => href.startsWith('file:')
                                    ? <a className="draft-file" href={draft.files?.[href]} download><Download className="size-3.5" />{children}</a>
                                    : <a href={href}>{children}</a>,
                            }}
                        >{content}</ReactMarkdown>
                    </article>
                )}
            </div>

            {sourceNames.length > 0 && (
                <footer className="draft-sources">
                    <div className="draft-sources-label">
                        {tp(sourceNames.length, 'Written from {count} document', 'Written from {count} documents')}

                    </div>
                    <ul>
                        {sourceNames.map(name => (
                            <li key={name}><FileText className="size-3" /> {name}</li>
                        ))}
                    </ul>
                </footer>
            )}

            <ConfirmDialog
                open={confirmIngest}
                title={t('Add this to the knowledge base?')}
                description={
                    t("Once added, this document answers your team's questions and gets cited like any other. Read it first: anything wrong in it becomes an answer.")
                }
                confirmLabel={t('Add it')}
                cancelLabel={t('Not yet')}
                onConfirm={handleIngest}
                onCancel={() => setConfirmIngest(false)}
            />
            <ConfirmDialog
                open={confirmDelete}
                title={t('Delete this document?')}
                description={
                    inKnowledgeBase
                        ? t('The copy already in your knowledge base stays. This removes the draft only.')
                        : t('This cannot be undone.')
                }
                confirmLabel={t('Delete')}
                cancelLabel={t('Keep it')}
                destructive
                onConfirm={handleDelete}
                onCancel={() => setConfirmDelete(false)}
            />
        </div>
    );
};

export default DraftView;
