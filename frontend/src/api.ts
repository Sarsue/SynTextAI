/**
 * The app's HTTP client, now that sign-in is a cookie.
 *
 * The session is an httpOnly cookie the browser attaches on its own, so a
 * request needs no Authorization header and the app never handles a token. That
 * is the whole reason this file is tiny: every call just has to say
 * `credentials: 'include'` so the cookie rides along, which apiFetch does once
 * for everyone.
 *
 * Components should call apiFetch rather than fetch directly, so there is one
 * place the credential policy lives.
 */
import { t } from './i18n';


export interface AuthUser {
    id: number;
    email: string;
    name: string;
    // True until somebody signed in with a password another person chose (the
    // owner's starting password from .env) replaces it with their own.
    must_change_password?: boolean;
}

/**
 * What device this is, for the server: the first piece of the device module.
 * Sent on every request as X-Syntext-Device, so Syntext's own features and
 * add-ons (api/addon/context.py) know a phone from a computer, and the
 * installed app from a browser tab, without guessing from the user agent.
 *
 * A phone is a small touch screen; a tablet a larger touch screen; anything
 * with a mouse is a computer, whatever its size.
 */
export function deviceHeader(): string {
    const touch = window.matchMedia?.('(pointer: coarse)').matches ?? false;
    const shortSide = Math.min(window.screen?.width || 0, window.screen?.height || 0);
    const kind = !touch ? 'desktop' : shortSide && shortSide < 600 ? 'phone' : 'tablet';
    const installed = (window.matchMedia?.('(display-mode: standalone)').matches ?? false)
        || (navigator as Navigator & { standalone?: boolean }).standalone === true;
    const width = Math.round(window.innerWidth || 0);
    return `kind=${kind}; installed=${installed ? 1 : 0}; width=${width}`;
}

export async function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
    const headers = new Headers(options.headers || {});
    if (!headers.has('X-Syntext-Device')) headers.set('X-Syntext-Device', deviceHeader());
    const isForm = options.body instanceof FormData;
    // JSON by default, but never override a caller's own type and never set it
    // on a FormData body (the browser must add the multipart boundary).
    if (options.body && !isForm && !headers.has('Content-Type')) {
        headers.set('Content-Type', 'application/json');
    }
    return fetch(path, { ...options, headers, credentials: 'include' });
}

async function detail(res: Response, fallback: string): Promise<string> {
    try {
        const body = await res.json();
        return (body && typeof body.detail === 'string') ? body.detail : fallback;
    } catch {
        return fallback;
    }
}

export async function fetchMe(): Promise<AuthUser | null> {
    const res = await apiFetch('/api/v1/auth/me');
    if (!res.ok) return null;
    return res.json();
}

export async function login(email: string, password: string): Promise<AuthUser> {
    const res = await apiFetch('/api/v1/auth/login', {
        method: 'POST',
        body: JSON.stringify({ email, password }),
    });
    if (!res.ok) throw new Error(await detail(res, t('Could not sign in.')));
    return res.json();
}

// Create the account for somebody who was invited. Accounts are by invitation
// only: the server joins them to the company that invited them, and refuses an
// address nobody invited.
export async function register(email: string, password: string): Promise<AuthUser> {
    const res = await apiFetch('/api/v1/auth/register', {
        method: 'POST',
        body: JSON.stringify({ email, password }),
    });
    if (!res.ok) throw new Error(await detail(res, t('Could not create your account.')));
    return res.json();
}

export async function logout(): Promise<void> {
    // Best effort: the server revokes the session and clears the cookie. Even if
    // this fails, the caller forgets the user locally.
    try {
        await apiFetch('/api/v1/auth/logout', { method: 'POST' });
    } catch {
        /* ignore */
    }
}

export async function requestPasswordReset(email: string): Promise<void> {
    // The answer is the same whether or not the email exists. An error means the
    // request itself did not get through, such as too many tries.
    const res = await apiFetch('/api/v1/auth/password/reset-request', {
        method: 'POST',
        body: JSON.stringify({ email }),
    });
    if (!res.ok) throw new Error(t('Could not send the link. Try again in a minute.'));
}

// Change your own password. Needs the current one. Every other session ends;
// this browser gets a fresh one.
export async function changePassword(currentPassword: string, newPassword: string): Promise<AuthUser> {
    const res = await apiFetch('/api/v1/auth/password/change', {
        method: 'POST',
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    if (!res.ok) throw new Error(await detail(res, t('Could not change your password.')));
    return res.json();
}

export async function resetPassword(token: string, password: string): Promise<void> {
    const res = await apiFetch('/api/v1/auth/password/reset', {
        method: 'POST',
        body: JSON.stringify({ token, password }),
    });
    if (!res.ok) throw new Error(await detail(res, t('Could not reset your password.')));
}

// What the sign-in page needs to know about this install: whether it has no owner
// yet (OWNER_EMAIL and friends missing from .env), and whether it can send email.
// Both false on any error, so a hiccup never hides the sign-in form.
export async function installState(): Promise<{ needsSetup: boolean; canEmail: boolean }> {
    try {
        const res = await apiFetch('/api/v1/auth/registration');
        const body = res.ok ? await res.json() : {};
        return { needsSetup: Boolean(body.needs_setup), canEmail: Boolean(body.can_email) };
    } catch {
        return { needsSetup: false, canEmail: false };
    }
}

