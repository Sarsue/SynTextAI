import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Helmet } from 'react-helmet';
import './Home.css';
import { useUserContext } from './UserContext';
import { usePostHog } from './components/AnalyticsProvider';
import { Button } from '@/components/ui/button';
import { installState } from './api';
import HomeDemo from './components/HomeDemo';
import { LANGUAGES, N_, setInterfaceLanguage, useT } from './i18n';

const RELEASES = 'https://github.com/Sarsue/SynTextAI/releases/latest/download';
// To try it, not to run a company on (Osas, 2026-12-27): the server is Linux only.
const TRY_IT = [
    { os: 'mac', label: 'Mac', url: `${RELEASES}/Syntext-mac.zip` },
    { os: 'windows', label: 'Windows', url: `${RELEASES}/Syntext.exe` },
];
// frontend/public/install.sh. Always this site's, whichever install shows the page.
const INSTALL = 'curl -fsSL https://syntextai.com/install.sh | sudo bash';

const CONTACT_MAIL = 'mailto:osas@osas-inc.com?subject=Syntext';
const SUPPORT_MAIL = 'mailto:osas@osas-inc.com?subject=Supporting%20Syntext';

const PILOT_URL = 'https://osas-inc.com/pilot';

const GITHUB_URL = 'https://github.com/Sarsue/SynTextAI';

// GitHub (Osas, 2026-12-11): "a product isn't a code base", so the way in is
// the install. GitHub appears once, low on the page, for people who want to
// build on it.
// Positioning (Osas, 2026-12-09): one message, said plainly. Ask anything, in
// any language, across your documents, with the source. Then how to run it,
// and how to reach us. Scores live in the README and the eval files.
const Home: React.FC = () => {
    const { t, language } = useT();
    // Load what add-ons want on the home page (api/core/addons.py). Each asset
    // is added once, from this server only.
    useEffect(() => {
        fetch('/api/v1/addons', { credentials: 'same-origin' })
            .then(r => (r.ok ? r.json() : { home: [] }))
            .then((data: { home?: { script?: string; style?: string }[] }) => {
                for (const asset of data.home || []) {
                    if (asset.style?.startsWith('/') && !document.querySelector(`link[href="${asset.style}"]`)) {
                        const link = document.createElement('link');
                        link.rel = 'stylesheet';
                        link.href = asset.style;
                        document.head.appendChild(link);
                    }
                    if (asset.script?.startsWith('/') && !document.querySelector(`script[src="${asset.script}"]`)) {
                        const script = document.createElement('script');
                        script.src = asset.script;
                        script.defer = true;
                        document.body.appendChild(script);
                    }
                }
            })
            .catch(() => undefined);
    }, []);

    const { darkMode } = useUserContext();
    const posthog = usePostHog();
    const navigate = useNavigate();
    const [copied, setCopied] = useState(false);
    const copyInstall = async () => {
        posthog.capture('homepage_install_copy');
        try {
            await navigator.clipboard.writeText(INSTALL);
            setCopied(true);
            setTimeout(() => setCopied(false), 2000);
        } catch {
            // Refused by the browser: the line can still be selected by hand.
        }
    };

    // A fresh install with no owner yet goes to the sign-in page, which says
    // what to add to .env.
    useEffect(() => {
        installState().then(({ needsSetup: needed }) => {
            if (needed) navigate('/login', { replace: true });
        });
    }, [navigate]);

    return (
        <div className={`home ${darkMode ? 'dark-mode' : ''}`}>
            <Helmet>
                <title>Syntext: Ask anything. In any language.</title>
                <meta name="description" content="Ask anything, in any language, across all your company's documents. Every answer shows where it came from. Free and open source. Install it on your own Linux server and use it on any device." />
            </Helmet>

            {/* Header */}
            <header className="home-header">
                <span className="home-logo">Syntext</span>
                <div className="home-header-actions">
                    <select className="home-language" value={language} aria-label={t('Interface language')}
                        onChange={e => void setInterfaceLanguage(e.target.value)}>
                        {LANGUAGES.map(l => <option key={l.code} value={l.code}>{l.name}</option>)}
                    </select>
                    <a href={`/docs/${language}`} className="home-link" onClick={() => posthog.capture('homepage_docs_click')}>
                        {t('Docs')}
                    </a>
                    <Link to="/login" className="home-link" onClick={() => posthog.capture('homepage_sign_in_click')}>
                        {t('Sign in')}
                    </Link>
                </div>
            </header>

            {/* The whole message (Osas, 2026-12-09): ask anything, in any
                language, across all your documents, with the source. Only
                what the code does today: SUPPORTED_EXTENSIONS in
                api/ingestion (audio and video since 2026-12-10). */}
            <section className="home-hero">
                <p className="home-label">{t('Free and open source')}</p>
                <h1 className="home-headline">
                    {t('Ask anything. In any language.')}
                </h1>
                <p className="home-subtext">
                    {t('Across all your company\'s documents. Every answer shows where it came from.')}
                </p>
                <p className="home-subtext home-where">
                    {t('Runs on your own Linux server. Opens in any browser, on a computer or a phone.')}
                </p>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href="#install" onClick={(e) => {
                            e.preventDefault();
                            document.getElementById('install')?.scrollIntoView({ behavior: 'smooth' });
                            posthog.capture('homepage_install_jump');
                        }}>
                            {t('Install Syntext')}
                        </a>
                    </Button>
                </div>
            </section>

            <section className="home-shot home-shot--hero">
                <HomeDemo>
                    <img
                        src="/product/answer.png"
                        alt={t('A question about a cancellation fee, answered with the exact figures and a link to page 4 of the source document.')}
                        width={1200}
                        height={1030}
                        loading="eager"
                    />
                </HomeDemo>
            </section>

            <div className="home-divider" />

            <section className="home-section">
                <div className="home-steps home-steps--three">
                    {[
                        { title: N_('Any language'), body: N_('Ask in one language. Get answers from documents written in another.') },
                        { title: N_('Any document'), body: N_('Files, recordings, YouTube videos and web pages.') },
                        { title: N_('Every answer cited'), body: N_('Each answer links to the page it came from, so you can check it.') },
                    ].map(f => (
                        <div key={f.title} className="home-step">
                            <h3 className="home-step-title">{t(f.title)}</h3>
                            <p className="home-step-body">{t(f.body)}</p>
                        </div>
                    ))}
                </div>
            </section>

            <div className="home-divider" />

            {/* One Linux server, every device (Osas, 2026-12-27): the server runs
                on Linux only, and people use it in a browser, pinned like an app
                (manifest.json, public/service-worker.js). Says what the server
                must be, since the line refuses a smaller or older one. The Mac and
                Windows downloads (launcher/) stay as a way to try it. */}
            <section className="home-section" id="install">
                <h2 className="home-section-heading">{t('Install it on one Linux server. Use it on every device.')}</h2>
                <div className="home-steps">
                    {[
                        { title: N_('1. Get a Linux server'), body: N_('Rent one from a cloud provider, or use your own. It needs Ubuntu 22.04 or later, an Intel or AMD processor and 8 GB of memory.') },
                        { title: N_('2. Paste one line'), body: N_('Paste the line below into the server\'s terminal. It installs Syntext and gives it a secure web address.') },
                        { title: N_('3. Finish in your browser'), body: N_('Open the link it shows you. Name your company, add your AI key and invite your team.') },
                        { title: N_('4. Use it anywhere'), body: N_('Everyone opens that address on Mac, Windows, iPhone or Android, and can pin it like an app.') },
                    ].map(step => (
                        <div key={step.title} className="home-step">
                            <h3 className="home-step-title">{t(step.title)}</h3>
                            <p className="home-step-body">{t(step.body)}</p>
                        </div>
                    ))}
                </div>
                <div className="home-command">
                    <code>{INSTALL}</code>
                    <Button variant="outline" className="home-btn-outline" onClick={() => void copyInstall()}>
                        {copied ? t('Copied') : t('Copy')}
                    </Button>
                </div>
                <p className="home-footnote">
                    {t('Syntext is free. You pay only for the server and the AI service you choose.')}{' '}
                    <a href={`/docs/${language}`} onClick={() => posthog.capture('homepage_learn_more_click')}>{t('Read the full guide')}</a>
                </p>
                <p className="home-footnote">
                    {t('Just want to try it first? Run it on your own computer with Docker Desktop:')}{' '}
                    {TRY_IT.map((d, n) => (
                        <React.Fragment key={d.os}>
                            {n > 0 && ' · '}
                            <a href={d.url} onClick={() => posthog.capture('homepage_download_click', { os: d.os })}>{d.label}</a>
                        </React.Fragment>
                    ))}
                </p>
            </section>

            <div className="home-divider" />

            <section className="home-section home-open">
                <p>
                    {t('Open source, and yours to build on.')}{' '}
                    <a href={`/docs/${language}/build`} onClick={() => posthog.capture('homepage_build_click')}>{t('Add your own tools')}</a>
                    {' · '}
                    <a href={GITHUB_URL} onClick={() => posthog.capture('homepage_github_click')}>{t('View on GitHub')}</a>
                </p>
            </section>

            <div className="home-divider" />

            {/* Add-ons fill this (api/core/addons.py). Empty on every install
                but the ones that add something. */}
            <div id="home-addons" />

            <section className="home-section">
                <h2 className="home-section-heading">{t('Questions, or want to help?')}</h2>
                <p className="home-section-sub">
                    {t('Need help setting it up, or want to support the project? Get in touch.')}
                </p>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href={CONTACT_MAIL} onClick={() => posthog.capture('homepage_contact_click')}>
                            {t('Contact me')}
                        </a>
                    </Button>
                    <Button asChild variant="outline" className="home-btn-outline home-btn-lg">
                        <a href={SUPPORT_MAIL} onClick={() => posthog.capture('homepage_support_click')}>
                            {t('Support us')}
                        </a>
                    </Button>
                </div>
                <p className="home-footnote">
                    {t('Does your team work from thick manuals?')}{' '}
                    <a href={PILOT_URL} onClick={() => posthog.capture('homepage_pilot_click')}>{t('See the three-week pilot')}</a>
                </p>
            </section>

            {/* Footer */}
            <footer className="home-footer">
                <span>Apache-2.0 licensed. Built by Osas Inc. © 2026 Osas Inc.</span>
            </footer>
        </div>
    );
};

export default Home;
