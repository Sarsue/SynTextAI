import React, { useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Helmet } from 'react-helmet';
import './Home.css';
import { useUserContext } from './UserContext';
import { usePostHog } from './components/AnalyticsProvider';
import { Button } from '@/components/ui/button';
import { installNeedsSetup } from './api';
import { SCORES_MEASURED, SUITES, LANGUAGES, NOT_YET, percent } from './publishedScores';

// 27 and 27.0 read the same; 16.3 keeps its decimal so a mean is not
// mistaken for a single best run.
const fmt = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1));

const GITHUB_URL = 'https://github.com/Sarsue/SynTextAI';
const SUPPORT_MAIL = 'mailto:osas@osas-inc.com?subject=Syntext%20deployment%20and%20support';

// Positioning (Osas, 2026-12-07): Syntext is a free, open source, multilingual
// document assistant for anyone, not a product for one industry. Osas Inc is
// the paid help around it, kept to its own section so the page never reads as
// a sales funnel. Lead with what it does; the scores are for those who check.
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
                <title>Syntext: Ask your documents anything. In your language.</title>
                <meta name="description" content="Free, open source and self-hosted. Ask questions across your documents in eleven languages and get answers cited to the exact page, checked before you see them. Run it on your own server with the AI model you choose. Apache-2.0 licensed." />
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

            {/* Hero: what it does in five seconds. */}
            <section className="home-hero">
                <p className="home-label">Free and open source · Apache-2.0</p>
                <h1 className="home-headline">
                    Ask your documents anything. In your language.
                </h1>
                <p className="home-subtext">
                    PDFs, scans, Word files and notes. Asked in one language, answered from documents in another,
                    with the page it came from.
                </p>
                <div className="home-actions">
                    {github('hero')}
                </div>
                <p className="home-footnote">
                    A desktop app for Mac, Windows and Linux is coming.
                </p>
            </section>

            <section className="home-shot home-shot--hero">
                <img
                    src="/product/answer.png"
                    alt="A question about a cancellation fee, answered with the exact figures and a link to page 4 of the source document."
                    width={1200}
                    height={1030}
                    loading="eager"
                />
                <p className="home-shot-caption">
                    Ask. Get the answer. Check the page.
                </p>
            </section>

            <div className="home-divider" />

            {/* Multilingual first: the differentiator, not a footnote. True as
                of the code: a multilingual embedding model by default (Qwen3),
                exact-word search in each document's own language
                (core/languages), and an answer language per person in Settings.
                Promise what is measured, no more: languages differ, and the
                scores below say by how much. */}
            <section className="home-section">
                <p className="home-label">What it reads</p>
                <h2 className="home-section-heading">Ask in your language. Read the answer in yours.</h2>
                {/* Only what is true today: the upload box takes these four
                    (InputArea SUPPORTED_EXT), and these are the languages the
                    multilingual benchmark covers. Add to a list only when the
                    code and the benchmark do. */}
                <dl className="home-reads">
                    <div>
                        <dt>Documents we read</dt>
                        <dd>PDF, including scans · Word · Text · Markdown</dd>
                    </div>
                    <div>
                        <dt>Languages we have tested</dt>
                        <dd>English, Spanish, French, German, Italian, Portuguese, Dutch, Russian, Chinese, Vietnamese, Korean</dd>
                    </div>
                    <div>
                        <dt>Coming next</dt>
                        <dd>Excel, email, audio and video</dd>
                    </div>
                </dl>
            </section>

            <div className="home-divider" />

            {/* Each one built and true today: citations to the page (the /doc
                viewer), the verifier, and refusal when not covered. */}
            <section className="home-section">
                <p className="home-label">Built on evidence</p>
                <h2 className="home-section-heading">Every answer shows its page.</h2>
                <div className="home-steps home-steps--three">
                    {[
                        { title: 'The page, not a guess', body: 'Every answer cites the document and page it came from. One click opens that page.' },
                        { title: 'Checked before you see it', body: 'A second pass checks that each cited page actually says what the answer claims.' },
                        { title: 'Honest when it does not know', body: 'If your documents do not cover the question, it says so instead of inventing an answer.' },
                    ].map(f => (
                        <div key={f.title} className="home-step">
                            <h3 className="home-step-title">{f.title}</h3>
                            <p className="home-step-body">{f.body}</p>
                        </div>
                    ))}
                </div>
            </section>

            <div className="home-divider" />

            {/* Published scores. Numbers come from publishedScores.json, written
                by api/evals/publish_scores.py from saved runs; weak spots are
                shown, not trimmed. Four capabilities, four numbers, never one
                blended total. */}
            <section className="home-section">
                <p className="home-label">Measured, not claimed</p>
                <h2 className="home-section-heading">We publish our scores.</h2>
                <p className="home-section-sub">
                    The questions are public, so you can run them yourself.
                </p>
                <div className="home-steps home-steps--two">
                    {SUITES.map(s => (
                        <div key={s.title} className="home-step">
                            <p className="home-score">
                                <span className="home-score-n">{percent(s.rightPage, s.of)}%</span>
                                <span className="home-score-of"> {fmt(s.rightPage)} of {s.of} questions</span>
                            </p>
                            <h3 className="home-step-title">{s.title}</h3>
                            <p className="home-step-body">
                                {s.body}{' '}
                                <a className="home-link" href={s.questionsUrl} target="_blank" rel="noreferrer">See the questions</a>
                            </p>
                        </div>
                    ))}
                </div>
                <div className="home-langs">
                    <h3 className="home-step-title">By the language you ask in</h3>
                    <ul className="home-langs-list">
                        {LANGUAGES.map(l => (
                            <li key={l.name} className="home-langs-row">
                                <span>{l.name}</span>
                                <span className="home-langs-n">{percent(l.rightPage, l.of)}% · {fmt(l.rightPage)} of {l.of}</span>
                            </li>
                        ))}
                    </ul>
                    <p className="home-step-body">
                        Covers both kinds of multilingual question. English is lower because most English questions
                        are about French, German or Chinese documents.
                        {NOT_YET.length > 0 && ` ${NOT_YET.join(' and ')} ${NOT_YET.length > 1 ? 'are' : 'is'} not there yet.`}
                    </p>
                </div>
                <p className="home-step-body" style={{ marginTop: 32 }}>
                    Each number is the share of questions answered with the right page cited, averaged over three
                    runs. Results hold for these documents, questions and models; yours will differ.
                </p>
                <p className="home-footnote">
                    Measured {SCORES_MEASURED.date}, release {SCORES_MEASURED.release}.
                </p>
            </section>

            <div className="home-divider" />

            {/* One command (start.sh), then the setup page (Setup.tsx). The
                privacy line stays exactly as precise as the code: reading is
                local; embeddings and answers go to the provider the install
                names, which receives each document's text once, at upload.
                Requirements are measured: the reader peaks near 3 GB. */}
            <section className="home-section">
                <p className="home-label">Run it yourself</p>
                <h2 className="home-section-heading">One command to start.</h2>
                <pre className="home-code"><code>git clone https://github.com/Sarsue/SynTextAI.git{'\n'}cd SynTextAI && ./start.sh</code></pre>
                <div className="home-steps home-steps--three">
                    <div className="home-step">
                        <span className="home-step-n">01</span>
                        <h3 className="home-step-title">Start</h3>
                        <p className="home-step-body">Run the command on any computer with Docker. It prints a link when Syntext is ready.</p>
                    </div>
                    <div className="home-step">
                        <span className="home-step-n">02</span>
                        <h3 className="home-step-title">Set up</h3>
                        <p className="home-step-body">Open the link. Name your company, create your account and paste your AI model key.</p>
                    </div>
                    <div className="home-step">
                        <span className="home-step-n">03</span>
                        <h3 className="home-step-title">Ask</h3>
                        <p className="home-step-body">Upload your documents and invite your team.</p>
                    </div>
                </div>
                <p className="home-step-body" style={{ marginTop: 32 }}>
                    Private by design. Your documents, chats and accounts stay on your server, and reading happens
                    there. Your AI provider receives each document's text once, to index it, and each question with
                    the passages that answer it. Or run your own models and nothing leaves your network.
                </p>
                <p className="home-footnote">
                    Needs 8 GB of memory and 30 GB of free disk. Free and open source under Apache-2.0.
                </p>
                <div className="home-actions">
                    {github('setup')}
                </div>
            </section>

            <div className="home-divider" />

            {/* Osas Inc: the paid help around a free product. Its own section,
                after the product has made its case, never in the way of it. */}
            <section className="home-section">
                <h2 className="home-section-heading">Need help running it?</h2>
                <p className="home-section-sub">
                    Syntext is free, and you can run it yourself. If you want it in production without the work,
                    Osas Inc can help.
                </p>
                <div className="home-steps home-steps--three">
                    <div className="home-step">
                        <h3 className="home-step-title">Set up</h3>
                        <p className="home-step-body">Installation on your servers or cloud, and the AI models chosen and tuned for your documents.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">Built for you</h3>
                        <p className="home-step-body">Integrations with your systems, custom features, and document reading tuned to your files.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">Kept running</h3>
                        <p className="home-step-body">Upgrades, maintenance and support when something needs a person.</p>
                    </div>
                </div>
                <div className="home-actions">
                    <Button asChild variant="outline" className="home-btn-outline home-btn-lg">
                        <a href={SUPPORT_MAIL} onClick={() => posthog.capture('homepage_support_click')}>
                            Talk to Osas Inc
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
