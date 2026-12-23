import 'server-only';

/**
 * Forward /api/v1/* to BACKEND_ORIGIN at request time. Keeps the backend's
 * SameSite=Lax session cookie and CSRF flow same-origin, streams bodies without
 * buffering (SSE) and forwards only the headers the API contract uses.
 */
const REQUEST_HEADERS = [
  'accept', 'content-type', 'cookie', 'last-event-id', 'x-csrf-token', 'idempotency-key',
  'x-github-event', 'x-github-delivery', 'x-hub-signature-256', 'authorization', 'user-agent',
];
const RESPONSE_HEADERS = [
  'content-type', 'cache-control', 'location', 'retry-after', 'x-request-id', 'x-artifact-sha256',
  'x-content-type-options', 'content-disposition', 'x-accel-buffering', 'content-security-policy', 'referrer-policy', 'x-frame-options',
];

/** The configured API origin; one trailing slash is tolerated. Throws on anything else. */
export function backendOrigin(value: string | undefined = process.env.BACKEND_ORIGIN): string {
  const origin = (value ?? 'http://127.0.0.1:8000').replace(/\/$/, '');
  if (!/^https?:\/\/[^/?#@]+$/.test(origin)) throw new Error('BACKEND_ORIGIN must be an http(s) origin without path or credentials');
  return origin;
}

const OUTAGE = 'The Ari service is not running right now. Nothing was started, and no repository was read or changed. Try again later.';
const NO_ANSWER = 'The Ari service did not respond. Nothing was started, and no repository was read or changed. Try again in a few minutes.';

const envelope = (code: string, message: string, status: number, details: Record<string, string> = {}): Response =>
  Response.json({ error: { code, message, details, request_id: null } }, { status });

/**
 * The API itself never answered. `details.origin` lets the client say "Ari is down"
 * instead of blaming GitHub or the repository; API-raised SUBSYSTEM_UNAVAILABLE never carries it.
 */
const outage = (message: string, status: number): Response =>
  envelope('SUBSYSTEM_UNAVAILABLE', message, status, { origin: 'proxy' });

/** Delays before each retry of a read; exported for tests. */
export const RETRY_DELAYS_MS = [1000, 3000];

const CONSENT_HEADERS = { 'cache-control': 'private, no-store', 'referrer-policy': 'no-referrer' };

function consentUnavailable(status: number, path: string): Response {
  return new Response(
    path.includes('/connections/') ? 'Ari could not confirm access. Return to Connections in your project and try again.' : 'Ari could not confirm the Supabase connection. Return to Live check in your project and select Check Supabase access before starting again.',
    { status, headers: { ...CONSENT_HEADERS, 'content-type': 'text/plain; charset=utf-8' } },
  );
}

const sleep = (ms: number, signal: AbortSignal): Promise<void> => new Promise(resolve => {
  const timer = setTimeout(resolve, ms);
  signal.addEventListener('abort', () => { clearTimeout(timer); resolve(); }, { once: true });
});

export async function proxy(request: Request): Promise<Response> {
  const url = new URL(request.url);
  if (!url.pathname.startsWith('/api/v1/') || url.pathname.includes('..')) {
    return envelope('NOT_FOUND', 'not found', 404);
  }
  const headers = new Headers();
  for (const name of REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  // The public host the browser used, so the backend can tell proxied requests from direct ones.
  headers.set('x-forwarded-host', url.host);
  const hasBody = request.method !== 'GET' && request.method !== 'HEAD';
  // This browser GET consumes one-time consent state before the provider exchange.
  // Replaying a lost response can turn a successful connection into an expired-state error.
  const consentCallback = request.method === 'GET' && (url.pathname === '/api/v1/supabase/callback' ||
    /^\/api\/v1\/connections\/(firebase|railway|neon)\/callback$/.test(url.pathname));
  // A bad configuration is the frontend's fault, not an outage: report it as such.
  let origin: string;
  try { origin = backendOrigin(); } catch { return envelope('INTERNAL', 'frontend misconfigured: BACKEND_ORIGIN', 500); }
  // Reads are retried through a deploy rollover (the backend restarts in place, so Railway
  // briefly cannot reach it); writes are never replayed.
  const attempts = hasBody || consentCallback ? 1 : RETRY_DELAYS_MS.length + 1;
  let upstream: Response | null = null;
  let failure = 502; // no answer at all; a gateway page is 503
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    if (attempt > 0) {
      await sleep(RETRY_DELAYS_MS[attempt - 1]!, request.signal);
      if (request.signal.aborted) throw request.signal.reason;
    }
    try {
      upstream = await fetch(`${origin}${url.pathname}${url.search}`, {
        method: request.method,
        headers,
        redirect: 'manual',
        signal: request.signal,
        cache: 'no-store',
        ...(hasBody ? { body: request.body, duplex: 'half' } : {}),
      } as RequestInit);
    } catch (error) {
      if (request.signal.aborted) throw error;
      upstream = null;
      failure = 502;
      continue;
    }
    if (consentCallback && (upstream.status >= 500 || upstream.headers.get('x-railway-fallback') === 'true')) {
      await upstream.body?.cancel();
      return consentUnavailable(503, url.pathname);
    }
    // A 5xx that did not come from the API itself (Railway's "application failed to respond"
    // while a deploy rolls over, an HTML gateway page) is reported in the API's own error shape,
    // so the app shows "temporarily unavailable" instead of rejecting a malformed response.
    if (upstream.status >= 500 && !(await isApiError(upstream.clone()))) {
      await upstream.body?.cancel();
      upstream = null;
      failure = 503;
      continue;
    }
    break;
  }
  if (upstream === null) return consentCallback ? consentUnavailable(failure, url.pathname) : outage(NO_ANSWER, failure);
  // Railway answers for a service with no running deployment itself ("Application not found",
  // 404, x-railway-fallback). That is an outage, not a missing resource or a contract break.
  if (upstream.headers.get('x-railway-fallback') === 'true') {
    await upstream.body?.cancel();
    return outage(OUTAGE, 503);
  }
  const out = new Headers();
  for (const name of RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value !== null) out.set(name, value);
  }
  if (consentCallback) {
    for (const [name, value] of Object.entries(CONSENT_HEADERS)) out.set(name, value);
  }
  for (const cookie of upstream.headers.getSetCookie()) out.append('set-cookie', cookie);
  return new Response(upstream.body, { status: upstream.status, statusText: upstream.statusText, headers: out });
}

/** True when the body is the API's error envelope (read from a clone, bounded). */
async function isApiError(response: Response): Promise<boolean> {
  if (!(response.headers.get('content-type') ?? '').includes('application/json')) return false;
  try {
    const text = await response.text();
    if (text.length > 64 * 1024) return false;
    const body = JSON.parse(text) as { error?: { code?: unknown; message?: unknown } };
    return typeof body?.error?.code === 'string' && typeof body.error.message === 'string';
  } catch {
    return false;
  }
}
