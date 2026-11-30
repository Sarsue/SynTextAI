import React, { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { Helmet } from 'react-helmet';
import './Home.css';
import { useUserContext } from './UserContext';
import { usePostHog } from './components/AnalyticsProvider';
import { Plus, Minus } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { billingEnabled, startCheckout } from './api';

interface Vertical {
    id: string;
    label: string;
    headline: string;
    documents: string[];
    /** Documents this industry never gets round to writing. Concrete beats
     *  "it writes documents": a practice manager recognises her own missing
     *  intake checklist and does not recognise a capability. */
    writes: string[];
    examples: { q: string; a: string }[];
}

const verticals: Vertical[] = [
    {
        id: 'healthcare',
        label: 'Healthcare',
        headline: 'Your staff gets answers. You focus on patients.',
        documents: ['Patient intake procedures', 'Billing & coding guides', 'HIPAA compliance policies', 'Treatment protocols', 'Insurance pre-auth checklists'],
        writes: ['A new-patient intake checklist', 'A one page infection control summary', 'A front-desk script for insurance questions'],
        examples: [
            { q: 'What is the pre-auth process for MRI scans?', a: 'Sourced from your Insurance Pre-Auth Policy, p.4' },
            { q: 'How do we handle a missed appointment fee?', a: 'Sourced from your Billing Procedures Manual, p.11' },
        ],
    },
    {
        id: 'accounting',
        label: 'Accounting',
        headline: 'Junior staff stop asking. Senior staff stop repeating.',
        documents: ['Client onboarding checklists', 'Filing deadline calendars', 'Compliance procedures', 'Engagement letter templates', 'Software SOPs'],
        writes: ['A year-end close checklist', 'A new-client onboarding brief', 'A one page guide to your filing deadlines'],
        examples: [
            { q: 'What documents do we need for a new corporate client?', a: 'Sourced from your Client Onboarding SOP, p.2' },
            { q: 'When is the T2 filing deadline for a December year-end?', a: 'Sourced from your Filing Deadlines Guide, p.7' },
        ],
    },
    {
        id: 'legal',
        label: 'Legal',
        headline: 'Find the precedent. Don\'t lose the billable hour.',
        documents: ['Matter intake procedures', 'Client communication standards', 'Filing deadlines & court rules', 'Billing & disbursement policies', 'Conflict check procedures'],
        writes: ['A matter intake checklist', 'A client onboarding letter', 'A one page summary of your billing policy'],
        examples: [
            { q: 'What is our conflict check process for new clients?', a: 'Sourced from your Intake Procedures Manual, p.3' },
            { q: 'What are the disbursement approval thresholds?', a: 'Sourced from your Billing Policy, p.9' },
        ],
    },
    {
        id: 'property',
        label: 'Property Management',
        headline: 'Your team handles it right the first time.',
        documents: ['Lease agreement templates', 'Maintenance request procedures', 'Tenant communication policies', 'Move-in / move-out checklists', 'Vendor contact directories'],
        writes: ['A move-out inspection checklist', 'A tenant welcome pack', 'A one page emergency contact sheet'],
        examples: [
            { q: 'What is the notice period required before a property inspection?', a: 'Sourced from your Tenant Policy Manual, p.6' },
            { q: 'Who do we call for emergency HVAC repairs?', a: 'Sourced from your Vendor Directory, p.1' },
        ],
    },
    {
        id: 'trades',
        label: 'Trades & HVAC',
        headline: 'Techs get answers in the field. You stop getting calls.',
        documents: ['Installation specifications', 'Warranty & service policies', 'Safety procedures', 'Equipment manuals', 'Quote & pricing guides'],
        writes: ['A pre-job safety checklist', 'A van stock list for a service call', 'A one page warranty summary for customers'],
        examples: [
            { q: 'What is the warranty period on Carrier heat pump installations?', a: 'Sourced from your Warranty Policy, p.2' },
            { q: 'What PPE is required for refrigerant handling?', a: 'Sourced from your Safety Procedures Manual, p.5' },
        ],
    },
    {
        id: 'insurance',
        label: 'Insurance',
        headline: 'Your agents look it up in seconds, not minutes.',
        documents: ['Product & coverage guides', 'Underwriting guidelines', 'Claims procedures', 'Compliance & licensing docs', 'Client communication scripts'],
        writes: ['A claims intake checklist', 'A one page coverage comparison', 'A renewal call script'],
        examples: [
            { q: 'What does our commercial general liability policy exclude?', a: 'Sourced from your Product Guide, p.14' },
            { q: 'What is the claims reporting window for property damage?', a: 'Sourced from your Claims Procedures, p.3' },
        ],
    },
    {
        id: 'manufacturing',
        label: 'Manufacturing',
        headline: 'Technicians get the fix. Machines stay running.',
        documents: ['Equipment manuals', 'Maintenance SOPs', 'Torque & spec sheets', 'Safety procedures', 'Troubleshooting guides'],
        writes: ['A shift handover checklist', 'A one page lockout/tagout summary', 'A preventive maintenance schedule'],
        examples: [
            { q: 'What is the torque spec for the drive shaft bolts on the CNC lathe?', a: 'Sourced from your Equipment Manual, p.22' },
            { q: 'What is the lockout/tagout procedure before servicing the conveyor motor?', a: 'Sourced from your Safety Procedures Manual, p.8' },
        ],
    },
];

const faqs = [
    {
        q: 'How is this different from searching a PDF?',
        a: 'Search requires you to know what to look for. Syntext lets staff ask questions in plain English and get a direct answer with the exact source cited, with no reading through results.',
    },
    {
        q: 'What file types do you support?',
        a: 'PDF, Word (.docx), text and Markdown. Drag them in. Anything Syntext writes comes back out as Word or PDF.',
    },
    {
        q: 'Can it write documents, or only answer questions?',
        a: 'Both. Describe the checklist, SOP or summary you need and it writes one from the documents already in your workspace, and tells you which ones it used. You edit it, download it as Word or PDF, and choose whether to add it to your knowledge base.',
    },
    {
        q: 'Does what it writes become an answer straight away?',
        a: 'No, and that is deliberate. A document it wrote answers nothing until you have read it and added it yourself. Otherwise its own writing would become its own source, and nobody reading an answer could tell the difference.',
    },
    {
        q: 'What happens when a policy is replaced?',
        a: 'Mark the old one as replaced by the new one. It stops appearing in answers immediately and stays on file, so nobody gets last year\'s rule quoted back at them. One click puts it back.',
    },
    {
        q: 'How accurate are the answers?',
        a: 'Syntext only answers from what is in your documents. If the answer is not there, it says so. Every answer includes a link to the source section so staff can verify.',
    },
    {
        q: 'How do I add my team?',
        a: 'Invite staff by email from inside the app. They click a link and they are in. No software to install.',
    },
    {
        q: 'Is my data private?',
        a: 'You run Syntext on your own server, and it sends us no telemetry, so we never see your data. The one thing that leaves your server is what Syntext sends to the language model that writes the answer: point it at a provider you trust, or run a local model so nothing leaves at all. Inside an install, documents are only accessible to your workspace.',
    },
    {
        q: 'What does it cost?',
        a: 'Syntext is free and open source under the Apache-2.0 license. You run it on your own server, so the only costs are your own hosting and whichever language-model provider you point it at. Want help getting it set up? Osas Inc offers setup and support.',
    },
];

const Home: React.FC = () => {
    const { darkMode } = useUserContext();
    const posthog = usePostHog();
    const [openFaqIndex, setOpenFaqIndex] = useState<number | null>(null);
    const [activeVertical, setActiveVertical] = useState<string>(verticals[0].id);

    // On the hosted deployment the server has Stripe configured, so the second
    // door is a real Subscribe button. On a self-hosted install it is off, and
    // that door stays a link to talk to us. One codebase, decided at runtime.
    const [canSubscribe, setCanSubscribe] = useState(false);
    useEffect(() => {
        billingEnabled().then(setCanSubscribe).catch(() => setCanSubscribe(false));
    }, []);

    const onSubscribe = async () => {
        posthog.capture('homepage_subscribe_click');
        try {
            const url = await startCheckout();
            window.location.href = url;
        } catch {
            // Fall back to the human path if checkout cannot start.
            window.location.href = 'https://osas-inc.com';
        }
    };

    const vertical = verticals.find(v => v.id === activeVertical)!;

    return (
        <div className={`home ${darkMode ? 'dark-mode' : ''}`}>
            <Helmet>
                <title>Syntext: The open source RAG for your documents</title>
                <meta name="description" content="Syntext is the open source RAG for your documents. Ask in plain English, get answers cited to the exact page, running entirely on your own server. Apache-2.0 licensed." />
            </Helmet>

            {/* Header */}
            <header className="home-header">
                <span className="home-logo">Syntext</span>
                <div className="home-header-actions">
                    <Link to="/login" className="home-link" onClick={() => posthog.capture('homepage_sign_in_click')}>
                        Sign in
                    </Link>
                    <Button asChild className="home-btn-primary">
                        <Link to="/signup" onClick={() => posthog.capture('homepage_get_started_click', { location: 'header' })}>
                            Sign up
                        </Link>
                    </Button>
                </div>
            </header>

            {/* Hero */}
            <section className="home-hero">
                <p className="home-label">The open source RAG</p>
                <h1 className="home-headline">
                    Own your answers.
                </h1>
                <p className="home-subtext">
                    Syntext is the open source RAG for your documents. Ask in plain English, get an answer cited to the exact page it came from, running entirely on your own server.<br />
                    No accounts you don't control. No telemetry. No rent.
                </p>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href="https://github.com/Sarsue/SynTextAI" target="_blank" rel="noreferrer" onClick={() => posthog.capture('homepage_github_click', { location: 'hero' })}>
                            Get it on GitHub
                        </a>
                    </Button>
                    <Button asChild variant="outline" className="home-btn-ghost home-btn-lg">
                        <Link to="/signup" onClick={() => posthog.capture('homepage_get_started_click', { location: 'hero' })}>
                            Try it now
                        </Link>
                    </Button>
                </div>
                <p className="home-price">
                    <strong>Free and open source.</strong> Apache-2.0 licensed.
                    <span className="home-price-meta">
                        Read every line of the code. Run it on your own server. Your documents stay yours.
                    </span>
                </p>

                {/* One line, where the objection actually lands. "We already use
                    ChatGPT" is the standard brush-off, and the answer is not a
                    feature block explaining a protocol nobody here has heard of.
                    It is a sentence and a link, for the minority who care. */}
                <p className="home-price-meta home-connect-line">
                    Already using Claude?{' '}
                    <Link
                        to="/connect"
                        className="home-link"
                        onClick={() => posthog.capture('homepage_connect_click')}
                    >
                        Connect it to your documents
                    </Link>.
                </p>
            </section>

            {/* The product, in the first screen. A real answer, from real
                documents, cited to the page it came from. Nobody buys software
                they have not seen, and every competitor shows theirs. */}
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

            {/* How it works */}
            <section className="home-section">
                <h2 className="home-section-heading">How it works</h2>
                <div className="home-steps">
                    {[
                        { n: '01', title: 'Bring your documents', body: 'Drag in your PDFs and Word files. Your SOPs, policy manuals and handbooks.' },
                        { n: '02', title: 'Invite your staff', body: 'Add team members by email. They get access immediately, no training required.' },
                        { n: '03', title: 'Staff get cited answers', body: 'Your team asks questions in plain English and gets answers with direct links to the source.' },
                        { n: '04', title: 'Ask for the ones you are missing', body: 'Describe a checklist or an SOP and Syntext writes it from your own documents. Edit it, download it as Word or PDF, and add it back when you are happy with it.' },
                    ].map(s => (
                        <div key={s.n} className="home-step">
                            <span className="home-step-n">{s.n}</span>
                            <h3 className="home-step-title">{s.title}</h3>
                            <p className="home-step-body">{s.body}</p>
                        </div>
                    ))}
                </div>
            </section>

            <div className="home-divider" />

            {/* Vertical selector */}
            <section className="home-section">
                <h2 className="home-section-heading">Built for your industry</h2>

                {/* Tabs */}
                <div className="home-vtabs" role="tablist">
                    {verticals.map(v => (
                        <Button
                            key={v.id}
                            variant="ghost"
                            role="tab"
                            aria-selected={activeVertical === v.id}
                            className={`home-vtab ${activeVertical === v.id ? 'home-vtab--active' : ''}`}
                            onClick={() => {
                                setActiveVertical(v.id);
                                posthog.capture('homepage_vertical_click', { vertical: v.id });
                            }}
                        >
                            {v.label}
                        </Button>
                    ))}
                </div>

                {/* Panel */}
                <div className="home-vpanel" role="tabpanel">
                    <div className="home-vpanel-left">
                        <p className="home-vpanel-headline">{vertical.headline}</p>
                        <p className="home-vpanel-label">Documents you'd upload</p>
                        <ul className="home-vpanel-docs">
                            {vertical.documents.map(d => <li key={d}>{d}</li>)}
                        </ul>
                        <p className="home-vpanel-label">Documents you'd ask it to write</p>
                        <ul className="home-vpanel-docs home-vpanel-writes">
                            {vertical.writes.map(d => <li key={d}>{d}</li>)}
                        </ul>
                    </div>
                    <div className="home-vpanel-right">
                        <p className="home-vpanel-label">Example questions your team asks</p>
                        <div className="home-vpanel-examples">
                            {vertical.examples.map(ex => (
                                <div key={ex.q} className="home-vexample">
                                    <p className="home-vexample-q">{ex.q}</p>
                                    <p className="home-vexample-a">{ex.a}</p>
                                </div>
                            ))}
                        </div>
                    </div>
                </div>
            </section>

            <div className="home-divider" />

            {/* Three things, each one shown rather than described. The grid
                of six one-line cards that was here said "cited answers" and
                "shared workspace" and left a stranger no wiser about what the
                product looks like. */}
            <section className="home-section">
                <h2 className="home-section-heading">Three things it does</h2>

                <div className="home-thing">
                    <div className="home-thing-text">
                        <span className="home-thing-n">01</span>
                        <h3>Answers, with the page attached</h3>
                        <p>
                            Staff ask in plain English. The answer comes back with the
                            figure and the page it came from.
                        </p>
                        <p className="home-thing-note">
                            Not in your documents? It says so instead of inventing one.
                        </p>
                    </div>
                    <div className="home-thing-shot">
                        <img
                            src="/product/answer.png"
                            alt="A cited answer about a cancellation fee, sourced to page 4 of the practice's intake procedure."
                            width={1200} height={1030} loading="lazy"
                        />
                    </div>
                </div>

                <div className="home-thing home-thing--reverse">
                    <div className="home-thing-text">
                        <span className="home-thing-n">02</span>
                        <h3>The documents you never got round to writing</h3>
                        <p>
                            Describe what you need. It writes one from the documents you
                            already have, and hands you a Word or PDF file.
                        </p>
                        <p className="home-thing-note">
                            Nothing it writes answers a question until you add it yourself.
                        </p>
                    </div>
                    <div className="home-thing-shot">
                        <img
                            src="/product/document.png"
                            alt="A front desk onboarding checklist written by SyntextAI, marked as written by AI, with Word and PDF buttons and the three source documents named."
                            width={1200} height={1260} loading="lazy"
                        />
                    </div>
                </div>

                <div className="home-thing">
                    <div className="home-thing-text">
                        <span className="home-thing-n">03</span>
                        <h3>One box. Ask, find, or write.</h3>
                        <p>
                            The same box does all three. If your staff can send a text
                            message, they can use it.
                        </p>
                        <p className="home-thing-note">
                            Replaced a policy? Mark the old one and it stops turning up.
                        </p>
                    </div>
                    <div className="home-thing-shot">
                        <img
                            src="/product/write.png"
                            alt="The composer with Ask, Find and Write, set to Write, with a request for a front desk onboarding checklist."
                            width={1200} height={478} loading="lazy"
                        />
                    </div>
                </div>
            </section>

            <div className="home-divider" />

            {/* Run it yourself */}
            <section className="home-section">
                <h2 className="home-section-heading">Run it yourself</h2>
                <p className="home-section-sub">Syntext is free and open source. Your organization runs it on its own server, so your documents never leave your infrastructure.</p>
                <div className="home-steps">
                    <div className="home-step">
                        <span className="home-step-n">01</span>
                        <h3 className="home-step-title">Clone and configure</h3>
                        <p className="home-step-body">Pull the repository, copy the example settings, and set a few values: a database password, a secret key, and your language-model provider's key.</p>
                    </div>
                    <div className="home-step">
                        <span className="home-step-n">02</span>
                        <h3 className="home-step-title">One command</h3>
                        <p className="home-step-body">Bring it up with Docker Compose. It builds the app, runs the database, and serves everything on one port. No Google, no Stripe, no outside accounts.</p>
                    </div>
                    <div className="home-step">
                        <span className="home-step-n">03</span>
                        <h3 className="home-step-title">Register and invite</h3>
                        <p className="home-step-body">Open it in a browser, create the first account, and invite your team by email. Everything stays on your server.</p>
                    </div>
                </div>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href="https://github.com/Sarsue/SynTextAI" target="_blank" rel="noreferrer" onClick={() => posthog.capture('homepage_github_click', { location: 'selfhost' })}>
                            Get it on GitHub
                        </a>
                    </Button>
                </div>
                <p className="home-footnote">
                    Apache-2.0 licensed, so you can use, modify and run it however you like.
                </p>
            </section>

            {/* Second door: the people who do not want to run a server. This is
                the business. It reads as an equal choice to self-hosting, not a
                footnote, because the open-source companies that actually make
                money route these two audiences deliberately. */}
            <section className="home-section">
                <h2 className="home-section-heading">Or have us run it for you</h2>
                <p className="home-section-sub">No server to manage, no setup to learn. We run Syntext for you, you sign up and start using it, and your documents stay on infrastructure you own. Cancel anytime.</p>
                <div className="home-actions">
                    {canSubscribe ? (
                        <Button className="home-btn-primary home-btn-lg" onClick={onSubscribe}>
                            Subscribe and start
                        </Button>
                    ) : (
                        <Button asChild className="home-btn-primary home-btn-lg">
                            <a href="https://osas-inc.com" target="_blank" rel="noreferrer" onClick={() => posthog.capture('homepage_consulting_click', { location: 'second_door' })}>
                                Have us set it up
                            </a>
                        </Button>
                    )}
                </div>
                <p className="home-footnote">
                    The software stays free and yours. You are paying for the setup and the
                    peace of mind, not for the right to use it.
                </p>
            </section>

            <div className="home-divider" />

            {/* Open source, in plain terms. AnythingLLM makes this a whole band,
                because for a RAG tool "you can read and run the code" is the
                trust story. No invented star counts or user totals here: only
                claims that are true. */}
            <section className="home-section">
                <p className="home-label">Apache-2.0 licensed. Built in the open.</p>
                <h2 className="home-section-heading">You don't rent your intelligence.</h2>
                <p className="home-section-sub">Syntext is open source, end to end. Read every line, change what you want, and run it on infrastructure you own. There is no hosted brain you depend on and no bill for the right to use it. Your documents and your answers are yours.</p>
                <div className="home-steps">
                    <div className="home-step">
                        <h3 className="home-step-title">Read the code</h3>
                        <p className="home-step-body">Every line is public. Audit how a document is read, how an answer is built, and where a citation comes from. Nothing is hidden behind a service.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">Run it anywhere</h3>
                        <p className="home-step-body">Your laptop, your server, your cloud. Point it at a model you host or a provider you trust. It reports nothing back to us, and your documents live on infrastructure you control.</p>
                    </div>
                    <div className="home-step">
                        <h3 className="home-step-title">Yours to keep</h3>
                        <p className="home-step-body">Apache-2.0 means you can use it, change it, and build on it, for your team or your product. No seat caps, no lock-in, no taking it away.</p>
                    </div>
                </div>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href="https://github.com/Sarsue/SynTextAI" target="_blank" rel="noreferrer" onClick={() => posthog.capture('homepage_github_click', { location: 'opensource' })}>
                            Star it on GitHub
                        </a>
                    </Button>
                </div>
            </section>

            <div className="home-divider" />

            {/* One signed section. Guru's homepage has a company behind it and
                no person on it; this is the one thing they cannot copy, and it
                costs a paragraph. Deliberately short: the product carries the
                page, this just says who is behind it. */}
            <section className="home-section home-section--narrow">
                <div className="home-note">
                    <p>
                        The tools that do this well start at a sales call and a five figure
                        contract. A twelve person practice is never getting either.
                    </p>
                    <p>
                        So I made Syntext free and open source. You run it on your own
                        server, it works on the files you already have, and nobody sends you
                        a bill. Email me and I will help you set it up.
                    </p>
                    <p className="home-note-sign">
                        Osas Igbinedion, who builds it and answers the email<br />
                        <a href="mailto:osas@osas-inc.com?subject=Syntext%20AI">
                            osas@osas-inc.com
                        </a>
                    </p>
                </div>
            </section>

            <div className="home-divider" />

            {/* FAQ */}
            <section className="home-section home-section--narrow">
                <h2 className="home-section-heading">Questions</h2>
                <div className="home-faq">
                    {faqs.map((item, idx) => {
                        const open = openFaqIndex === idx;
                        return (
                            <Button
                                key={item.q}
                                variant="ghost"
                                className={`home-faq-row h-auto items-start ${open ? 'open' : ''}`}
                                onClick={() => {
                                    setOpenFaqIndex(open ? null : idx);
                                    posthog.capture('homepage_faq_toggle', { index: idx });
                                }}
                            >
                                <span className="home-faq-q">{item.q}</span>
                                <span className="home-faq-icon">{open ? <Minus className="size-4" /> : <Plus className="size-4" />}</span>
                                {open && <p className="home-faq-a">{item.a}</p>}
                            </Button>
                        );
                    })}
                </div>
            </section>

            <div className="home-divider" />

            {/* Bottom CTA */}
            <section className="home-cta">
                <h2 className="home-cta-heading">Stop renting answers. Own them.</h2>
                <p className="home-cta-sub">
                    The open source RAG for your documents. Clone it, run it on your own server, and keep your data where it belongs.
                </p>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href="https://github.com/Sarsue/SynTextAI" target="_blank" rel="noreferrer" onClick={() => posthog.capture('homepage_github_click', { location: 'bottom' })}>
                            Get it on GitHub
                        </a>
                    </Button>
                    <Button asChild variant="outline" className="home-btn-ghost home-btn-lg">
                        <Link to="/signup" onClick={() => posthog.capture('homepage_get_started_click', { location: 'bottom' })}>
                            Try it now
                        </Link>
                    </Button>
                </div>
            </section>

            {/* Footer */}
            <footer className="home-footer">
                <span>© 2026 Osas Inc.</span>
            </footer>
        </div>
    );
};

export default Home;
