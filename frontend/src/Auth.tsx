import React, {
  useEffect,
  useState,
  useImperativeHandle,
  forwardRef,
  useCallback,
  useRef,
} from 'react';
import { useNavigate } from 'react-router-dom';
import { useToast } from './contexts/ToastContext';
import { useUserContext } from './UserContext';
import { useAnalytics } from './hooks/useAnalytics';
import { Button } from '@/components/ui/button';
import { installState } from './api';
import ForgotPassword from './components/ForgotPassword';
import { useT } from './i18n';

export interface AuthRef {
  logOut: () => Promise<void>;
}

interface AuthProps {}

const Auth = forwardRef<AuthRef, AuthProps>((props, ref) => {
  const navigate = useNavigate();
  const { user, subscriptionStatus, authLoading, login, logout } = useUserContext();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [isSigningIn, setIsSigningIn] = useState(false);
  const { addToast } = useToast();
  const { t } = useT();

  // Who invited them, if they got here from an invite. AcceptInvite parks the
  // token and sends them here to sign in; naming the company keeps the heading
  // honest for someone joining a team rather than starting one.
  const [invitedTo, setInvitedTo] = useState<string | null>(null);
  const [hasPendingInvite, setHasPendingInvite] = useState(false);

  // A fresh install has no account to sign in to yet: point to the setup link
  // (Setup.tsx) instead of showing a form nobody can use.
  const [needsSetup, setNeedsSetup] = useState(false);
  const [canEmail, setCanEmail] = useState(false);
  const [forgot, setForgot] = useState(false);
  useEffect(() => {
    installState().then(state => { setNeedsSetup(state.needsSetup); setCanEmail(state.canEmail); });
  }, []);

  useEffect(() => {
    const token = sessionStorage.getItem('pending_invite_token');
    if (!token) return;
    setHasPendingInvite(true);
    fetch(`/api/v1/workspaces/invites/${token}`)
      .then(res => (res.ok ? res.json() : null))
      .then(info => {
        const name = info?.organization_name || info?.workspace_name;
        if (name) setInvitedTo(name);
      })
      .catch(() => undefined);
  }, []);

  const isLoggingOut = useRef(false);
  const { reset: resetAnalytics } = useAnalytics();

  // Redirect a signed-in person to where they belong. A pending invite takes
  // priority, otherwise the organization chooser (which forwards to chat when
  // there is only one) decides.
  useEffect(() => {
    if (!authLoading && user && subscriptionStatus !== null) {
      const pendingInviteToken = sessionStorage.getItem('pending_invite_token');
      if (pendingInviteToken) {
        sessionStorage.removeItem('pending_invite_token');
        navigate(`/invite/${pendingInviteToken}`, { replace: true });
        return;
      }
      navigate('/select-organization', { replace: true });
    }
  }, [user, subscriptionStatus, authLoading, navigate]);

  const handleSignIn = useCallback(async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSigningIn) return;
    setIsSigningIn(true);
    try {
      await login(email.trim(), password);
      // Navigation is handled by the effect above once the user is set.
    } catch (err) {
      addToast(err instanceof Error ? err.message : t('Could not sign in.'), 'error');
    } finally {
      setIsSigningIn(false);
    }
  }, [email, password, isSigningIn, login, addToast, t]);

  const logOut = useCallback(async () => {
    if (isLoggingOut.current) return;
    isLoggingOut.current = true;
    try {
      // The server revokes the session and clears the cookie; clear the local
      // conveniences too so a refresh does not re-enter the previous account's
      // organization.
      await logout();
      sessionStorage.clear();
      localStorage.removeItem('active_organization_id');
      resetAnalytics();
      window.location.href = '/login';
    } catch (error) {
      console.error('[Logout] Error:', error);
      isLoggingOut.current = false;
      window.location.href = '/login';
    }
  }, [logout, resetAnalytics]);

  useImperativeHandle(ref, () => ({ logOut }), [logOut]);

  if (authLoading) {
    return <div className="auth-page"><span className="auth-loading">{t('Loading...')}</span></div>;
  }

  if (needsSetup && !user) {
    return (
      <div className="auth-page">
        <div className="auth-card">
          <h1 className="auth-title">Syntext</h1>
          <p className="auth-sub">{t('This install is not set up yet.')}</p>
          <p className="auth-hint">
            {t('Open the setup link that was printed when Syntext started.')}
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="auth-page">
      {!user && forgot ? (
        <ForgotPassword email={email} canEmail={canEmail} onBack={() => setForgot(false)} />
      ) : !user ? (
        <div className="auth-card">
          <h1 className="auth-title">Syntext</h1>
          <p className="auth-sub">
            {hasPendingInvite
              ? (invitedTo ? t('Sign in to join {name}.', { name: invitedTo }) : t('Sign in to join your team.'))
              : t('Sign in to your account.')}
          </p>
          <form className="auth-form" onSubmit={handleSignIn}>
            <input
              className="auth-input"
              type="email"
              placeholder={t('Email')}
              value={email}
              onChange={e => setEmail(e.target.value)}
              autoComplete="email"
              required
            />
            <input
              className="auth-input"
              type="password"
              placeholder={t('Password')}
              value={password}
              onChange={e => setPassword(e.target.value)}
              autoComplete="current-password"
              required
            />
            <Button type="submit" className="w-full" disabled={isSigningIn}>
              {isSigningIn ? t('Signing in...') : t('Sign in')}
            </Button>
          </form>
          <p className="auth-hint">
            <button type="button" className="auth-link" onClick={() => setForgot(true)}>{t('Forgot password?')}</button>
          </p>
          {/* Accounts are by invitation, so this is how an invited person who
              has never signed in gets one. It used to hide exactly when they
              arrived from an invite link, which left them no way in. */}
          <p className="auth-hint">
            {hasPendingInvite ? t('New to Syntext?') : t('Were you invited?')}{' '}
            <button type="button" className="auth-link" onClick={() => navigate('/signup')}>
              {t('Create your account')}
            </button>
          </p>
        </div>
      ) : (
        <Button onClick={logOut} disabled={isLoggingOut.current}>
          {isLoggingOut.current ? t('Signing out...') : t('Sign out')}

        </Button>
      )}
    </div>
  );
});

export default Auth;
