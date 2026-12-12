import React, { useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Helmet } from 'react-helmet';
import './Home.css';
import { useUserContext } from './UserContext';
import { usePostHog } from './components/AnalyticsProvider';
import { Button } from '@/components/ui/button';
import { installNeedsSetup } from './api';
import HomeDemo from './components/HomeDemo';
import { LANGUAGES, N_, setInterfaceLanguage, useT } from './i18n';

const RELEASES = 'https://github.com/Sarsue/SynTextAI/releases/latest/download';
const DOWNLOADS = [
    { os: 'mac', label: N_('Download for Mac'), url: `${RELEASES}/Syntext-mac.zip` },
    { os: 'windows', label: N_('Download for Windows'), url: `${RELEASES}/Syntext.exe` },
    { os: 'linux', label: N_('Download for Linux'), url: `${RELEASES}/syntext-linux-amd64.tar.gz` },
];

// Logo paths from Simple Icons (CC0); Windows is drawn here.
const OS_ICON_PATHS: Record<string, string> = {
    mac: 'M12.152 6.896c-.948 0-2.415-1.078-3.96-1.04-2.04.027-3.91 1.183-4.961 3.014-2.117 3.675-.546 9.103 1.519 12.09 1.013 1.454 2.208 3.09 3.792 3.039 1.52-.065 2.09-.987 3.935-.987 1.831 0 2.35.987 3.96.948 1.637-.026 2.676-1.48 3.676-2.948 1.156-1.688 1.636-3.325 1.662-3.415-.039-.013-3.182-1.221-3.22-4.857-.026-3.04 2.48-4.494 2.597-4.559-1.429-2.09-3.623-2.324-4.39-2.376-2-.156-3.675 1.09-4.61 1.09zM15.53 3.83c.843-1.012 1.4-2.427 1.245-3.83-1.207.052-2.662.805-3.532 1.818-.78.896-1.454 2.338-1.273 3.714 1.338.104 2.715-.688 3.559-1.701',
    windows: 'M0 0h11.377v11.372H0zm12.623 0H24v11.372H12.623zM0 12.623h11.377V24H0zm12.623 0H24V24H12.623z',
    android: 'M18.4395 5.5586c-.675 1.1664-1.352 2.3318-2.0274 3.498-.0366-.0155-.0742-.0286-.1113-.043-1.8249-.6957-3.484-.8-4.42-.787-1.8551.0185-3.3544.4643-4.2597.8203-.084.0332-.1673.0697-.2499.1054L5.3237 5.5586a.4087.4087 0 00-.5605-.1484.4078.4078 0 00-.1484.5566L6.5885 9.373C4.0207 10.8338 2.1717 13.5024 2 16.6406h20c-.1717-3.1382-2.0208-5.8068-4.5885-7.2675l1.9737-3.4059a.4078.4078 0 00-.1484-.5566.4087.4087 0 00-.5605.1484zM7.4943 12.7041a.8333.8333 0 11-.0018 1.6666.8333.8333 0 01.0018-1.6666zm9.0115 0a.8333.8333 0 11-.0018 1.6666.8333.8333 0 01.0018-1.6666z',
    linux: 'M12.504 0c-.155 0-.315.008-.48.021-4.226.333-3.105 4.807-3.17 6.298-.076 1.092-.3 1.953-1.05 3.02-.885 1.051-2.127 2.75-2.716 4.521-.278.832-.41 1.684-.287 2.489a.424.424 0 00-.11.135c-.26.268-.45.6-.663.839-.199.199-.485.267-.797.4-.313.136-.658.269-.864.68-.09.189-.136.394-.132.602 0 .199.027.4.055.536.058.399.116.728.04.97-.249.68-.28 1.145-.106 1.484.174.334.535.47.94.601.81.2 1.91.135 2.774.6.926.466 1.866.67 2.616.47.526-.116.97-.464 1.208-.946.587-.003 1.23-.269 2.26-.334.699-.058 1.574.267 2.577.2.025.134.063.198.114.333l.003.003c.391.778 1.113 1.132 1.884 1.071.771-.06 1.592-.536 2.257-1.306.631-.765 1.683-1.084 2.378-1.503.348-.199.629-.469.649-.853.023-.4-.2-.811-.714-1.376v-.097l-.003-.003c-.17-.2-.25-.535-.338-.926-.085-.401-.182-.786-.492-1.046h-.003c-.059-.054-.123-.067-.188-.135a.357.357 0 00-.19-.064c.431-1.278.264-2.55-.173-3.694-.533-1.41-1.465-2.638-2.175-3.483-.796-1.005-1.576-1.957-1.56-3.368.026-2.152.236-6.133-3.544-6.139zm.529 3.405h.013c.213 0 .396.062.584.198.19.135.33.332.438.533.105.259.158.459.166.724 0-.02.006-.04.006-.06v.105a.086.086 0 01-.004-.021l-.004-.024a1.807 1.807 0 01-.15.706.953.953 0 01-.213.335.71.71 0 00-.088-.042c-.104-.045-.198-.064-.284-.133a1.312 1.312 0 00-.22-.066c.05-.06.146-.133.183-.198.053-.128.082-.264.088-.402v-.02a1.21 1.21 0 00-.061-.4c-.045-.134-.101-.2-.183-.333-.084-.066-.167-.132-.267-.132h-.016c-.093 0-.176.03-.262.132a.8.8 0 00-.205.334 1.18 1.18 0 00-.09.4v.019c.002.089.008.179.02.267-.193-.067-.438-.135-.607-.202a1.635 1.635 0 01-.018-.2v-.02a1.772 1.772 0 01.15-.768c.082-.22.232-.406.43-.533a.985.985 0 01.594-.2zm-2.962.059h.036c.142 0 .27.048.399.135.146.129.264.288.344.465.09.199.14.4.153.667v.004c.007.134.006.2-.002.266v.08c-.03.007-.056.018-.083.024-.152.055-.274.135-.393.2.012-.09.013-.18.003-.267v-.015c-.012-.133-.04-.2-.082-.333a.613.613 0 00-.166-.267.248.248 0 00-.183-.064h-.021c-.071.006-.13.04-.186.132a.552.552 0 00-.12.27.944.944 0 00-.023.33v.015c.012.135.037.2.08.334.046.134.098.2.166.268.01.009.02.018.034.024-.07.057-.117.07-.176.136a.304.304 0 01-.131.068 2.62 2.62 0 01-.275-.402 1.772 1.772 0 01-.155-.667 1.759 1.759 0 01.08-.668 1.43 1.43 0 01.283-.535c.128-.133.26-.2.418-.2zm1.37 1.706c.332 0 .733.065 1.216.399.293.2.523.269 1.052.468h.003c.255.136.405.266.478.399v-.131a.571.571 0 01.016.47c-.123.31-.516.643-1.063.842v.002c-.268.135-.501.333-.775.465-.276.135-.588.292-1.012.267a1.139 1.139 0 01-.448-.067 3.566 3.566 0 01-.322-.198c-.195-.135-.363-.332-.612-.465v-.005h-.005c-.4-.246-.616-.512-.686-.71-.07-.268-.005-.47.193-.6.224-.135.38-.271.483-.336.104-.074.143-.102.176-.131h.002v-.003c.169-.202.436-.47.839-.601.139-.036.294-.065.466-.065zm2.8 2.142c.358 1.417 1.196 3.475 1.735 4.473.286.534.855 1.659 1.102 3.024.156-.005.33.018.513.064.646-1.671-.546-3.467-1.089-3.966-.22-.2-.232-.335-.123-.335.59.534 1.365 1.572 1.646 2.757.13.535.16 1.104.021 1.67.067.028.135.06.205.067 1.032.534 1.413.938 1.23 1.537v-.043c-.06-.003-.12 0-.18 0h-.016c.151-.467-.182-.825-1.065-1.224-.915-.4-1.646-.336-1.77.465-.008.043-.013.066-.018.135-.068.023-.139.053-.209.064-.43.268-.662.669-.793 1.187-.13.533-.17 1.156-.205 1.869v.003c-.02.334-.17.838-.319 1.35-1.5 1.072-3.58 1.538-5.348.334a2.645 2.645 0 00-.402-.533 1.45 1.45 0 00-.275-.333c.182 0 .338-.03.465-.067a.615.615 0 00.314-.334c.108-.267 0-.697-.345-1.163-.345-.467-.931-.995-1.788-1.521-.63-.4-.986-.87-1.15-1.396-.165-.534-.143-1.085-.015-1.645.245-1.07.873-2.11 1.274-2.763.107-.065.037.135-.408.974-.396.751-1.14 2.497-.122 3.854a8.123 8.123 0 01.647-2.876c.564-1.278 1.743-3.504 1.836-5.268.048.036.217.135.289.202.218.133.38.333.59.465.21.201.477.335.876.335.039.003.075.006.11.006.412 0 .73-.134.997-.268.29-.134.52-.334.74-.4h.005c.467-.135.835-.402 1.044-.7zm2.185 8.958c.037.6.343 1.245.882 1.377.588.134 1.434-.333 1.791-.765l.211-.01c.315-.007.577.01.847.268l.003.003c.208.199.305.53.391.876.085.4.154.78.409 1.066.486.527.645.906.636 1.14l.003-.007v.018l-.003-.012c-.015.262-.185.396-.498.595-.63.401-1.746.712-2.457 1.57-.618.737-1.37 1.14-2.036 1.191-.664.053-1.237-.2-1.574-.898l-.005-.003c-.21-.4-.12-1.025.056-1.69.176-.668.428-1.344.463-1.897.037-.714.076-1.335.195-1.814.12-.465.308-.797.641-.984l.045-.022zm-10.814.049h.01c.053 0 .105.005.157.014.376.055.706.333 1.023.752l.91 1.664.003.003c.243.533.754 1.064 1.189 1.637.434.598.77 1.131.729 1.57v.006c-.057.744-.48 1.148-1.125 1.294-.645.135-1.52.002-2.395-.464-.968-.536-2.118-.469-2.857-.602-.369-.066-.61-.2-.723-.4-.11-.2-.113-.602.123-1.23v-.004l.002-.003c.117-.334.03-.752-.027-1.118-.055-.401-.083-.71.043-.94.16-.334.396-.4.69-.533.294-.135.64-.202.915-.47h.002v-.002c.256-.268.445-.601.668-.838.19-.201.38-.336.663-.336zm7.159-9.074c-.435.201-.945.535-1.488.535-.542 0-.97-.267-1.28-.466-.154-.134-.28-.268-.373-.335-.164-.134-.144-.333-.074-.333.109.016.129.134.199.2.096.066.215.2.36.333.292.2.68.467 1.167.467.485 0 1.053-.267 1.398-.466.195-.135.445-.334.648-.467.156-.136.149-.267.279-.267.128.016.034.134-.147.332a8.097 8.097 0 01-.69.468zm-1.082-1.583V5.64c-.006-.02.013-.042.029-.05.074-.043.18-.027.26.004.063 0 .16.067.15.135-.006.049-.085.066-.135.066-.055 0-.092-.043-.141-.068-.052-.018-.146-.008-.163-.065zm-.551 0c-.02.058-.113.049-.166.066-.047.025-.086.068-.14.068-.05 0-.13-.02-.136-.068-.01-.066.088-.133.15-.133.08-.031.184-.047.259-.005.019.009.036.03.03.05v.02h.003z',
};

// Where each install step happens, with its logo. iPhone uses the Apple logo.
const SERVER_OSES = [
    { os: 'mac', label: 'Mac' }, { os: 'windows', label: 'Windows' }, { os: 'linux', label: 'Linux' },
];
const DEVICE_OSES = [
    { os: 'mac', label: 'iPhone' }, { os: 'android', label: 'Android' }, ...SERVER_OSES,
];

function OsRow({ items }: { items: { os: string; label: string }[] }) {
    return (
        <ul className="home-chips home-os-row">
            {items.map(i => (
                <li key={i.label} className="home-chip home-os-chip"><OsIcon os={i.os} />{i.label}</li>
            ))}
        </ul>
    );
}

function OsIcon({ os }: { os: string }) {
    return (
        <svg className="home-os-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path fill="currentColor" d={OS_ICON_PATHS[os]} />
        </svg>
    );
}
// What it supports (Osas, 2026-12-10): plain lists, only what the code does.
// Files: SUPPORTED_EXTENSIONS in api/ingestion, plus links (links.py).
// Languages: the interface locales in src/i18n/locales, plus English.
// Capabilities: a note marks what is optional or not built yet.
const SUPPORT = [
    {
        title: N_('Files'),
        items: [N_('PDF and scans'), 'Word', N_('Excel and CSV'), N_('Markdown and text'), 'MP3, M4A, WAV', 'MP4, MOV, WebM', N_('YouTube links'), N_('Web pages')],
    },
    {
        title: N_('Languages'),
        // By their own names, so people find theirs whatever the page is in.
        items: LANGUAGES.map(l => l.name),
    },
    {
        title: N_('Capabilities'),
        // Tools (Osas, 2026-12-12): shown as a capability. Write and Tidy are
        // built-in tools (api/builtin); add-ons add more to the same menu.
        items: [N_('Questions and answers'), N_('Cited sources'), N_('Write documents from your files'), N_('Tools, like tidying a spreadsheet'), N_('Your own tools'), N_('Privacy filter'), N_('Hybrid search'), N_('Reranking (optional)'), N_('Speech to text'), N_('Text to speech (next)')],
    },
];

const CONTACT_MAIL = 'mailto:osas@osas-inc.com?subject=Syntext';
const SUPPORT_MAIL = 'mailto:osas@osas-inc.com?subject=Supporting%20Syntext';

const GITHUB_URL = 'https://github.com/Sarsue/SynTextAI';

// GitHub (Osas, 2026-12-11): "a product isn't a code base", so the way in is
// the download. GitHub appears once, low on the page, for people who want to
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
                <title>Syntext: Ask anything. In any language.</title>
                <meta name="description" content="Ask anything, in any language, across all your company's documents. Every answer shows where it came from. Free, open source and self-hosted." />
            </Helmet>

            {/* Header */}
            <header className="home-header">
                <span className="home-logo">Syntext</span>
                <div className="home-header-actions">
                    <select className="home-language" value={language} aria-label={t('Interface language')}
                        onChange={e => void setInterfaceLanguage(e.target.value)}>
                        {LANGUAGES.map(l => <option key={l.code} value={l.code}>{l.name}</option>)}
                    </select>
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
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href="#download" onClick={(e) => {
                            e.preventDefault();
                            document.getElementById('download')?.scrollIntoView({ behavior: 'smooth' });
                            posthog.capture('homepage_download_jump');
                        }}>
                            {t('Download Syntext')}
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

            <section className="home-section">
                <h2 className="home-section-heading">{t('What it supports')}</h2>
                <div className="home-steps home-steps--three">
                    {SUPPORT.map(group => (
                        <div key={group.title} className="home-step">
                            <h3 className="home-step-title">{t(group.title)}</h3>
                            <ul className="home-chips">
                                {group.items.map(item => <li key={item} className="home-chip">{t(item)}</li>)}
                            </ul>
                        </div>
                    ))}
                </div>
            </section>

            <div className="home-divider" />

            {/* Install once, use it everywhere (Osas, 2026-12-12): one download
                on one computer or server (launcher/, published by
                .github/workflows/launcher.yml, does what start.sh does), then
                everyone opens it in a browser and pins it (manifest.json,
                public/service-worker.js). Not signed yet; README says how to
                get past the first-open warning. */}
            <section className="home-section" id="download">
                <h2 className="home-section-heading">{t('Install once. Use it on every device.')}</h2>
                <div className="home-steps home-steps--three">
                    {[
                        { title: N_('1. Download'), body: N_('Install Syntext on one computer or server. For a team, we recommend a Linux server or virtual machine.'), oses: SERVER_OSES },
                        { title: N_('2. Open'), body: N_('It opens in your browser. Set up your company and invite your team.'), oses: null },
                        { title: N_('3. Pin'), body: N_('Everyone opens it in their browser and pins it to their phone or computer, like an app.'), oses: DEVICE_OSES },
                    ].map(step => (
                        <div key={step.title} className="home-step">
                            <h3 className="home-step-title">{t(step.title)}</h3>
                            <p className="home-step-body">{t(step.body)}</p>
                            {step.oses && <OsRow items={step.oses} />}
                        </div>
                    ))}
                </div>
                <div className="home-actions home-actions--start">
                    {DOWNLOADS.map(d => (
                        <Button key={d.os} asChild variant="outline" className="home-btn-outline home-btn-lg">
                            <a href={d.url} onClick={() => posthog.capture('homepage_download_click', { os: d.os })}>
                                <OsIcon os={d.os} />
                                {t(d.label)}
                            </a>
                        </Button>
                    ))}
                </div>
                <p className="home-footnote">{t('Needs Docker Desktop, which is free.')}</p>
            </section>

            <div className="home-divider" />

            <section className="home-section">
                <h2 className="home-section-heading">{t('Make it yours.')}</h2>
                <p className="home-section-sub">
                    {t('Syntext is open source. Add your own tools to the Tools menu, connect your own apps, or run it as a service for others.')}
                </p>
                <div className="home-actions">
                    <Button asChild className="home-btn-primary home-btn-lg">
                        <a href={`/docs/${language}`} onClick={() => posthog.capture('homepage_docs_click')}>
                            {t('Read the guide')}
                        </a>
                    </Button>
                    <Button asChild variant="outline" className="home-btn-outline home-btn-lg">
                        <a href={GITHUB_URL} onClick={() => posthog.capture('homepage_github_click')}>
                            {t('View on GitHub')}
                        </a>
                    </Button>
                </div>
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
            </section>

            {/* Footer */}
            <footer className="home-footer">
                <span>Apache-2.0 licensed. Built by Osas Inc. © 2026 Osas Inc.</span>
            </footer>
        </div>
    );
};

export default Home;
