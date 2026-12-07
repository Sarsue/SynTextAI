import React, { useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { AnswerTrace as Trace } from './types';
import './AnswerTrace.css';
import { t, tp, useT } from '../i18n';

/**
 * How an answer was made, collapsed to one line under it.
 *
 * Trust comes from being able to look, not from being told. Every answer
 * already goes through documents chosen for it and a check of each citation
 * against its page; until this existed a reader saw none of that, so a
 * checked answer looked exactly like an unchecked one. Collapsed by default,
 * because most people want the answer and only some want the working.
 *
 * Built from the server's summary (api/agents/trace.py), which leaves out
 * models, costs and ids on purpose.
 */

const summaryLine = (trace: Trace): string => {
    let line: string;
    if (trace.checked && trace.path === 'multi') {
        line = t('Checked {claims} across {documents}', {
            claims: tp(trace.checked.claims, '{count} claim', '{count} claims'),
            documents: tp(trace.documents.length, '{count} document', '{count} documents'),
        });
    } else if (trace.checked) {
        line = tp(trace.checked.claims, 'Checked {count} claim', 'Checked {count} claims');
    } else if (trace.path === 'multi') {
        line = tp(trace.documents.length, 'Asked {count} document', 'Asked {count} documents');
    } else {
        line = t('Searched your documents');
    }
    if (trace.seconds != null) line += ` · ${trace.seconds.toFixed(1)}s`;
    return line;
};

const AnswerTrace: React.FC<{ trace: Trace }> = ({ trace }) => {
    useT();
    const [open, setOpen] = useState(false);
    const { documents, checked } = trace;
    const multi = trace.path === 'multi';

    return (
        <div className={`answer-trace ${open ? 'is-open' : ''}`}>
            <button
                type="button"
                className="answer-trace-toggle"
                aria-expanded={open}
                onClick={() => setOpen(o => !o)}
            >
                <ChevronRight className="answer-trace-chevron" aria-hidden="true" />
                <span>{summaryLine(trace)}</span>
            </button>

            {open && (
                <ol className="answer-trace-steps">
                    <li>
                        <div className="answer-trace-step">
                            {multi
                                ? tp(documents.length, 'Asked {count} document separately', 'Asked {count} documents separately')
                                : t('Searched your documents')}
                        </div>
                        <p className="answer-trace-note">
                            {multi
                                ? t('The question needed more than one document, so each was read on its own.')
                                : documents.length
                                    ? tp(documents.length, 'Read passages from {count} document.', 'Read passages from {count} documents.')
                                    : t('Read the passages that best matched the question.')}
                        </p>
                        {documents.length > 0 && (
                            <ul className="answer-trace-docs">
                                {documents.map((d, i) => (
                                    <li key={i} className={d.answered ? '' : 'is-quiet'}>
                                        {d.name}
                                        {multi && !d.answered && <span> · {t('had no answer')}</span>}
                                    </li>
                                ))}
                            </ul>
                        )}
                    </li>

                    {multi && (
                        <li>
                            <div className="answer-trace-step">{t('Combined their answers')}</div>
                            <p className="answer-trace-note">
                                {t('Each fact keeps the page it came from.')}
                            </p>
                        </li>
                    )}

                    {checked && (
                        <li>
                            <div className="answer-trace-step">{t('Checked each citation against its page')}</div>
                            <ul className="answer-trace-counts">
                                <li><span className="num">{checked.confirmed}</span> {t('confirmed')}</li>
                                {checked.moved > 0 && (
                                    <li><span className="num">{checked.moved}</span> {t('moved to the page that says it')}</li>
                                )}
                                {checked.unconfirmed > 0 && (
                                    <li className="is-caution">
                                        <span className="num">{checked.unconfirmed}</span> {t('could not be confirmed, marked in the answer')}
                                    </li>

                                )}
                            </ul>
                        </li>
                    )}
                </ol>
            )}
        </div>
    );
};

export default AnswerTrace;
