import React, { useState, useEffect, useRef } from 'react';
import { Download } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { apiFetch } from '../api';
import './FileViewerComponent.css';
import { UploadedFile, ProcessingStatus } from './types';
import { useUserContext } from '../UserContext';
import { useT } from '../i18n';
import { Button } from '@/components/ui/button';
import {
    Dialog,
    DialogContent,
    DialogHeader,
    DialogTitle,
    DialogDescription,
} from '@/components/ui/dialog';

interface FileViewerComponentProps {
    file: UploadedFile;
    /**
     * Location fragment to open the file at, e.g. "#page=36" from a citation or
     * "#t=12.5" for media. Chrome's built-in PDF viewer honours #page=N on the
     * iframe src, which is what makes a citation land on the cited page instead
     * of page 1.
     */
    fragment?: string;
    onClose: () => void;
    onError: (error: string) => void;
    darkMode: boolean;
}

// Past this many rows the browser struggles, so the sheet is shown as text.
const MOST_ROWS = 5000;

/** A sheet as api/ingestion/spreadsheet.py writes it: a title line, then one
 *  Markdown table. Split by hand, not drawn as Markdown, which would take the
 *  asterisks and underscores out of people's data. */
const SheetText: React.FC<{ text: string }> = ({ text }) => {
    const lines = text.split('\n');
    const start = lines.findIndex(line => line.startsWith('| '));
    const cells = (line: string) =>
        line.replace(/^\| /, '').replace(/ \|$/, '').split(' | ').map(c => c.replace(/\\\|/g, '|'));
    if (start < 0 || lines.length - start > MOST_ROWS) {
        return <pre className="extracted-page__text">{text}</pre>;
    }
    const [head, , ...rows] = lines.slice(start);
    return (
        <div className="extracted-page__text extracted-page__text--formatted">
            <h2>{lines.slice(0, start).join(' ').replace(/^#+ /, '').trim()}</h2>
            <table>
                <thead><tr>{cells(head).map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
                <tbody>
                    {rows.filter(row => row.startsWith('|')).map((row, i) => (
                        <tr key={i}>{cells(row).map((c, j) => <td key={j}>{c}</td>)}</tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
};

const FileViewerComponent: React.FC<FileViewerComponentProps> = ({ file, fragment = '', onClose, onError, darkMode }) => {
    const [fileType, setFileType] = useState<string>('unknown');
    const [pages, setPages] = useState<{ page_number: number | null; content: string }[] | null>(null);
    const [pagesError, setPagesError] = useState<string | null>(null);
    // The token is fetched here rather than passed down: ChatApp's
    // callApiWithToken is a closure over its own state and is not exported.
    const { user } = useUserContext();
    const { t } = useT();

    const pdfViewerRef = useRef<HTMLIFrameElement>(null);
    const videoPlayerRef = useRef<HTMLVideoElement>(null);

    const fileUrl = file.file_url;
    const pdfIframeSrc = fragment ? `${fileUrl}${fragment}` : fileUrl;

    const getFileType = (urlOrName: string): string | null => {
        // Strip any query/fragment first: "p15.pdf#page=36".split('.').pop()
        // is "pdf#page=36", which matches no known type and sends the viewer
        // down the "unsupported file type" path. Signed URLs carry a query
        // string too, for the same reason.
        const bare = urlOrName.split(/[?#]/)[0];
        const extension = bare.split('.').pop()?.toLowerCase();
        if (!extension) {
            return null;
        }

        if (extension === 'pdf') return 'pdf';
        if (['mp4', 'webm', 'ogg', 'mov'].includes(extension)) return 'video';
        if (['mp3', 'm4a', 'wav'].includes(extension)) return 'audio';
        if (['jpg', 'jpeg', 'png', 'gif', 'webp'].includes(extension)) return 'image';
        // No browser renders a .docx, so these are shown from the text we
        // extracted rather than from the original file. The uploader accepts
        // them, the processors handle them, and answers cite them, so falling
        // through to "unsupported" left a document searchable and unreadable at
        // the same time.
        if (['docx', 'doc', 'pptx', 'html', 'htm', 'eml', 'tif', 'tiff', 'txt', 'md', 'xlsx', 'csv'].includes(extension)) return 'extracted';

        return null;
    };

    const STATUS_MESSAGES: Record<ProcessingStatus, string> = {
        uploaded: t('File has been uploaded and is queued for processing.'),
        extracting: t('Extracting content from the file...'),
        embedding: t('Generating embeddings for semantic search...'),
        storing: t('Storing extracted content and metadata...'),
        processed: t('Processed successfully.'),
        failed: t('File processing failed. Please try again later.')
    };

    useEffect(() => {
        const urlToTest = fileUrl || file.file_name;
        const type = getFileType(urlToTest) || 'unknown';
        setFileType(type);

        if (type === 'unknown' && (fileUrl || file.file_name)) {
            onError(t('Unsupported file type or could not determine type for: {name}', { name: file.file_name }));
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [fileUrl, file.file_name]);

    // The page a citation points at, from the same fragment the PDF viewer uses.
    const citedPage = (() => {
        const m = /[#&]page=(\d+)/.exec(fragment || '');
        return m ? parseInt(m[1], 10) : null;
    })();

    useEffect(() => {
        if (fileType !== 'extracted') return;
        let cancelled = false;
        (async () => {
            try {
                if (!user) throw new Error('not signed in');
                const res = await apiFetch(`api/v1/files/${file.id}/content`, {
                    
                });
                if (!res.ok) throw new Error(`status ${res.status}`);
                const body = await res.json();
                if (!cancelled) setPages(body.pages || []);
            } catch (e) {
                if (!cancelled) setPagesError(t('Could not load the text of this document.'));
            }
        })();
        return () => { cancelled = true; };
    }, [fileType, file.id, user]);

    // Scroll the cited page into view once its text is on screen, which is what
    // #page=N does for a PDF and what a citation into a .docx needs to do too.
    useEffect(() => {
        if (!pages || !citedPage) return;
        const el = document.getElementById(`extracted-page-${citedPage}`);
        if (el) el.scrollIntoView({ block: 'start' });
    }, [pages, citedPage]);

    // The original file, saved under its own name. The link is minted for this
    // click, like the one the viewer opens with, so losing access stops it too.
    const download = async () => {
        try {
            const res = await apiFetch(`api/v1/files/${file.id}/access-url?download=true`);
            const url = res.ok ? (await res.json()).url : null;
            if (!url) throw new Error(`status ${res.status}`);
            const link = document.createElement('a');
            link.href = url;
            document.body.appendChild(link);
            link.click();
            link.remove();
        } catch {
            onError(t('Could not download {name}.', { name: file.file_name }));
        }
    };

    const renderFileContent = () => {
        if (!fileType) {
            return <div className="loading-indicator">{t('Loading file...')}</div>;
        }

        if (file.status !== 'processed') {
            const statusMessage = STATUS_MESSAGES[file.status] || t('File is being processed...');
            return <div className="processing-indicator">{statusMessage}</div>;
        }

        if (fileType === 'pdf') {
            return (
                <div className="pdf-container file-content-area">
                    {/* key forces a remount when only the fragment changes:
                        assigning a new hash to an existing iframe src does not
                        renavigate, so clicking citation 1 then citation 3 would
                        otherwise leave the viewer on the first page it opened. */}
                    <iframe
                        key={pdfIframeSrc}
                        ref={pdfViewerRef}
                        src={pdfIframeSrc}
                        className="pdf-viewer"
                        title={t('PDF viewer: {name}', { name: file.file_name })}
                    />
                </div>
            );
        } else if (fileType === 'video') {
            return (
                <div className="video-container file-content-area">
                    {/* #t=724 from a citation starts playback on the cited words. */}
                    <video
                        ref={videoPlayerRef}
                        src={pdfIframeSrc}
                        className="video-player"
                        controls
                    >
                        {t('Your browser cannot play this video.')}
                    </video>
                </div>
            );
        } else if (fileType === 'audio') {
            return (
                <div className="video-container file-content-area">
                    <audio src={pdfIframeSrc} className="video-player" controls />
                </div>
            );
        } else if (fileType === 'image') {
            return (
                <div className="image-container file-content-area">
                    <img src={fileUrl} alt={file.file_name} className="image-viewer" />
                </div>
            );
        } else if (fileType === 'extracted') {
            if (pagesError) {
                return <div className="error-message">{pagesError}</div>;
            }
            if (!pages) {
                return <div className="loading-indicator">{t('Loading document...')}</div>;
            }
            if (pages.length === 0) {
                return <div className="processing-indicator">{t('No text was extracted from this document.')}</div>;
            }
            const extension = file.file_name.split('.').pop()?.toLowerCase() || '';
            const isSlides = extension === 'pptx';
            // The reader writes these as Markdown: headings, lists and tables.
            // A .txt is shown as it was typed.
            const isSheet = ['xlsx', 'csv'].includes(extension);
            const isFormatted = ['docx', 'pptx', 'html', 'htm', 'eml', 'md'].includes(extension);
            return (
                <div className="extracted-container file-content-area">
                    {pages.map((p, i) => (
                        <section
                            key={p.page_number ?? i}
                            id={`extracted-page-${p.page_number ?? i + 1}`}
                            className={
                                citedPage && p.page_number === citedPage
                                    ? 'extracted-page extracted-page--cited'
                                    : 'extracted-page'
                            }
                        >
                            <div className="extracted-page__label">
                                {isSlides
                                    ? t('Slide {n}', { n: p.page_number ?? i + 1 })
                                    : t('Page {page}', { page: p.page_number ?? i + 1 })}
                            </div>
                            {isSheet ? (
                                <SheetText text={p.content} />
                            ) : isFormatted ? (
                                // No pictures: the text can come from an email, and
                                // loading one would tell its sender it was read.
                                <div className="extracted-page__text extracted-page__text--formatted">
                                    <ReactMarkdown remarkPlugins={[remarkGfm]} disallowedElements={['img']} skipHtml>
                                        {p.content}
                                    </ReactMarkdown>
                                </div>
                            ) : (
                                <pre className="extracted-page__text">{p.content}</pre>
                            )}
                        </section>
                    ))}
                </div>
            );
        } else {
            return <div className="error-message">{t('Unsupported file type: {type}', { type: fileType })}</div>;
        }
    };

    // shadcn Dialog rather than a hand-rolled fixed overlay: it brings the
    // focus trap, Escape-to-close, scroll lock and aria wiring the previous
    // markup had none of. The document surface itself is unchanged, so the
    // #page=N anchor behaves exactly as before.
    return (
        <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
            <DialogContent
                // A document needs the screen. tailwind-merge resolves these
                // against DialogContent's own defaults (sm:max-w-sm, p-4,
                // gap-4, grid), so the sizing here wins without !important.
                className={`file-viewer-dialog flex flex-col w-[96vw] max-w-[96vw] sm:max-w-[1800px] h-[92vh] p-0 gap-0 overflow-hidden ${darkMode ? 'dark-mode' : ''}`}
            >
                <DialogHeader className="px-4 py-2 border-b shrink-0 pr-12 flex-row items-center gap-3">
                    <DialogTitle className="truncate text-left min-w-0">{file.file_name}</DialogTitle>
                    <Button variant="outline" size="sm" className="shrink-0" onClick={download}>
                        <Download className="size-3.5" /> {t('Download')}
                    </Button>
                    <DialogDescription className="sr-only">
                        {t('Document preview for {name}', { name: file.file_name })}

                    </DialogDescription>
                </DialogHeader>

                <div className="file-viewer-main-layout">
                    <div className="document-view-container">
                        {renderFileContent()}
                    </div>
                </div>
            </DialogContent>
        </Dialog>
    );
};

export default FileViewerComponent;
