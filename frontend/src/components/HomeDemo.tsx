/**
 * The homepage demo: add a file or a link, see its summary (api/demo.py).
 *
 * Takes the place of the picture when an admin has turned it on; until then, and
 * whenever the server does not answer, `children` (the picture) is shown. The
 * input area is the app's own, and so is the result.
 */
import React, { useEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { apiFetch } from '../api';
import { N_, useT } from '../i18n';
import InputArea from './InputArea';
import TextResult, { TextAnswer } from './TextResult';
import './ToolsPanel.css';
import './HomeDemo.css';

interface DemoLink { id: string; kind: string; url: string; title: string; text?: string; passages: TextAnswer['passages']; note?: TextAnswer['note'] }
interface Demo { on: boolean; extensions: string[]; max_mb: Record<string, number>; youtube: boolean; links: DemoLink[] }
interface Result { status: 'waiting' | 'reading' | 'done' | 'failed'; name: string; result?: TextAnswer; error?: string }

// What the server can say (api/demo.py, api/routes/demo.py, api/ingestion/links.py), so it is translated too.
export const SERVER_WORDS = [
    N_('Syntext is busy right now. Try again in a few minutes.'),
    N_('That could not be read. Try another file.'),
    N_('That file is too large to read here.'),
    N_('That PDF is damaged or has a password.'),
    N_('No speech was found in that recording.'),
    N_('That spreadsheet has no rows to show.'),
    N_('That video is longer than an hour. Try a shorter one.'),
    N_('There are too few full sentences in that to summarize.'),
    N_('That kind of file cannot be read here.'),
    N_('That file is empty.'),
    N_('Videos cannot be read here.'),
    N_('Paste a full link that starts with http:// or https://'),
    N_('That YouTube link is not a single video'),
    N_('That link points inside a private network'),
    N_('That page is too large to read'),
    N_('That link is not a web page. Download the file and upload it instead.'),
    N_('No readable text was found on that page'),
    N_('That video could not be found, or it is private'),
    N_('Live streams cannot be added until they have ended'),
    N_('This summary is gone. Add the file again.'),
];

const HomeDemo: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    const { t, tp } = useT();
    const [demo, setDemo] = useState<Demo | null>(null);
    const [job, setJob] = useState<{ id: string | null; name: string; started: number } | null>(null);
    const [result, setResult] = useState<Result | null>(null);
    const [problem, setProblem] = useState<string | null>(null);
    const [elapsed, setElapsed] = useState(0);
    const gone = useRef(false);

    const load = () => apiFetch('/api/v1/demo').then(r => r.ok ? r.json() : null)
        .then(d => { if (!gone.current) setDemo(d?.on ? d : null); }).catch(() => undefined);
    useEffect(() => { gone.current = false; void load(); return () => { gone.current = true; }; }, []);

    const started = job?.started;
    useEffect(() => {
        if (!started) return;
        const tick = setInterval(() => setElapsed(Math.round((Date.now() - started) / 1000)), 1000);
        return () => clearInterval(tick);
    }, [started]);

    const id = job?.id;
    useEffect(() => {
        if (!id) return;
        const poll = setInterval(async () => {
            const res = await apiFetch(`/api/v1/demo/results/${id}`).catch(() => null);
            if (!res) return; // a dropped connection: the next poll asks again
            if (!res.ok) {
                if (res.status !== 404) return;
                setJob(null);
                setProblem(t('This summary is gone. Add the file again.'));
                return;
            }
            const found: Result = await res.json();
            setResult(found);
            if (found.status === 'done') { setJob(null); void load(); }
            if (found.status === 'failed') { setJob(null); setProblem(t(found.error || 'That could not be read. Try another file.')); }
        }, 2000);
        return () => clearInterval(poll);
    }, [id, t]);

    if (!demo) return <>{children}</>;

    const start = async (name: string, send: () => Promise<Response>): Promise<boolean> => {
        setProblem(null);
        setResult(null);
        setElapsed(0);
        setJob({ id: null, name, started: Date.now() });
        const res = await send().catch(() => null);
        const body = await res?.json().catch(() => null);
        if (res?.ok && body?.id) {
            setJob(prev => prev && { ...prev, id: body.id });
            return true;
        }
        setJob(null);
        const detail = body?.detail;
        setProblem(
            detail?.minutes
                ? detail.mine
                    ? tp(detail.minutes, 'You have reached the limit for now. Try again in {count} minute.', 'You have reached the limit for now. Try again in {count} minutes.')
                    : tp(detail.minutes, 'Others are trying this right now. Try again in {count} minute.', 'Others are trying this right now. Try again in {count} minutes.')
                : typeof detail === 'string' ? t(detail) : t('Could not reach the server. Please try again.'));
        return false;
    };

    const addFile = (file: File) => {
        const ext = file.name.split('.').pop()?.toLowerCase() || '';
        const kind = ['xlsx', 'csv'].includes(ext) ? 'spreadsheet' : ['mp3', 'm4a', 'wav'].includes(ext) ? 'recording'
            : ['mp4', 'mov', 'webm'].includes(ext) ? 'video' : 'document';
        if (file.size > demo.max_mb[kind] * 1024 * 1024) {
            setProblem(t('That file is too large. The limit here is {mb} MB.', { mb: demo.max_mb[kind] }));
            return;
        }
        void start(file.name, () => apiFetch('/api/v1/demo/file', {
            method: 'POST', body: file,
            headers: { 'X-File-Name': encodeURIComponent(file.name), 'Content-Type': 'application/octet-stream' },
        }));
    };

    return (
        <div className="home-demo">
            <InputArea extensions={demo.extensions} maxFiles={1} disabled={!!job}
                onFiles={([file]) => addFile(file)}
                onLink={url => start(url, () => apiFetch('/api/v1/demo/link', { method: 'POST', body: JSON.stringify({ url }) }))} />
            <p className="tools-note home-demo-note">
                {t('See what Syntext reads and how it sums it up. Your file is deleted as soon as it is read. No account needed.')}
            </p>

            <div aria-live="polite">
                {job && (
                    <p className="home-demo-status">
                        <Loader2 className="size-4 tools-spin" />
                        <span className="home-demo-name">{job.name}</span>
                        <span>{!job.id ? t('Uploading') : result?.status === 'reading' ? t('Reading') : t('Waiting')}, {elapsed}s</span>
                    </p>
                )}
                {job && elapsed > 15 && <p className="tools-note">{t('A long document or a recording can take a few minutes.')}</p>}
                {problem && <p className="tools-problem" role="alert">{problem}</p>}
                {result?.status === 'done' && result.result && (
                    <div className="home-demo-result">
                        <h3>{result.result.title}</h3>
                        <TextResult answer={result.result} passagesTitle={t('Key sentences')} />
                        <p className="home-demo-next">{t('In your own Syntext you can ask it questions, in any language.')}</p>
                    </div>
                )}
            </div>

            {demo.links.length > 0 && (
                <div className="home-demo-links">
                    <h3>{t('Links people tried')}</h3>
                    {demo.links.map(link => (
                        <details key={link.id}>
                            <summary>{link.title}</summary>
                            <TextResult answer={{ text: link.text, passages: link.passages, note: link.note }} passagesTitle={t('Key sentences')} />
                            <a href={link.url} target="_blank" rel="nofollow noopener noreferrer ugc">{t('Open the original')}</a>
                        </details>
                    ))}
                </div>
            )}
        </div>
    );
};

export default HomeDemo;
