/**
 * Dev-only: sign in from an automated test, without driving the UI.
 *
 * Loaded from index.tsx behind `if (import.meta.env.DEV)`, and only as a dynamic
 * import, so the production bundle never contains this file. Check with
 * `grep __syntextDevSignIn frontend/build/assets/*.js` after a build; it must
 * find nothing.
 *
 * This is not a back door. It calls the ordinary local sign-in endpoint with a
 * real email and password, exactly what the login form does, and gets back the
 * same httpOnly session cookie. It grants nothing a test could not already get
 * by POSTing to /api/v1/auth/login itself. There is no token to hand out: the
 * session lives in a cookie JavaScript cannot read, which is the point.
 *
 * Never point this at production. It exists so the app can be driven end to end
 * against the local stack.
 */
import { login, logout } from './api';

declare global {
    interface Window {
        __syntextDevSignIn?: (email: string, password: string) => Promise<number>;
        __syntextDevSignOut?: () => Promise<void>;
    }
}

// A second guard that does not depend on the build config staying correct: it is
// evaluated where the page actually runs, so a dev helper that somehow shipped
// still does nothing on a real origin.
const isLocal = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname);

if (isLocal) {
    window.__syntextDevSignIn = async (email: string, password: string) => {
        const user = await login(email, password);
        return user.id;
    };
    window.__syntextDevSignOut = async () => {
        await logout();
    };
} else {
    console.warn('[syntext] dev sign-in helpers are not available outside localhost');
}

export {};
