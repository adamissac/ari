import { setApiClient } from '@/lib/api';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { evidenceSummary } from '@/lib/finding-story';
import { ReviewActivity } from '@/components/review-activity';
import { POST } from '@/app/api/analyze/route';

vi.mock('server-only', () => ({}));
afterEach(() => { cleanup(); setApiClient(undefined); vi.unstubAllGlobals(); });

it('does not turn a suspected storage bucket into a confirmed leak', () => {
  const problem = { what: 'Storage bucket exposed files', why: 'Visitors read the files', confidence: 0.6 };
  for (const status of ['hypothesis', 'inconclusive', 'refuted', 'needs_recheck', 'validated']) {
    const copy = evidenceSummary(status, null, problem);
    expect(copy.heading).not.toContain('leaked');
    expect(copy.what).not.toBe(problem.what);
    expect(copy.why).not.toBe(problem.why);
  }
  expect(evidenceSummary('validated', 'confirmed', problem).what).toBe(problem.what);
  expect(evidenceSummary('hypothesis', 'confirmed', problem).what).not.toBe(problem.what);
});

it.each([['leased', 'A worker claimed'], ['stale', 'contact expired'], ['dead', 'Retries exhausted'], ['unconfirmed', 'unconfirmed']])('explains %s worker status', async (activity, text) => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ activity })));
  render(<ReviewActivity id="fixture" />);
  expect(await screen.findByText(new RegExp(text))).toBeTruthy();
});

it.each([[401, 'Sign in'], [403, 'read permission'], [404, 'commit still exists'], [429, 'rate limited'], [503, 'Retry shortly']] as const)('explains commit access failure %s', async (status, hint) => {
  const read = vi.fn(async () => Response.json({ error: { message: 'private upstream detail' } }, { status }));
  vi.stubGlobal('fetch', read);
  const repo = 'adamissac/ari-test-vibe-notes';
  const sha = '66f556a3ca9e4fc625d845d94c74b62ed126a3b5';
  const response = await POST(new Request('http://localhost/api/analyze', {
    method: 'POST', headers: { cookie: 'fixture=local' }, body: JSON.stringify({ repo, sha }),
  }));
  expect(read).toHaveBeenCalledOnce();
  expect(read).toHaveBeenCalledWith(expect.stringContaining('/github/commit?repo=adamissac%2Fari-test-vibe-notes&sha=' + sha), expect.anything());
  expect(response.status).toBe(status);
  const text = await response.text();
  expect(text).toContain(hint);
  expect(text).not.toContain('private upstream detail');
});

it('offers recovery from a failed status lookup without starting another run', async () => {
  const read = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(Response.json({ activity: 'stale' }));
  vi.stubGlobal('fetch', read);
  render(<ReviewActivity id="fixture" />);
  fireEvent.click(await screen.findByRole('button', { name: 'Retry status' }));
  expect(await screen.findByText(/contact expired/)).toBeTruthy();
  expect(read).toHaveBeenCalledTimes(2);
});

it.each(['policy_allows_all', 'rls_disabled', 'public_bucket', 'service_role_in_client', null])('calibrates detail for %s even with categorical legacy prose', kind => {
  const problem = { kind, what: 'Anyone can edit every row', why: 'A stranger saw private data' };
  for (const status of ['hypothesis', 'inconclusive', 'refuted']) {
    const copy = evidenceSummary(status, null, problem);
    expect(copy.what).not.toBe(problem.what);
    expect(copy.why).not.toBe(problem.why);
    expect(copy.heading).not.toContain('leaked');
  }
  if (kind === 'policy_allows_all') expect(evidenceSummary('hypothesis', null, problem).why).toMatch(/row owner/);
  expect(evidenceSummary('validated', 'confirmed', problem).heading).toBe('What the test confirmed');
  expect(evidenceSummary('validated', 'refuted', problem).heading).toBe('Not reproduced');
});
