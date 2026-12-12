/**
 * The developer guide, at /docs, in the interface's language.
 *
 * Approved by Osas, 2026-12-12. The text is docs/DEVELOPERS.md, the file GitHub
 * shows, served by the install itself (api/guide.py), so each install shows the
 * guide for its own version and needs no internet to do it. A paragraph with no
 * translation yet arrives in English, and the page says so.
 */
import React, { useEffect, useMemo, useState } from 'react';
import { Link, useLocation, useParams } from 'react-router-dom';
import { Helmet } from 'react-helmet';
import ReactMarkdown, { Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { useUserContext } from './UserContext';
import { LANGUAGES, setInterfaceLanguage, useT } from './i18n';
import './Home.css';
import './Docs.css';

interface Section { id: string; level: number; title: string; body: string }
interface Guide { language: string; untranslated: number; sections: Section[] }

const REPO_FILES = 'https://github.com/Sarsue/SynTextAI/blob/master/';

const components: Components = {
    // The guide's links are written for GitHub: "#tools" is a place in the
    // guide, "../README.md" a file beside it.
    a: ({ href = '', children }) => {
        if (href.startsWith('#')) return <Link to={`/docs/${href.slice(1)}`}>{children}</Link>;
        const url = href.startsWith('../') ? REPO_FILES + href.slice(3) : href;
        return <a href={url} target="_blank" rel="noreferrer">{children}</a>;
    },
    // Wide tables and code scroll inside themselves, so the page never does.
    table: ({ children }) => <div className="docs-scroll" tabIndex={0}><table>{children}</table></div>,
    pre: ({ children }) => <pre tabIndex={0} dir="ltr">{children}</pre>,
};

const Words: React.FC<{ text: string }> = ({ text }) => (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>{text}</ReactMarkdown>
);

/** A heading or menu entry without its Markdown marks. */
const plain = (title: string) => title.replace(/[`*]/g, '');

const Docs: React.FC = () => {
    const { darkMode } = useUserContext();
    const { t, language } = useT();
    const { section } = useParams();
    const { key } = useLocation();
    const [guide, setGuide] = useState<Guide | null>(null);
    const [failed, setFailed] = useState(false);

    useEffect(() => {
        // Only the newest language counts if somebody switches twice quickly.
        const asked = new AbortController();
        setFailed(false);
        fetch(`/api/v1/guide?language=${language}`, { signal: asked.signal })
            .then(r => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
            .then(setGuide)
            .catch(() => { if (!asked.signal.aborted) setFailed(true); });
        return () => asked.abort();
    }, [language]);

    // `key` changes on every click, so the same menu entry works twice.
    const ready = guide !== null;
    useEffect(() => {
        if (!ready) return;
        if (section) document.getElementById(section)?.scrollIntoView();
        else window.scrollTo(0, 0);
    }, [section, key, ready]);

    const menu = useMemo(() => (guide?.sections || []).filter(s => s.level === 2), [guide]);
    const links = menu.map(s => <li key={s.id}><Link to={`/docs/${s.id}`}>{plain(s.title)}</Link></li>);
    const title = guide ? plain(guide.sections[0].title) : t('Read the guide');

    return (
        <div className={`home docs ${darkMode ? 'dark-mode' : ''}`}>
            <Helmet>
                <title>{`${title} | Syntext`}</title>
                <meta name="description" content={t('How to add your own tools, pages and AI models to Syntext.')} />
            </Helmet>

            <header className="home-header">
                <Link to="/" className="home-logo" style={{ textDecoration: 'none' }}>Syntext</Link>
                <div className="home-header-actions">
                    <select
                        className="docs-language"
                        value={language}
                        onChange={e => void setInterfaceLanguage(e.target.value)}
                        aria-label={t('Interface language')}
                    >
                        {LANGUAGES.map(l => <option key={l.code} value={l.code}>{l.name}</option>)}
                    </select>
                </div>
            </header>

            <div className="docs-layout">
                {guide && <nav className="docs-menu" aria-label={t('Contents')}><ul>{links}</ul></nav>}
                <main className="docs-body">
                    {failed && <p role="alert">{t('The guide could not be loaded. Try again in a moment.')}</p>}
                    {!guide && !failed && <p>{t('Loading...')}</p>}
                    {guide?.sections.map((s, n) => {
                        const Heading = `h${Math.min(s.level, 4)}` as 'h1' | 'h2' | 'h3' | 'h4';
                        return (
                            <section key={s.id} id={s.id}>
                                <Heading>{plain(s.title)}</Heading>
                                {n === 0 && guide.language !== 'en' && (
                                    <p className="docs-note">
                                        {t('Translated by AI. If something is unclear, the English is the original.')}
                                        {guide.untranslated > 0 && ` ${t('Some parts are still in English.')}`}
                                    </p>
                                )}
                                <Words text={s.body} />
                                {n === 0 && (
                                    <details className="docs-contents">
                                        <summary>{t('Contents')}</summary>
                                        <ul>{links}</ul>
                                    </details>
                                )}
                            </section>
                        );
                    })}
                </main>
            </div>
        </div>
    );
};

export default Docs;
