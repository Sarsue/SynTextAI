import React, { useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Helmet } from 'react-helmet';
import './Home.css';
import { useUserContext } from './UserContext';
import { usePostHog } from './components/AnalyticsProvider';
import { Button } from '@/components/ui/button';
import { installNeedsSetup } from './api';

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
                <title>Syntext: Answers from your documents, on your own server</title>
                <meta name="description" content="Syntext is the open source RAG for your documents. Ask in natural language, get answers cited to the exact page, running entirely on your own server. Apache-2.0 licensed." />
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

            {/* Hero: the problem and the answer, in one screen. Simple on
                purpose: no feature tour, no industry tabs. What it solves, where
                it runs, what it needs, how to start. */}
            <section className="home-hero">
                <p className="home-label">Free and open source</p>
                <h1 className="home-headline">
                    Answers from your documents. On your own server.
                </h1>
                <p className="home-subtext">
                    Your team asks in natural language and gets the answer with the page it came from.
                    Syntext runs on your infrastructure with the AI model you choose, so your documents never leave.
                </p>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href={GITHUB_URL} target="_blank" rel="noreferrer" onClick={() => posthog.capture('homepage_github_click', { location: 'hero' })}>
                            Get it on GitHub
                        </a>
                    </Button>
                </div>
                {/* True as of the code: meaning search uses a multilingual
                    embedding model by default (Qwen3), the exact-word search is
                    Postgres 'english', and the answer is the chosen model's. */}
                <p className="home-footnote">
                    Works in the languages your AI model supports. Each person chooses their answer language
                    in Settings. Exact-word search is tuned for English.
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

            <section className="home-section">
                <h2 className="home-section-heading">Yours, end to end.</h2>
                <div className="home-steps home-steps--three">
                    <div className="home-step">
                        <h3 className="home-step-title">Your infrastructure</h3>
                        <p className="home-step-body">Runs on your server or your cloud. Documents are stored and read there, and nothing is sent to us.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">Your model</h3>
                        <p className="home-step-body">Use any OpenAI-compatible model: a provider you trust, or one you run yourself with Ollama or vLLM.</p>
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
                <h2 className="home-section-heading">What you need</h2>
                <p className="home-section-sub">
                    Reading PDFs is the heavy part. Syntext pulls out text, tables and scanned pages on your own
                    server instead of sending them to an outside service, and a large document takes about 3 GB of
                    memory while it is read.
                </p>
                <div className="home-steps home-steps--three">
                    <div className="home-step">
                        <h3 className="home-step-title">8 GB memory</h3>
                        <p className="home-step-body">4 GB for reading documents, the rest for the app and its database. 16 GB is comfortable.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">4 CPU cores</h3>
                        <p className="home-step-body">2 will work. More cores read new documents faster. No GPU needed.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">30 GB disk</h3>
                        <p className="home-step-body">For building the app and its models the first time, plus room for your documents.</p>
                    </div>
                </div>
                <p className="home-footnote">
                    Running the AI model on the same machine, with Ollama for example? Add what that model needs on top.
                </p>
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
                    Apache-2.0 licensed. Want help setting it up?{' '}
                    <a className="home-link" href="mailto:osas@osas-inc.com?subject=Syntext%20setup">Email me</a>.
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
