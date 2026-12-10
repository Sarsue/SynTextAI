import React, { useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Helmet } from 'react-helmet';
import './Home.css';
import { useUserContext } from './UserContext';
import { usePostHog } from './components/AnalyticsProvider';
import { Button } from '@/components/ui/button';
import { installNeedsSetup } from './api';

const GITHUB_URL = 'https://github.com/Sarsue/SynTextAI';
const RELEASES = 'https://github.com/Sarsue/SynTextAI/releases/latest/download';
const DOWNLOADS = [
    { os: 'mac', label: 'Download for Mac', url: `${RELEASES}/Syntext-mac.zip` },
    { os: 'windows', label: 'Download for Windows', url: `${RELEASES}/Syntext.exe` },
    { os: 'linux', label: 'Download for Linux', url: `${RELEASES}/syntext-linux-amd64.tar.gz` },
];
const CONTACT_MAIL = 'mailto:osas@osas-inc.com?subject=Syntext';
const SUPPORT_MAIL = 'mailto:osas@osas-inc.com?subject=Supporting%20Syntext';

// Positioning (Osas, 2026-12-09): one message, said plainly. Ask anything, in
// any language, across your documents, with the source. Then how to run it,
// and how to reach us. Scores live in the README and the eval files.
const Home: React.FC = () => {
    const { darkMode } = useUserContext();
    const posthog = usePostHog();
    const navigate = useNavigate();

    // A fresh install with no owner yet goes to the sign-in page, which says
    // what to add to .env.
    useEffect(() => {
        installNeedsSetup().then((needed) => {
            if (needed) navigate('/login', { replace: true });
        });
    }, [navigate]);

    const github = (location: string) => (
        <Button asChild className="home-btn-primary home-btn-lg">
            <a href={GITHUB_URL} target="_blank" rel="noreferrer" onClick={() => posthog.capture('homepage_github_click', { location })}>
                Get it on GitHub
            </a>
        </Button>
    );

    return (
        <div className={`home ${darkMode ? 'dark-mode' : ''}`}>
            <Helmet>
                <title>Syntext: Ask anything. In any language.</title>
                <meta name="description" content="Ask anything, in any language, across all your company's documents. Every answer shows where it came from. Free, open source and self-hosted." />
            </Helmet>

            {/* Header */}
            <header className="home-header">
                <span className="home-logo">Syntext</span>
                <div className="home-header-actions">
                    <a href={GITHUB_URL} target="_blank" rel="noreferrer" className="home-link" onClick={() => posthog.capture('homepage_github_click', { location: 'header' })}>
                        GitHub
                    </a>
                    <Link to="/login" className="home-link" onClick={() => posthog.capture('homepage_sign_in_click')}>
                        Sign in
                    </Link>
                </div>
            </header>

            {/* The whole message (Osas, 2026-12-09): ask anything, in any
                language, across all your documents, with the source. Only
                what the code does today: SUPPORTED_EXTENSIONS in
                api/ingestion. Audio and video are named as next, not as done. */}
            <section className="home-hero">
                <p className="home-label">Free and open source</p>
                <h1 className="home-headline">
                    Ask anything. In any language.
                </h1>
                <p className="home-subtext">
                    Across all your company's documents. Every answer shows where it came from.
                </p>
                <div className="home-actions">
                    {github('hero')}
                </div>
            </section>

            <section className="home-shot home-shot--hero">
                <img
                    src="/product/answer.png"
                    alt="A question about a cancellation fee, answered with the exact figures and a link to page 4 of the source document."
                    width={1200}
                    height={1030}
                    loading="eager"
                />
            </section>

            <div className="home-divider" />

            <section className="home-section">
                <div className="home-steps home-steps--three">
                    {[
                        { title: 'Any language', body: 'Ask in one language. Get answers from documents written in another.' },
                        { title: 'Any document', body: 'PDFs, scans, Word, Excel and notes. Audio and video are next.' },
                        { title: 'Every answer cited', body: 'Each answer links to the page it came from, so you can check it.' },
                    ].map(f => (
                        <div key={f.title} className="home-step">
                            <h3 className="home-step-title">{f.title}</h3>
                            <p className="home-step-body">{f.body}</p>
                        </div>
                    ))}
                </div>
            </section>

            <div className="home-divider" />

            {/* The launcher (launcher/, published by .github/workflows/launcher.yml)
                does what start.sh does: Docker check, download, start, open the
                setup page. Not signed yet; README says how to get past the
                first-open warning. */}
            <section className="home-section">
                <h2 className="home-section-heading">Download it. Double-click it.</h2>
                <p className="home-section-sub">
                    Syntext opens in your browser, ready to set up. It needs Docker Desktop, which is free.
                </p>
                <div className="home-actions">
                    {DOWNLOADS.map(d => (
                        <Button key={d.os} asChild variant="outline" className="home-btn-outline home-btn-lg">
                            <a href={d.url} onClick={() => posthog.capture('homepage_download_click', { os: d.os })}>
                                {d.label}
                            </a>
                        </Button>
                    ))}
                </div>
                <p className="home-footnote">
                    Installing on a server?{' '}
                    <a className="home-link" href={`${GITHUB_URL}#from-a-terminal`} target="_blank" rel="noreferrer">See the steps on GitHub</a>.
                </p>
            </section>

            <div className="home-divider" />

            <section className="home-section">
                <h2 className="home-section-heading">Questions, or want to help?</h2>
                <p className="home-section-sub">
                    Need help setting it up, or want to support the project? Get in touch.
                </p>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href={CONTACT_MAIL} onClick={() => posthog.capture('homepage_contact_click')}>
                            Contact me
                        </a>
                    </Button>
                    <Button asChild variant="outline" className="home-btn-outline home-btn-lg">
                        <a href={SUPPORT_MAIL} onClick={() => posthog.capture('homepage_support_click')}>
                            Support us
                        </a>
                    </Button>
                </div>
            </section>

            {/* Footer */}
            <footer className="home-footer">
                <span>Apache-2.0 licensed. Built by Osas Inc. © 2026 Osas Inc.</span>
            </footer>
        </div>
    );
};

export default Home;
