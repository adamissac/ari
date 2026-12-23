// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('server-only', () => ({}));
const { GET, POST, DELETE } = await import('@/app/api/v1/[...path]/route');

const origin = 'https://ari.example';
const upstream = 'https://control.example';
const connection = '/api/v1/projects/prj_demo/supabase';
const cookie = 'ari_session=fixture';
const csrf = 'fixture-csrf';

beforeEach(() => vi.stubEnv('BACKEND_ORIGIN', upstream));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

function backend(response: Response) {
  const send = vi.fn<typeof fetch>().mockResolvedValue(response);
  vi.stubGlobal('fetch', send);
  return (path: string, method: string) => {
    expect(send).toHaveBeenCalledTimes(1);
    const [url, options] = send.mock.calls[0]!;
    expect(url).toBe(upstream + path);
    expect(options).toMatchObject({ method, cache: 'no-store', redirect: 'manual' });
    const headers = new Headers(options?.headers);
    expect(headers.get('cookie')).toBe(cookie);
    expect(headers.get('x-forwarded-host')).toBe('ari.example');
    if (method !== 'GET') expect(headers.get('x-csrf-token')).toBe(csrf);
    return options!;
  };
}

describe('Supabase consent through the same-origin API route', () => {
  it('keeps the project page private and serves HTML', async () => {
    const html = '<h1>Connect Supabase</h1>';
    const check = backend(new Response(html, {
      headers: { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'private, no-store' },
    }));
    const result = await GET(new Request(origin + connection, { headers: { cookie } }));
    check(connection, 'GET');
    expect(result.headers.get('content-type')).toContain('text/html');
    expect(result.headers.get('cache-control')).toBe('private, no-store');
    expect(await result.text()).toBe(html);
  });

  it('passes the selected project and CSRF header to the backend once', async () => {
    const grant = { authorize_url: 'https://api.supabase.com/v1/oauth/authorize?state=example' };
    const check = backend(Response.json(grant));
    const selection = { project_ref: 'abcdefghijklmnopqrst' };
    const result = await POST(new Request(origin + connection, {
      method: 'POST',
      headers: { cookie, 'content-type': 'application/json', 'x-csrf-token': csrf },
      body: JSON.stringify(selection),
    }));
    const options = check(connection, 'POST');
    expect(new Headers(options.headers).get('content-type')).toBe('application/json');
    expect(await new Response(options.body).json()).toEqual(selection);
    expect(await result.json()).toEqual(grant);
  });

  it('preserves encoded callback parameters and returns the redirect to the browser', async () => {
    const path = '/api/v1/supabase/callback?code=a%2Bb%3D&state=opaque%2Fvalue';
    const check = backend(Response.redirect(origin + connection, 303));
    const result = await GET(new Request(origin + path, { headers: { cookie } }));
    check(path, 'GET');
    expect(result.status).toBe(303);
    expect(result.headers.get('location')).toBe(origin + connection);
  });

  it.each([
    ['lost reply', 502],
    ['gateway page', 503],
    ['missing service', 503],
  ] as const)('does not replay a one-time callback after a %s', async (failure, status) => {
    const send = vi.fn<typeof fetch>();
    if (failure === 'lost reply') send.mockRejectedValueOnce(new TypeError('connection dropped'));
    else if (failure === 'gateway page') send.mockResolvedValueOnce(new Response('gateway', { status: 502 }));
    else send.mockResolvedValueOnce(new Response(null, { status: 404, headers: { 'x-railway-fallback': 'true' } }));
    // An upstream handler may already have consumed the one-time state.
    send.mockResolvedValueOnce(new Response('already used', { status: 403 }));
    vi.stubGlobal('fetch', send);
    const url = origin + '/api/v1/supabase/callback?code=fixture-code&state=fixture-state';
    const response = await GET(new Request(url, { headers: { cookie, accept: 'text/html' } }));
    expect(send).toHaveBeenCalledTimes(1);
    expect(response.status).toBe(status);
    expect(response.headers.get('cache-control')).toContain('no-store');
    expect(response.headers.get('referrer-policy')).toBe('no-referrer');
    const message = await response.text();
    expect(message).toContain('Check Supabase access');
    expect(message).not.toMatch(/Nothing was started|fixture-code|fixture-state/);
  });

  it.each(['supabase', 'connections/firebase', 'connections/neon', 'connections/railway'])('keeps %s callback privacy headers on redirects', async provider => {
    const path = '/api/v1/' + provider + '/callback?state=example';
    const check = backend(Response.redirect(origin + connection, 303));
    const result = await GET(new Request(origin + path, { headers: { cookie } }));
    check(path, 'GET');
    expect(result.headers.get('referrer-policy')).toBe('no-referrer');
    expect(result.headers.get('cache-control')).toContain('no-store');
  });

  it('passes through a CSRF-protected disconnect with no response body', async () => {
    const check = backend(new Response(null, { status: 204 }));
    const result = await DELETE(new Request(origin + connection, {
      method: 'DELETE', headers: { cookie, 'x-csrf-token': csrf },
    }));
    check(connection, 'DELETE');
    expect(result.status).toBe(204);
    expect(result.body).toBeNull();
  });
});
