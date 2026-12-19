/**
 * What a tool that answers with text shows: the text, and where each part came
 * from (api/addon/results.py save_text). Used by the Tools in a workspace and by
 * the homepage, so a visitor sees the same result a customer does.
 */
import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { useT } from '../i18n';
import './TextResult.css';

export interface TextPassage { text: string; place?: string | null; file_id?: number; page?: number | null }
export interface TextTable { name: string; headers: string[]; rows: string[][]; row_count: number; columns?: number }
export interface TextAnswer {
    title?: string;
    text?: string;
    passages?: TextPassage[];
    sources?: { file_id: number; file_name: string; page: number | null; place?: string | null }[];
    tables?: TextTable[];
    note?: { unit: 'pages' | 'minutes'; read: number; of: number } | null;
}

/** passagesTitle: a heading between the text and its passages, when there are both. */
const TextResult: React.FC<{ answer: TextAnswer; passagesTitle?: string }> = ({ answer, passagesTitle }) => {
    const { t, tp } = useT();

    // The server says "page 3", "slide 4", "sheet 2" or "at 12:00" (api/ingestion place_label).
    const placeWords = (place: string) => {
        const [, kind, at] = place.match(/^(page|slide|sheet|at) (.+)$/) || [];
        if (kind === 'page') return t('Page {n}', { n: at });
        if (kind === 'slide') return t('Slide {n}', { n: at });
        if (kind === 'sheet') return t('Sheet {n}', { n: at });
        return at || place;
    };
    const where = (p: { place?: string | null; file_id?: number; page?: number | null }, fallback = '') => {
        const words = p.place ? placeWords(p.place) : fallback;
        if (!words) return null;
        return p.file_id
            ? <a className="text-place" href={`/#/doc/${p.file_id}${p.page ? `/${p.page}` : ''}`} target="_blank" rel="noreferrer">{words}</a>
            : <span className="text-place">{words}</span>;
    };

    return (
        <div className="text-result">
            {answer.text && <div className="text-body"><ReactMarkdown remarkPlugins={[remarkGfm]}>{answer.text}</ReactMarkdown></div>}
            {passagesTitle && answer.text && !!answer.passages?.length && <h4 className="text-passages-title">{passagesTitle}</h4>}
            {!!answer.passages?.length && (
                <ul className="text-passages">
                    {answer.passages.map((p, i) => <li key={i}><p dir="auto">{p.text}</p>{where(p, p.file_id ? t('Open') : '')}</li>)}
                </ul>
            )}
            {answer.tables?.map((table, i) => (
                <div key={i} className="text-table">
                    <p className="text-table-name">
                        <strong>{table.name}</strong>{' '}
                        {tp(table.row_count, '{count} row', '{count} rows')}, {tp(table.columns ?? table.headers.length, '{count} column', '{count} columns')}
                    </p>
                    <div className="text-table-scroll" tabIndex={0}>
                        <table>
                            <thead><tr>{table.headers.map((h, n) => <th key={n}>{h}</th>)}</tr></thead>
                            <tbody>{table.rows.map((row, r) => <tr key={r}>{row.map((c, n) => <td key={n}>{c}</td>)}</tr>)}</tbody>
                        </table>
                    </div>
                </div>
            ))}
            {!answer.text && !!answer.sources?.length && (
                <ul className="text-sources">{answer.sources.map((s, i) => <li key={i}>{where(s, s.file_name)}</li>)}</ul>
            )}
            {answer.note && (
                <p className="tools-note">
                    {answer.note.unit === 'pages'
                        ? t('From the first {read} of {of} pages.', { read: answer.note.read, of: answer.note.of })
                        : t('From the first {read} of {of} minutes.', { read: answer.note.read, of: answer.note.of })}
                </p>
            )}
        </div>
    );
};

export default TextResult;
