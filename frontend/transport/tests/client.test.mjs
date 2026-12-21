import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ApiClient, ApiError, ProtocolError } from '../dist/frontend/transport/src/index.js';
import { readJson } from '../dist/frontend/transport/src/client.js';
const me = { user: { id: 'usr_12345678', github_login: 'test', display_name: null, created_at: '2026-10-17T03:00:00Z' }, memberships: [], csrf_token: 'test-csrf' };
const json = (body, status = 200) => Response.json(body, { status });

test('session cookie mode and CSRF; mutations are explicit and never retried', async () => {
  const calls = [];
  const client = new ApiClient({ baseUrl: 'http://localhost/api/v1', fetch: async (url, init) => {
    calls.push({ url, init });
    return calls.length === 1 ? json(me) : json({ error: { code: 'FORBIDDEN', message: 'Denied', details: {}, request_id: null } }, 403);
  }});
  await assert.rejects(client.approveScope('scp_12345678'), ProtocolError);
  assert.equal(calls.length, 0);
  assert.deepEqual(await client.session(), me);
  await assert.rejects(client.approveScope('scp_12345678'), e => e instanceof ApiError && e.status === 403);
  assert.equal(calls.length, 2);
  assert.equal(calls[1].init.credentials, 'include');
  assert.equal(calls[1].init.headers.get('X-CSRF-Token'), 'test-csrf');
  assert.equal(calls[1].init.method, 'POST');
});

test('canonical response schema rejects wrong IDs, unknown fields and absent fields', async () => {
  for (const invalid of [{ ...me, extra: true }, { ...me, csrf_token: undefined }, { ...me, user: { ...me.user, id: 'bad' } }]) {
    const client = new ApiClient({ baseUrl: 'http://localhost/api/v1', fetch: async () => json(invalid) });
    await assert.rejects(client.session(), ProtocolError);
    await assert.rejects(client.approveScope('scp_12345678'), ProtocolError);
  }
});

test('idempotency key required and forwarded exactly once; abort forwarded', async () => {
  let last;
  const client = new ApiClient({ baseUrl: 'http://localhost/api/v1', fetch: async (url, init) => {
    last = init;
    if (url.endsWith('/me')) return json(me);
    return json({ error: { code: 'CONFLICT_STATE', message: 'Not ready', details: {}, request_id: 'req1' } }, 409);
  }});
  await client.session();
  assert.throws(() => client.startAssessment('prj_12345678', {}, ''), ProtocolError);
  assert.throws(() => client.startAssessment('prj_12345678', {}), ProtocolError);
  const signal = new AbortController().signal;
  await assert.rejects(client.startAssessment('prj_12345678', {}, 'unique-action-1', { signal }), ApiError);
  assert.equal(last.headers.get('Idempotency-Key'), 'unique-action-1');
  assert.equal(last.signal, signal);
  assert.throws(() => client.project('../escape'), ProtocolError);
});

test('401 clears CSRF, login is opt-in, invalid content and large responses fail', async () => {
  let count = 0;
  const client = new ApiClient({ baseUrl: 'http://localhost/api/v1', fetch: async () => ++count === 1 ? json(me) : json({ error: { code: 'UNAUTHENTICATED', message: 'Expired', details: {}, request_id: null } }, 401) });
  await client.devLogin({ github_login: 'test', display_name: null });
  await assert.rejects(client.session(), ApiError);
  await assert.rejects(client.approveScope('scp_12345678'), ProtocolError);
  await assert.rejects(readJson(new Response('<html>')), ProtocolError);
  await assert.rejects(readJson(json({ too: 'large' }), 2), ProtocolError);
  for (const baseUrl of ['file:///tmp/api', 'http://secret:password@localhost', 'http://localhost?token=x']) {
    assert.throws(() => new ApiClient({ baseUrl }), ProtocolError);
  }
});

test('list envelopes validate canonical elements and reject malformed pagination', async () => {
  for (const body of [{ items: [], next_cursor: null }, { items: [{}], next_cursor: null }, { items: [], next_cursor: 1 }, { items: [], next_cursor: null, extra: true }]) {
    const api = new ApiClient({ baseUrl: 'http://localhost', fetch: async () => json(body) });
    if (body.items.length === 0 && body.next_cursor === null && !body.extra) assert.deepEqual(await api.projects(), body);
    else await assert.rejects(api.projects(), ProtocolError);
  }
});

test('logout accepts 204 and clears mutation credentials', async () => {
  const api = new ApiClient({ baseUrl: 'http://localhost', fetch: async url => url.endsWith('/me') ? json(me) : new Response(null, { status: 204 }) });
  await api.session();
  await api.logout();
  await assert.rejects(api.approveScope('scp_12345678'), ProtocolError);
});

test('auditEvents uses the default project audit page limit and validates cursor pagination', async () => {
  const calls = [];
  const event = { action: 'recipe.skipped', subject_id: 'rep_12345678', at: '2026-10-17T03:00:00Z', details: { reason: 'No build recipe' } };
  const api = new ApiClient({ baseUrl: 'http://localhost/api/v1', fetch: async (url, init) => {
    calls.push({ url, init });
    return json({ items: [event], chain_verified: true, chain_events_checked: 1, next_cursor: '12' });
  }});
  const signal = new AbortController().signal;
  assert.deepEqual(await api.auditEvents('prj_12345678', { signal, limit: 250, cursor: '34' }), { items: [event], next_cursor: '12' });
  assert.equal(calls[0].url, 'http://localhost/api/v1/audit?project_id=prj_12345678&limit=250&cursor=34');
  assert.equal(calls[0].init.method, 'GET');
  assert.equal(calls[0].init.signal, signal);

  await api.auditEvents('prj_12345678');
  assert.equal(calls[1].url, 'http://localhost/api/v1/audit?project_id=prj_12345678&limit=500');

  const exhausted = new ApiClient({ baseUrl: 'http://localhost/api/v1', fetch: async () => json({ items: [event], next_cursor: null }) });
  assert.deepEqual(await exhausted.auditEvents('prj_12345678'), { items: [event], next_cursor: null });

  for (const body of [
    {},
    { items: [{}] },
    { items: [{ ...event, action: 1 }] },
    { items: [{ ...event, subject_id: null }] },
    { items: [{ ...event, at: 1 }] },
    { items: [{ ...event, details: [] }] },
    { items: [event] },
    { items: [event], next_cursor: 12 },
    { items: [event], next_cursor: 'abc' },
    { items: [event], next_cursor: '' },
  ]) {
    const invalid = new ApiClient({ baseUrl: 'http://localhost', fetch: async () => json(body) });
    await assert.rejects(invalid.auditEvents('prj_12345678'), ProtocolError);
  }
});

const err = (code, status) => json({ error: { code, message: code, details: {}, request_id: null } }, status);

test('logout after the session expired still reaches the server, which clears the cookie', async () => {
  const calls = [];
  const api = new ApiClient({ baseUrl: 'http://localhost', fetch: async (url, init) => {
    calls.push({ url, init });
    if (url.endsWith('/me')) return err('UNAUTHENTICATED', 401);
    return new Response(null, { status: 204 });
  }});
  await api.logout(); // no session was ever loaded, and /me says it expired
  assert.deepEqual(calls.map(c => c.url), ['http://localhost/me', 'http://localhost/auth/logout']);
  assert.equal(calls[1].init.headers.get('X-CSRF-Token'), null);
});

test('logout from a stale tab refreshes the CSRF token and retries once', async () => {
  const calls = [];
  let token = 'old-csrf';
  const api = new ApiClient({ baseUrl: 'http://localhost', fetch: async (url, init) => {
    calls.push({ url, csrf: init.headers.get('X-CSRF-Token') });
    if (url.endsWith('/me')) return json({ ...me, csrf_token: token });
    return init.headers.get('X-CSRF-Token') === 'new-csrf' ? new Response(null, { status: 204 }) : err('CSRF_FAILED', 403);
  }});
  await api.session();
  token = 'new-csrf'; // another tab signed in again
  await api.logout();
  assert.deepEqual(calls.map(c => c.csrf), [null, 'old-csrf', null, 'new-csrf']);
});

test('logout does not retry other refusals', async () => {
  let posts = 0;
  const api = new ApiClient({ baseUrl: 'http://localhost', fetch: async url => url.endsWith('/me') ? json(me) : (posts++, err('FORBIDDEN', 403)) });
  await api.session();
  await assert.rejects(api.logout(), e => e instanceof ApiError && e.status === 403);
  assert.equal(posts, 1);
});
