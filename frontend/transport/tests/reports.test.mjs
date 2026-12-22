import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ApiClient, ApiError, ProtocolError } from '../dist/frontend/transport/src/index.js';

const json = (body, status = 200) => Response.json(body, { status });
const me = { user: { id: 'usr_12345678', github_login: 'test', display_name: null, created_at: '2026-10-17T03:00:00Z' }, memberships: [], csrf_token: 'test-csrf' };
const client = (handler) => new ApiClient({ baseUrl: 'http://localhost/api/v1', fetch: async (url, init) => handler(String(url), init) });
const link = { id: 'rpl_1', state: 'active', created_at: '2026-12-18T00:00:00+00:00', expires_at: '2027-01-17T00:00:00+00:00', revoked_at: null };
const report = {
  project_name: 'vibe-notes', repositories: ['demo/vibe-notes'], last_checked_at: '2026-12-18T00:00:00+00:00', open: 1, fixed: 1,
  problems: [
    { title: 'Anyone can read and change every row in public.notes.', why: 'Because.', state: 'fixed' },
    { title: 'Files in the avatars storage bucket can be downloaded by anyone.', why: 'Because.', state: 'open' },
  ],
};
const token = 'A'.repeat(43);

test('public report: exactly the allowlist, no session needed', async () => {
  const calls = [];
  const r = await client((url, init) => { calls.push([url, init]); return json(report); }).publicReport(token);
  assert.deepEqual(r, report);
  assert.equal(calls[0][0], `http://localhost/api/v1/reports/${token}`);
  assert.equal(calls[0][1].method, 'GET');
  for (const bad of [
    { ...report, evidence: [] },
    { ...report, problems: [{ ...report.problems[0], path: 'supabase/migrations/1.sql' }, report.problems[1]] },
    { ...report, problems: [{ ...report.problems[0], finding_id: 'fnd_1' }, report.problems[1]] },
    { ...report, open: 2 },
    { ...report, problems: [{ ...report.problems[0], state: 'maybe' }, report.problems[1]] },
    { ...report, repositories: [1] },
  ]) {
    await assert.rejects(client(() => json(bad)).publicReport(token), ProtocolError);
  }
  const { project_name: _, ...missing } = report;
  await assert.rejects(client(() => json(missing)).publicReport(token), ProtocolError);
});

test('public report: a 404 is an ApiError and a malformed token never leaves the browser', async () => {
  const gone = { error: { code: 'NOT_FOUND', message: 'report not found', details: {}, request_id: null } };
  await assert.rejects(client(() => json(gone, 404)).publicReport(token), e => e instanceof ApiError && e.status === 404);
  let called = false;
  await assert.rejects(client(() => { called = true; return json(report); }).publicReport('../projects'), ProtocolError);
  assert.equal(called, false);
});

test('report links: create returns the token once, list and revoke validate', async () => {
  const seen = [];
  const api = client((url, init) => {
    seen.push([url, init?.method, init?.body]);
    if (url.endsWith('/me')) return json(me);
    if (url.endsWith('/revoke')) return json({ ...link, state: 'revoked', revoked_at: '2026-12-18T01:00:00+00:00' });
    if (init?.method === 'POST') return json({ ...link, token }, 201);
    return json({ items: [link] });
  });
  await assert.rejects(api.createReportLink('prj_1'), ProtocolError); // no session yet: no mutation
  await api.session();
  const made = await api.createReportLink('prj_1', { expires_in_days: 7 });
  assert.equal(made.token, token);
  assert.equal(JSON.parse(seen.at(-1)[2]).expires_in_days, 7);
  assert.deepEqual(await api.reportLinks('prj_1'), [link]);
  const revoked = await api.revokeReportLink('rpl_1');
  assert.equal(revoked.state, 'revoked');
  assert.ok(seen.at(-1)[0].endsWith('/report-links/rpl_1/revoke'));
  const listed = await client(() => json({ items: [{ ...link, token }] })).reportLinks('prj_1');
  assert.equal('token' in listed[0], false); // never carried along even if sent
  await assert.rejects(client(() => json({ items: [{ ...link, state: 'gone' }] })).reportLinks('prj_1'), ProtocolError);
  const badToken = client(url => url.endsWith('/me') ? json(me) : json({ ...link, token: 'short' }, 201));
  await badToken.session();
  await assert.rejects(badToken.createReportLink('prj_1'), ProtocolError);
});
