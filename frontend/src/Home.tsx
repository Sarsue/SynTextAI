import React, { useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Helmet } from 'react-helmet';
import './Home.css';
import { useUserContext } from './UserContext';
import { usePostHog } from './components/AnalyticsProvider';
import { Button } from '@/components/ui/button';
import { installNeedsSetup } from './api';
import { SCORES_MEASURED, SUITES, LANGUAGES, NOT_YET } from './publishedScores';

// 27 and 27.0 read the same; 16.3 keeps its decimal so a mean is not
// mistaken for a single best run.
const fmt = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1));

const GITHUB_URL = 'https://github.com/Sarsue/SynTextAI';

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



    return (
        <div className={`home ${darkMode ? 'dark-mode' : ''}`}>
            <Helmet>
                <title>Syntext: Answers your firm can trust, on your own server</title>
                <meta name="description" content="Free, open source knowledge assistant for accounting, law and professional-services firms. Ask in eleven languages, get answers cited to the exact page and checked, running on your own server and, if you choose, your own GPU. Published scores. Apache-2.0 licensed." />
            </Helmet>

            {/* Header */}
            <header className="home-header">
                <span className="home-logo">Syntext</span>
                <div className="home-header-actions">
                    <Link to="/login" className="home-link" onClick={() => posthog.capture('homepage_sign_in_click')}>
                        Sign in
                    </Link>
                </div>
            </header>

            {/* Hero: who it is for and what it promises, in one screen. The niche
                and the differentiator come from the strategy (Product Evolution
                doc, 2026-12-02): accounting and professional-services firms,
                evidence-first answers. Simple on purpose: what it solves, why it
                can be trusted, where it runs, what it needs, how to start. */}
            <section className="home-hero">
                <p className="home-label">Free and open source</p>
                <h1 className="home-headline">
                    Answers your firm can trust. On your own server.
                </h1>
                <p className="home-subtext">
                    For accounting, law and professional-services firms. Ask in English, Chinese, Spanish or eight
                    other languages and get the answer with the exact page it came from, checked before it reaches
                    you. Your documents are read on your own server. Run the AI model on your own GPU too, and nothing
                    leaves your network.
                </p>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href={GITHUB_URL} target="_blank" rel="noreferrer" onClick={() => posthog.capture('homepage_github_click', { location: 'hero' })}>
                            Get it on GitHub
                        </a>
                    </Button>
                </div>
                {/* True as of the code: a multilingual embedding model by
                    default (Qwen3), exact-word search in each document's own
                    language (core/languages), and the eleven languages are the
                    published multilingual benchmark. */}
                <p className="home-footnote">
                    Eleven languages, each measured, with the scores published below. A desktop app for Mac,
                    Windows and Linux is coming.
                </p>
            </section>

            <section className="home-shot home-shot--hero">
                <img
                    src="/product/answer.png"
                    alt="A question about a cancellation fee, answered with the exact figures and a link to page 4 of the practice's own intake procedure."
                    width={1200}
                    height={1030}
                    loading="eager"
                />
                <p className="home-shot-caption">
                    A real answer, cited to the page it came from.
                </p>
            </section>

            <div className="home-divider" />

            {/* The free software's features, each one built and true today:
                citations to the page (the /doc viewer), the verifier, refusal
                when not covered, replaced documents, workspaces with access per
                person, and Write with TO BE COMPLETED gaps. */}
            <section className="home-section">
                <p className="home-label">Built on evidence</p>
                <h2 className="home-section-heading">An answer is only useful if you can check it.</h2>
                <div className="home-steps home-steps--three">
                    {[
                        { title: 'The page, not a guess', body: 'Every answer cites the document and page it came from. One click opens that page.' },
                        { title: 'Checked before you see it', body: 'A second pass checks that each cited page actually says what the answer claims.' },
                        { title: 'Honest when it does not know', body: 'If your documents do not cover the question, it says so instead of inventing an answer.' },
                        { title: 'Old policies stop answering', body: 'Mark a document as replaced and its successor answers from then on. Nobody follows last year\'s procedure.' },
                        { title: 'Each person sees their part', body: 'Group documents into workspaces and choose who sees each: firm procedures for everyone, HR files for a few.' },
                        { title: 'Write from your own files', body: 'Draft a checklist or procedure from your documents. Anything they do not support is marked to be completed, not made up.' },
                    ].map(f => (
                        <div key={f.title} className="home-step">
                            <h3 className="home-step-title">{f.title}</h3>
                            <p className="home-step-body">{f.body}</p>
                        </div>
                    ))}
                </div>
            </section>

            <div className="home-divider" />

            {/* Published scores. Numbers live in publishedScores.ts, copied from
                measured runs; weak spots are shown, not trimmed. */}
            <section className="home-section">
                <p className="home-label">Measured, not claimed</p>
                <h2 className="home-section-heading">We publish our scores.</h2>
                <p className="home-section-sub">
                    Every release is tested before it ships. The questions are public, so you can run them yourself.
                </p>
                <div className="home-steps home-steps--three">
                    {SUITES.map(s => (
                        <div key={s.title} className="home-step">
                            <p className="home-score">
                                <span className="home-score-n">{fmt(s.rightPage)}</span>
                                <span className="home-score-of"> of {s.of}</span>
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
                                <span className="home-langs-n">{fmt(l.rightPage)} of {l.of}</span>
                            </li>
                        ))}
                    </ul>
                    <p className="home-step-body">
                        English includes questions about French, German and Chinese documents, which is the harder case.
                        {NOT_YET.length > 0 && ` ${NOT_YET.join(' and ')} ${NOT_YET.length > 1 ? 'are' : 'is'} not there yet.`}
                    </p>
                </div>
                <p className="home-step-body" style={{ marginTop: 32 }}>
                    Each number is how many questions were answered with the right page cited, averaged over three runs.
                    Your documents are read, indexed and searched on your own server, and answers can come from open
                    models on your own GPUs.
                </p>
                <p className="home-footnote">
                    Measured {SCORES_MEASURED.date}, release {SCORES_MEASURED.release}.
                </p>
            </section>

            <div className="home-divider" />

            <section className="home-section">
                <h2 className="home-section-heading">The questions your team asks each other.</h2>
                <p className="home-section-sub">Asked of your own policies and procedures, answered with the page.</p>
                <div className="home-steps home-steps--three">
                    {[
                        'What is our procedure for onboarding a new client?',
                        'Which policy governs expense approvals?',
                        'What do we need from a client before filing?',
                    ].map(q => (
                        <div key={q} className="home-step">
                            <h3 className="home-step-title">"{q}"</h3>
                        </div>
                    ))}
                </div>
            </section>

            <div className="home-divider" />

            <section className="home-section">
                {/* Reading is local in every setup (Docling, RapidOCR, both in
                    the worker). Embeddings and answers go to whatever endpoint
                    .env names: a provider by default, your own GPU if you point
                    them there. Keep these sentences that precise. */}
                <h2 className="home-section-heading">Yours, end to end.</h2>
                <div className="home-steps home-steps--three">
                    <div className="home-step">
                        <h3 className="home-step-title">Read on your server</h3>
                        <p className="home-step-body">Text, tables and scanned pages are extracted on your own machine, in every setup. Documents, the database and chats live there, and nothing is sent to us.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">Your model, your GPU</h3>
                        <p className="home-step-body">Use a provider you trust, or run open models on your own GPU, in your office or your cloud. Then no document, question or answer leaves your network.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">Your team</h3>
                        <p className="home-step-body">You invite each person. Nobody else can sign up. No email server needed.</p>
                    </div>
                </div>
            </section>

            <div className="home-divider" />

            {/* Real figures: the document reader peaks near 3 GB on a large PDF
                with tables and the worker is given 4 GB; the image is ~3.3 GB, but the
                first build needs far more scratch space.
                See docs/ENGINEERING_OVERVIEW.md. Update these if that changes. */}
            <section className="home-section">
                <h2 className="home-section-heading">Two ways to run it</h2>
                <p className="home-section-sub">
                    The same Syntext either way. Start with an AI provider and move to your own models later in
                    your settings. For firms with confidentiality duties, the second is the one to show your
                    compliance team.
                </p>
                <div className="home-steps home-steps--two">
                    <div className="home-step">
                        <h3 className="home-step-title">Your server, an AI provider</h3>
                        <p className="home-step-body">
                            Syntext, your documents and chats stay on your server. Each question and the passages
                            needed to answer it go to the provider you choose. No GPU, the lowest cost.
                        </p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">Fully private</h3>
                        <p className="home-step-body">
                            Run the AI models yourself with vLLM, Ollama or LM Studio, and nothing leaves your network.
                            Hardware depends on the models you choose.
                        </p>
                    </div>
                </div>

                {/* Figures as measured and documented in the README: the reader
                    peaked near 3 GB on the HVAC set (five manuals, 433 pages,
                    dense tables); the worker is given 4 GB. Update both if that
                    changes. */}
                <h2 className="home-section-heading" style={{ marginTop: 48 }}>What you need</h2>
                <p className="home-section-sub">
                    Reading PDFs is the heavy part: text, tables and scanned pages are extracted on your own server.
                    On our test set of service manuals that peaked at about 3 GB of memory.
                </p>
                <div className="home-steps home-steps--three">
                    <div className="home-step">
                        <h3 className="home-step-title">Minimum</h3>
                        <p className="home-step-body">8 GB memory, 2 CPU cores, 30 GB free disk. With an AI provider; no GPU.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">Recommended</h3>
                        <p className="home-step-body">16 GB memory, 4 CPU cores, 50 GB free disk plus room for your documents, which grows as you upload.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">Your own models</h3>
                        <p className="home-step-body">Add what the models need on top: memory, GPU and storage depend on the models and how many people use them.</p>
                    </div>
                </div>
            </section>

            <div className="home-divider" />

            <section className="home-section">
                <h2 className="home-section-heading">Up in three steps</h2>
                <div className="home-steps home-steps--three">
                    <div className="home-step">
                        <span className="home-step-n">01</span>
                        <h3 className="home-step-title">Configure</h3>
                        <p className="home-step-body">Clone the repository and fill in one settings file: your model, and the owner's email, starting password and company name.</p>
                    </div>
                    <div className="home-step">
                        <span className="home-step-n">02</span>
                        <h3 className="home-step-title">Start</h3>
                        <p className="home-step-body">One Docker Compose command. It creates your company and owner account on first start.</p>
                    </div>
                    <div className="home-step">
                        <span className="home-step-n">03</span>
                        <h3 className="home-step-title">Sign in and invite</h3>
                        <p className="home-step-body">Sign in, choose your own password, upload your documents and invite your team.</p>
                    </div>
                </div>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href={GITHUB_URL} target="_blank" rel="noreferrer" onClick={() => posthog.capture('homepage_github_click', { location: 'setup' })}>
                            Get it on GitHub
                        </a>
                    </Button>
                </div>
                <p className="home-footnote">
                    Apache-2.0 licensed. Want it set up for your firm? Osas Inc installs, configures and supports
                    Syntext on your own infrastructure.{' '}
                    <a className="home-link" href="mailto:osas@osas-inc.com?subject=Syntext%20for%20our%20firm">Email me</a>.
                </p>
            </section>

            {/* Footer */}
            <footer className="home-footer">
                <span>© 2026 Osas Inc.</span>
            </footer>
        </div>
    );
};

export default Home;
