import React, { useState } from 'react';
import { Link2, Paperclip, X } from 'lucide-react';

import { useUserContext } from '../UserContext';
import { useToast } from '../contexts/ToastContext';
import './InputArea.css';
import { Button, buttonVariants } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { Input } from '@/components/ui/input';
import { apiFetch } from '../api';
import { cn } from '@/lib/utils';
import { useT } from '../i18n';

export type ComposerMode = 'ask' | 'find' | 'write';

interface InputAreaProps {
    onSend: (message: string, files: File[]) => Promise<void>;
    /** Ticked in write mode to hand the conversation to the document.
     *  Lives here rather than in a sidebar because it refers to the
     *  conversation on screen, and a control describing something a person is
     *  looking at belongs next to it. */
    useConversation?: boolean;
    onUseConversationChange?: (value: boolean) => void;
    /** Whether there is a conversation to offer at all. */
    hasConversation?: boolean;
    /** Seconds the current write has been running. Writing a document takes
     *  meaningfully longer than answering, and a button that says how long it
     *  has been going is the difference between waiting and wondering. */
    elapsedSeconds?: number;
    /** The step Write is on ("Writing"), from its job. */
    writeStep?: string | null;
    /** Stop the document being written. Anything it saved is removed. */
    onStopWriting?: () => void;
    isSending: boolean;
    onContentAdded: () => Promise<void>;
    mode: ComposerMode;
    onModeChange: (mode: ComposerMode) => void;
    /** Where an imported document lands. Null means no workspace is chosen. */
    workspaceId: number | null;
}

const InputArea: React.FC<InputAreaProps> = ({
    onSend,
    useConversation = false,
    onUseConversationChange,
    hasConversation = false,
    elapsedSeconds = 0,
    writeStep = null,
    onStopWriting,
    isSending,
    onContentAdded,
    mode,
    onModeChange,
    workspaceId,
}) => {
    const [message, setMessage] = useState('');
    const [attachedFiles, setAttachedFiles] = useState<File[]>([]);
    const { darkMode, orgContext } = useUserContext();
    // Managing documents is an organization permission.
    //
    // Defaults to *not* allowed while the context loads. It defaulted to
    // allowed, to spare an owner a flicker, which meant a read-only member was
    // offered the attach control in that window, picked a file, and got a 403
    // — an action the product had shown them and then refused. An owner seeing
    // the control appear a moment late is the cheaper mistake.
    const canUpload = orgContext?.can_manage_documents ?? false;
    const { addToast } = useToast();
    const { t, tp } = useT();

    // Exactly what the processor factory can read (api/ingestion SUPPORTED_EXTENSIONS).
    //
    // Not application/msword. The legacy binary .doc format has no processor,
    // python-docx reads only .docx, so the factory maps 'doc' to None and a
    // .doc upload was accepted, stored, and never became searchable. Offering
    // a format we cannot read makes the failure the customer's to discover.
    //
    // Matched on extension as well as MIME type because browsers disagree about
    // markdown: Chrome reports text/markdown, some report text/plain and some
    // report an empty string, so a MIME check alone rejects a .md file the
    // backend handles perfectly well.
    const SUPPORTED_MIME = [
        'application/pdf',
        'text/plain',
        'text/markdown',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'text/csv',
    ];
    // Kept in step with api/ingestion SUPPORTED_EXTENSIONS: a type with no
    // reader on the server would upload and then fail.
    const SUPPORTED_EXT = ['pdf', 'docx', 'txt', 'md', 'xlsx', 'csv', 'mp3', 'm4a', 'wav', 'mp4', 'mov', 'webm'];

    const isFileSupported = (file: File): boolean => {
        if (SUPPORTED_MIME.includes(file.type)) return true;
        const ext = file.name.split('.').pop()?.toLowerCase();
        return !!ext && SUPPORTED_EXT.includes(ext);
    };

    const isFinding = mode === 'find';
    const isWriting = mode === 'write';
    // Both need words and neither takes an attachment: there is nothing to
    // search for, or to write from, in a file that is not in the workspace yet.
    const textOnly = isFinding || isWriting;

    const handleSendClick = () => {
        // Finding needs words. There is nothing to search for in an attachment,
        // and silently uploading it instead would be a different action from
        // the one the button offered.
        if (textOnly) {
            if (!message.trim()) {
                addToast(
                    isWriting ? t('Describe the document you want.') : t('Type what you want to find.'),
                    'info',
                );
                return;
            }
            if (isWriting) {
                // Cleared on submit, unlike a search: a document is a one-off
                // request, and leaving the description behind would suggest
                // pressing again does something different.
                const text = message;
                onSend(text, []).then(() => setMessage(''));
                return;
            }
            onSend(message, []).then(() => {
                // The query stays in the box on purpose, unlike a sent message:
                // searching is iterative, and the usual next move is to change
                // one word rather than start again.
            });
            return;
        }

        if (!message.trim() && attachedFiles.length === 0) {
            addToast(t('Please type a message or attach a file.'), 'info');
            return;
        }

        const filesToSend = attachedFiles.filter(isFileSupported);

        if (filesToSend.length !== attachedFiles.length && attachedFiles.length > 0) {
            addToast(t('Some files have unsupported types and will be skipped.'), 'warning');
        }

        if (filesToSend.length > 10) {
            addToast(t('Maximum of 10 files per upload.'), 'error');
            return;
        }

        if (message.trim() || filesToSend.length > 0) {
            onSend(message, filesToSend).then(() => {
                setMessage('');
                setAttachedFiles([]);
            });
        }
    };

    // A link added as a document (api/ingestion/links.py): a YouTube video is
    // transcribed like an uploaded recording, a web page is read as text.
    const [linkOpen, setLinkOpen] = useState(false);
    const [linkUrl, setLinkUrl] = useState('');
    const [addingLink, setAddingLink] = useState(false);

    const addLink = async () => {
        const url = linkUrl.trim();
        if (!url || addingLink) return;
        setAddingLink(true);
        try {
            const query = workspaceId != null ? `?workspace_id=${encodeURIComponent(workspaceId)}` : '';
            const res = await apiFetch(`api/v1/files/link${query}`, {
                method: 'POST',
                body: JSON.stringify({ url }),
            });
            const body = await res.json().catch(() => null);
            if (res.ok) {
                const name = body?.files?.[0]?.file_name ?? url;
                addToast(t('Added {name}.', { name }), 'success');
                setLinkUrl('');
                setLinkOpen(false);
                await onContentAdded();
            } else {
                addToast(typeof body?.detail === 'string' ? body.detail : t('Could not add the link.'), 'error');
            }
        } catch {
            addToast(t('Could not add the link.'), 'error');
        } finally {
            setAddingLink(false);
        }
    };

    const handleAttachment = (e: React.ChangeEvent<HTMLInputElement>) => {
        addFiles(Array.from(e.target.files || []));
        // Let the same file be picked again after it is removed.
        e.target.value = '';
    };

    // A file dropped on the message box attaches the way a picked one does.
    // Without this, the browser opened a dropped recording and played it.
    const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
        if (!e.dataTransfer?.files?.length || !canUpload || textOnly || isSending) return;
        e.preventDefault();
        addFiles(Array.from(e.dataTransfer.files));
    };

    const addFiles = (selected: File[]) => {
        if (selected.length === 0) return;

        const supported = selected.filter(isFileSupported);

        if (supported.length === 0) {
            addToast(t('Unsupported file type. Upload PDF, Word, Excel, CSV, text, Markdown, audio or video files.'), 'error');
        } else {
            if (selected.length > supported.length) {
                addToast(tp(selected.length - supported.length, '{count} file skipped. Its type is not supported.', '{count} files skipped. Their type is not supported.'), 'info');
            }
            setAttachedFiles(prev => {
                const combined = [...prev, ...supported];
                if (combined.length > 10) {
                    const space = 10 - prev.length;
                    addToast(tp(space, 'Adding the first {count} file. The maximum is 10.', 'Adding the first {count} files. The maximum is 10.'), 'warning');
                    return [...prev, ...supported.slice(0, space)];
                }
                return combined;
            });
        }
    };

    const handleRemoveFile = (fileToRemove: File) => {
        setAttachedFiles(prev => prev.filter(f => f !== fileToRemove));
    };

    const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            handleSendClick();
        }
    };

    return (
        <div
            className={`input-area ${darkMode ? 'dark-mode' : ''}`}
            onDragOver={e => { if (e.dataTransfer?.types?.includes('Files')) e.preventDefault(); }}
            onDrop={handleDrop}
        >
            {/* Three things the same box can do, named by what the person
                wants rather than by how it works: an answer, the page it is on,
                or a document. Writing used to have its own textarea and its own
                button in the sidebar, which was a second place to type for the
                same kind of act. A radiogroup rather than buttons, so a screen
                reader says which is selected. */}
            <div className="composer-modes" role="radiogroup" aria-label={t('What to do')}>
                <button
                    type="button"
                    role="radio"
                    aria-checked={mode === 'ask'}
                    className={cn('composer-mode', mode === 'ask' && 'is-active')}
                    onClick={() => onModeChange('ask')}
                >
                    {t('Ask')}
                </button>
                <button
                    type="button"
                    role="radio"
                    aria-checked={isFinding}
                    className={cn('composer-mode', isFinding && 'is-active')}
                    onClick={() => onModeChange('find')}
                >
                    {t('Find')}
                </button>
                {/* Writing a document into a workspace is adding to it, and the
                    server holds it to the same capability as an upload. Staff
                    would see the mode, type a request and get a 403. */}
                {canUpload && (
                    <button
                        type="button"
                        role="radio"
                        aria-checked={isWriting}
                        className={cn('composer-mode', isWriting && 'is-active')}
                        onClick={() => onModeChange('write')}
                    >
                        {t('Write')}
                    </button>
                )}
            </div>
            <Textarea
                className="composer-input"
                placeholder={
                    isWriting
                        ? t('An onboarding checklist for a new hygienist, from our policies...')
                        : isFinding
                            ? t('Find a passage in your documents...')
                            : t('Ask a question about your documents...')
                }
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                onKeyDown={handleKeyDown}
                disabled={isSending}
                aria-label={
                    isWriting ? t('Describe the document') : isFinding ? t('Search input') : t('Message input')
                }
            />
            {isWriting && (
                <div className="composer-write-note">
                    {hasConversation && (
                        <label className="composer-use-conversation">
                            <input
                                type="checkbox"
                                checked={useConversation}
                                onChange={(e) => onUseConversationChange?.(e.target.checked)}
                                disabled={isSending}
                            />
                            {t('Use this conversation too')}
                        </label>
                    )}
                    <span>
                        {useConversation && hasConversation
                            ? t("Written from this workspace's documents and the conversation above.")
                            : t("Written from this workspace's documents only.")}
                        {' '}{t('It answers no questions until you add it to the knowledge base.')}
                    </span>
                </div>
            )}
            {attachedFiles.length > 0 && (
                <div className="attached-files">
                    {attachedFiles.map((file, index) => (
                        <div key={index} className="attached-file">
                            <span>{file.name}</span>
                            <Button variant="ghost" size="icon-sm" onClick={() => handleRemoveFile(file)} aria-label={t('Remove file')}>
                                <X className="size-3.5" />
                            </Button>
                        </div>
                    ))}
                </div>
            )}
            {linkOpen && canUpload && !textOnly && (
                <div className="link-row">
                    <Input
                        type="url"
                        autoFocus
                        value={linkUrl}
                        onChange={e => setLinkUrl(e.target.value)}
                        onKeyDown={e => {
                            if (e.key === 'Enter') { e.preventDefault(); void addLink(); }
                            if (e.key === 'Escape') setLinkOpen(false);
                        }}
                        placeholder={t('Paste a YouTube or web page link')}
                        aria-label={t('Paste a YouTube or web page link')}
                        disabled={addingLink}
                    />
                    <Button onClick={() => void addLink()} disabled={addingLink || !linkUrl.trim()}>
                        {addingLink ? t('Adding…') : t('Add')}
                    </Button>
                    <Button variant="ghost" size="icon" onClick={() => setLinkOpen(false)} aria-label={t('Cancel')}>
                        <X className="size-4" />
                    </Button>
                </div>
            )}
            <div className="input-controls">
                <div className="left-controls">
                    {/* Uploading is owner-only on the backend, so staff would
                        attach a file, hit send and get a 403. Hide the control
                        rather than offer an action that cannot succeed. */}
                    {canUpload && (
                        <>
                            <label
                                htmlFor="file-upload"
                                title={t('Attach files (documents, spreadsheets, audio, video)')}
                                className={cn(buttonVariants({ variant: 'ghost', size: 'icon' }), 'cursor-pointer')}
                            >
                                <Paperclip className="size-4" />
                            </label>
                            {!textOnly && (
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    title={t('Add a link (YouTube or web page)')}
                                    aria-label={t('Add a link (YouTube or web page)')}
                                    onClick={() => setLinkOpen(open => !open)}
                                    disabled={isSending}
                                >
                                    <Link2 className="size-4" />
                                </Button>
                            )}
                            <input
                                id="file-upload"
                                type="file"
                                multiple
                                accept=".pdf,.docx,.txt,.md,.xlsx,.csv,.mp3,.m4a,.wav,.mp4,.mov,.webm,audio/*,video/*"
                                onChange={handleAttachment}
                                disabled={isSending}
                                aria-label={t('File upload')}
                                style={{ display: 'none' }}
                            />
                        </>
                    )}
                </div>
                {isWriting && isSending && onStopWriting && (
                    <span className="composer-write-status">
                        {writeStep && <span className="composer-write-step">{t(writeStep)}</span>}
                        <Button type="button" variant="outline" size="sm" onClick={onStopWriting}>
                            {t('Stop')}
                        </Button>
                    </span>
                )}
                <Button
                    onClick={handleSendClick}
                    disabled={
                        isSending ||
                        (textOnly
                            ? !message.trim()
                            : !message.trim() && attachedFiles.length === 0)
                    }
                    aria-label={
                        isWriting ? t('Write the document')
                            : isFinding ? t('Search documents') : t('Send message')
                    }
                    className="send-button"
                >
                    {isWriting
                        // Writing takes tens of seconds, so the button says how
                        // long it has been going rather than sitting on a word.
                        ? isSending ? t('Writing, {seconds}s', { seconds: elapsedSeconds }) : t('Write it')
                        : isFinding
                            ? isSending ? t('Searching...') : t('Find')
                            : isSending ? t('Sending...') : t('Send')}

                </Button>
            </div>
        </div>
    );
};

export default InputArea;
