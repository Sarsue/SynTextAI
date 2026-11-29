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

export interface AuthUser {
    id: number;
    email: string;
    name: string;
}

export async function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
    const headers = new Headers(options.headers || {});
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
    if (!res.ok) throw new Error(await detail(res, 'Could not sign in.'));
    return res.json();
}

export async function register(
    email: string,
    password: string,
    companyName?: string,
): Promise<AuthUser> {
    const res = await apiFetch('/api/v1/auth/register', {
        method: 'POST',
        body: JSON.stringify({ email, password, company_name: companyName }),
    });
    if (!res.ok) throw new Error(await detail(res, 'Could not create your account.'));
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
    // Always resolves: the endpoint answers the same whether or not the email
    // exists, so there is nothing for the caller to branch on.
    await apiFetch('/api/v1/auth/password/reset-request', {
        method: 'POST',
        body: JSON.stringify({ email }),
    });
}

export async function resetPassword(token: string, password: string): Promise<void> {
    const res = await apiFetch('/api/v1/auth/password/reset', {
        method: 'POST',
        body: JSON.stringify({ token, password }),
    });
    if (!res.ok) throw new Error(await detail(res, 'Could not reset your password.'));
}

// ─── Hosted billing (off unless the server has Stripe configured) ────────────

export async function billingEnabled(): Promise<boolean> {
    try {
        const res = await apiFetch('/api/v1/billing/config');
        if (!res.ok) return false;
        return Boolean((await res.json()).enabled);
    } catch {
        return false;
    }
}

export async function startCheckout(email?: string): Promise<string> {
    const res = await apiFetch('/api/v1/billing/checkout', {
        method: 'POST',
        body: JSON.stringify({ email: email ?? null }),
    });
    if (!res.ok) throw new Error(await detail(res, 'Could not start checkout.'));
    return (await res.json()).url as string;
}

export interface ActivationInfo {
    email: string;
    set_password_token: string;
}

export async function provisionCheckout(sessionId: string): Promise<ActivationInfo> {
    const res = await apiFetch(
        `/api/v1/billing/provision?session_id=${encodeURIComponent(sessionId)}`
    );
    if (!res.ok) throw new Error(await detail(res, 'Could not finish setting up your account.'));
    return res.json();
}
