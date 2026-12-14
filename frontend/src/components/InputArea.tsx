/**
 * The input area: add a file or paste a link. Nothing else.
 *
 * Step 7 (Osas, 2026-12-12): "our app is just input area and send is now a tool
 * in the knowledge base section". The same box sits at the top of the Knowledge
 * Base and on the homepage, so what a visitor tries is what a customer uses.
 * Asking, finding and writing are tools (ToolsPanel.tsx, QuestionBox.tsx).
 */
import React, { useRef, useState } from 'react';
import { Paperclip } from 'lucide-react';
import { useToast } from '../contexts/ToastContext';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useT } from '../i18n';
import './InputArea.css';

/** Kept in step with api/ingestion SUPPORTED_EXTENSIONS: a type with no reader
 *  on the server would upload and then fail. Matched on the extension, because
 *  browsers disagree about the type of a .md file. */
export const SUPPORTED_EXTENSIONS = ['pdf', 'docx', 'pptx', 'txt', 'md', 'html', 'htm', 'eml', 'png', 'jpg', 'jpeg', 'webp', 'tif', 'tiff', 'xlsx', 'csv', 'mp3', 'm4a', 'wav', 'mp4', 'mov', 'webm'];

interface InputAreaProps {
    extensions?: string[];
    maxFiles?: number;
    disabled?: boolean;
    /** Files of a supported type, already checked. */
    onFiles: (files: File[]) => void;
    /** True when the link was taken, which clears the field. */
    onLink: (url: string) => Promise<boolean>;
}

const InputArea: React.FC<InputAreaProps> = ({
    extensions = SUPPORTED_EXTENSIONS, maxFiles = 10, disabled = false, onFiles, onLink,
}) => {
    const { addToast } = useToast();
    const { t, tp } = useT();
    const picker = useRef<HTMLInputElement>(null);
    const [url, setUrl] = useState('');
    const [adding, setAdding] = useState(false);
    const [over, setOver] = useState(false);

    const add = (selected: File[]) => {
        if (!selected.length || disabled) return;
        const good = selected.filter(f => extensions.includes(f.name.split('.').pop()?.toLowerCase() || ''));
        if (!good.length) {
            addToast(t('This file type is not supported. Upload documents, presentations, spreadsheets, images, web pages, emails, audio or video.'), 'error');
            return;
        }
        if (good.length < selected.length) {
            const skipped = selected.length - good.length;
            addToast(tp(skipped, '{count} file skipped. Its type is not supported.', '{count} files skipped. Their type is not supported.'), 'info');
        }
        if (good.length > maxFiles && maxFiles > 1) {
            addToast(tp(maxFiles, 'Adding the first {count} file. The maximum is 10.', 'Adding the first {count} files. The maximum is 10.'), 'warning');
        }
        onFiles(good.slice(0, maxFiles));
    };

    const addLink = async () => {
        const link = url.trim();
        if (!link || adding || disabled) return;
        setAdding(true);
        try {
            if (await onLink(link)) setUrl('');
        } finally {
            setAdding(false);
        }
    };

    return (
        <div
            className={`input-area${over ? ' is-over' : ''}`}
            onDragOver={e => { if (!disabled && e.dataTransfer?.types?.includes('Files')) { e.preventDefault(); setOver(true); } }}
            onDragLeave={() => setOver(false)}
            onDrop={e => {
                // Without this the browser opens a dropped recording and plays it.
                if (!e.dataTransfer?.files?.length) return;
                e.preventDefault();
                setOver(false);
                add(Array.from(e.dataTransfer.files));
            }}
        >
            <input
                ref={picker}
                type="file"
                hidden
                multiple={maxFiles > 1}
                accept={extensions.map(e => `.${e}`).join(',')}
                aria-label={t('File upload')}
                disabled={disabled}
                onChange={e => {
                    add(Array.from(e.target.files || []));
                    e.target.value = ''; // so the same file can be picked again
                }}
            />
            <Button type="button" variant="outline" className="input-attach" disabled={disabled}
                onClick={() => picker.current?.click()}>
                <Paperclip className="size-4" /> {maxFiles > 1 ? t('Add files') : t('Add a file')}
            </Button>
            <form className="link-row" onSubmit={e => { e.preventDefault(); void addLink(); }}>
                <Input type="url" value={url} onChange={e => setUrl(e.target.value)} disabled={disabled || adding}
                    placeholder={t('Paste a YouTube or web page link')} aria-label={t('Paste a YouTube or web page link')} />
                <Button type="submit" variant="outline" disabled={disabled || adding || !url.trim()}>
                    {adding ? t('Adding…') : t('Add')}
                </Button>
            </form>
        </div>
    );
};

export default InputArea;
