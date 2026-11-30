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
import { registrationOpen } from './api';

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

  // Who invited them, if they got here from an invite. AcceptInvite parks the
  // token and sends them here to sign in; naming the company keeps the heading
  // honest for someone joining a team rather than starting one.
  const [invitedTo, setInvitedTo] = useState<string | null>(null);
  const [hasPendingInvite, setHasPendingInvite] = useState(false);

  // When sign-up is closed (an invite-only instance), the "Need an account?"
  // link hides, so an uninvited visitor is not pointed at a form that refuses
  // them. Defaults open so a self-hosted install always shows it.
  const [signupOpen, setSignupOpen] = useState(true);
  useEffect(() => {
    registrationOpen().then(setSignupOpen).catch(() => setSignupOpen(true));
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
      addToast(err instanceof Error ? err.message : 'Could not sign in.', 'error');
    } finally {
      setIsSigningIn(false);
    }
  }, [email, password, isSigningIn, login, addToast]);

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
    return <div className="auth-page"><span className="auth-loading">Loading...</span></div>;
  }

  return (
    <div className="auth-page">
      {!user ? (
        <div className="auth-card">
          <h1 className="auth-title">Syntext</h1>
          <p className="auth-sub">
            {hasPendingInvite
              ? (invitedTo ? `Sign in to join ${invitedTo}.` : 'Sign in to join your team.')
              : 'Sign in to your account.'}
          </p>
          <form className="auth-form" onSubmit={handleSignIn}>
            <input
              className="auth-input"
              type="email"
              placeholder="Email"
              value={email}
              onChange={e => setEmail(e.target.value)}
              autoComplete="email"
              required
            />
            <input
              className="auth-input"
              type="password"
              placeholder="Password"
              value={password}
              onChange={e => setPassword(e.target.value)}
              autoComplete="current-password"
              required
            />
            <Button type="submit" className="w-full" disabled={isSigningIn}>
              {isSigningIn ? 'Signing in...' : 'Sign in'}
            </Button>
          </form>
          <p className="auth-hint" hidden={hasPendingInvite || !signupOpen}>
            Need an account?{' '}
            <button type="button" className="auth-link" onClick={() => navigate('/signup')}>
              Sign up
            </button>
          </p>
        </div>
      ) : (
        <Button onClick={logOut} disabled={isLoggingOut.current}>
          {isLoggingOut.current ? 'Signing out...' : 'Sign out'}
        </Button>
      )}
    </div>
  );
});

export default Auth;
