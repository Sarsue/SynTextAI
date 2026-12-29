import React, { useCallback } from 'react';
import { HashRouter as Router, Route, Routes, Navigate, useLocation, useParams } from 'react-router-dom';
import { useUserContext } from './UserContext';
import Home from './Home';
import Connect from './Connect';
import Auth, { AuthRef } from './Auth';
import Setup from './Setup';
import SignUp from './SignUp';
import ChangePassword from './ChangePassword';
import ResetPassword from './ResetPassword';
import Welcome from './Welcome';
import ChatApp from './components/ChatApp';
import SettingsPage from './components/SettingsPage';
import AcceptInvite from './components/AcceptInvite';
import OAuthConsent from './components/OAuthConsent';
import SelectOrganization from './components/SelectOrganization';
import DocumentPage from './components/DocumentPage';
import AnalyticsProvider from './components/AnalyticsProvider';
import { useT } from './i18n';

/**
 * Until somebody replaces a password another person chose for them (the owner's
 * starting password from .env), every page sends them to /change-password.
 */
const ForcePasswordChange: React.FC = () => {
    const { user } = useUserContext();
    const location = useLocation();
    if (user?.must_change_password && location.pathname !== '/change-password' && !location.pathname.startsWith('/reset-password/')) {
        return <Navigate to="/change-password" replace />;
    }
    return null;
};

/** Leaves the app for the developer guide, in the interface's language. */
const ToGuide: React.FC = () => {
    const { section } = useParams();
    const { language } = useT();
    React.useEffect(() => {
        window.location.replace(section ? `/docs/${language}/build#${section}` : `/docs/${language}`);
    }, [section, language]);
    return null;
};

const App: React.FC = () => {
    const { user, orgContext, authLoading, activeOrganizationId } = useUserContext();
    const authRef = React.useRef<AuthRef>(null);
    const { t } = useT();

    // Guards must not decide while the answer is still arriving.
    //
    // They read `user` and `orgContext` directly, both of which are null for the
    // first moments after a sign-in or sign-up: Firebase reports the account,
    // then the backend registers it, then the organization resolves. In that
    // window every guarded route redirected somewhere, and the redirect target
    // redirected back as the next value landed — the bounce. Two states are
    // "still loading", not "no":
    //
    //   authLoading                         Firebase and registration in flight
    //   activeOrganizationId && !orgContext an organization is chosen, its
    //                                       context has not arrived yet
    //
    // The second only with somebody signed in. The browser remembers the
    // organization after a session expires, and nothing loads its context for
    // nobody, so without `user` here every guarded page said "Loading..." for
    // ever instead of asking them to sign in (2026-12-13).
    const resolving = authLoading || (user != null && activeOrganizationId != null && !orgContext);

    const waiting = (
        <div className="auth-page">
            <span className="auth-loading">{t('Loading...')}</span>

        </div>
    );

    /** Render `element` once we know who the user is, rather than guessing. */
    const requireUser = (element: React.ReactNode) => {
        if (resolving) return waiting;
        return user ? <>{element}</> : <Navigate to="/login" replace />;
    };

    return (
            <AnalyticsProvider config={{
                userId: user?.id != null ? String(user.id) : undefined,
                debugMode: import.meta.env.DEV,
            }}>
                <Router>
                    <div className="app-container">
                        <ForcePasswordChange />
                        <Routes>
                        <Route path="/" element={<Home />} />
                        {/* Public on purpose. Half its job is answering "does
                            this work with the AI we already use" for somebody
                            who has not signed up yet. */}
                        <Route path="/connect" element={<Connect />} />
                        {/* The guide is the server's own page (api/guide.py). These
                            are its addresses from its first day, 2026-12-12. */}
                        <Route path="/docs" element={<ToGuide />} />
                        <Route path="/docs/:section" element={<ToGuide />} />
                        <Route path="/login" element={<Auth ref={authRef} />} />
                        <Route path="/setup" element={<Setup />} />
                        {/* Its own route, not a mode on the sign-in page.
                            Signing in enters a company you belong to; signing
                            up creates one you own. Sharing a screen meant an
                            already-signed-in person saw only a sign out button
                            and could not reach sign up at all. */}
                        <Route path="/signup" element={<SignUp />} />
                        {/* Open to anyone holding the link: they cannot sign in yet. */}
                        <Route path="/reset-password/:token" element={<ResetPassword />} />
                        <Route path="/change-password" element={requireUser(<ChangePassword />)} />
                        {/* Which tenant am I in? Auto-resolves and skips itself
                            when the user belongs to exactly one organization. */}
                        <Route
                            path="/select-organization"
                            element={requireUser(<SelectOrganization />)}
                        />
                        <Route path="/welcome" element={requireUser(<Welcome />)} />
                        <Route
                            path="/chat"
                            element={
                                resolving ? waiting : user ? (
                                    // Entitlement belongs to the active organization,
                                    // never to the individual. Staff have no subscription
                                    // of their own and were previously bounced to
                                    // /settings, which is what forced them through trial
                                    // signup for a company that already pays.
                                    // No organization chosen yet, so ask first.
                                    !orgContext ? (
                                        <Navigate to="/select-organization" replace />
                                    ) : orgContext.entitled ? (
                                        <ChatApp
                                            user={user}
                                            onLogout={() => authRef.current?.logOut()}
                                        />
                                    ) : (
                                        <Navigate to="/settings" replace />
                                    )
                                ) : (
                                    <Navigate to="/login" replace />
                                )
                            }
                        />
                        {/* Two routes, not one optional parameter: the bare
                            /settings still works for every existing link, and
                            /settings/team is what the workspace selector and a
                            bookmark point at. */}
                        <Route
                            path="/settings/:section"
                            element={
                                resolving
                                    ? waiting
                                    : user
                                        ? <SettingsPage user={user} />
                                        : <Navigate to="/login" replace />
                            }
                        />
                        <Route
                            path="/settings"
                            element={
                                resolving
                                    ? waiting
                                    : user
                                        ? <SettingsPage user={user} />
                                        : <Navigate to="/login" replace />
                            }
                        />

                        {/* Behind requireUser, so an unauthenticated person is
                            sent to sign in and lands back here. Approving is a
                            decision only a signed-in person can make. */}
                        <Route path="/oauth/consent" element={requireUser(<OAuthConsent />)} />

                        {/* A citation with an address. Everywhere else the
                            viewer opens from React state, which only works for
                            a reader already inside a conversation. Any surface
                            where a citation is text rather than a click -- MCP,
                            Teams, WhatsApp, an emailed answer -- needs a URL,
                            and they can all use this one.

                            Behind requireUser: the link is a reference, not a
                            grant, and the storage URL is still minted per
                            request after the workspace check. The page is
                            optional so a link to a whole document is still a
                            link. */}
                        <Route path="/doc/:fileId/:page" element={requireUser(<DocumentPage />)} />
                        <Route path="/doc/:fileId" element={requireUser(<DocumentPage />)} />

                        <Route path="/invite/:token" element={<AcceptInvite />} />
                        <Route path="*" element={<Navigate to="/" />} />
                    </Routes>
                    </div>
                </Router>
            </AnalyticsProvider>
    );
};

// Use Auth component directly with ref

export default App;
