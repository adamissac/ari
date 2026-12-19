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
