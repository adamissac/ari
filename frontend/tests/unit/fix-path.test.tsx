import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { Problem } from '@hackatl/frontend-transport';
import { afterEach, expect, it, vi } from 'vitest';
import { FixAction, pathStops, settledProblems, deliveryCopy, ProblemsSection } from '@/components/fix-path';

const mocks = vi.hoisted(() => ({ requestFix: vi.fn() }));
vi.mock('@/lib/api', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/api')>(),
  api: () => ({ requestFix: mocks.requestFix }),
}));
afterEach(cleanup);

const base: Problem & { draft_only: boolean; evidence_state: string; can_request: boolean } = {
  draft_only: false, evidence_state: 'confirmed', can_request: true,
  key: 'k1', finding_id: 'fnd_12345678', repo_id: 'rep_12345678', title: 'Row-level security is off for public.notes',
  kind: 'rls_disabled', severity: 'high', what: 'Anyone can read and change every row in public.notes.',
  why: 'Your app ships its database key to every browser.', state: 'open', fixed_in: null, fixable: true, fix: null,
};

it('walks the four stops from real state', () => {
  expect(pathStops({ connected: false, assessments: null, problems: null }).map(s => s.state)).toEqual(['now', 'later', 'later', 'later']);
  const running = pathStops({ connected: true, assessments: [{ state: 'RECON' }] as never, problems: { items: [], open: 0, fixed: 0 } });
  expect(running[1]).toMatchObject({ state: 'now', detail: 'No final result yet.' });
  const leaking = pathStops({ connected: true, assessments: [{ state: 'COMPLETED' }] as never, problems: { items: [base], open: 1, fixed: 0 } });
  expect(leaking.map(s => s.state)).toEqual(['done', 'alert', 'now', 'later']);
  expect(leaking[1]!.detail).toBe('1 confirmed · 0 not proven.');
  const proven = pathStops({
    connected: true,
    assessments: [{ state: 'COMPLETED' }] as never,
    problems: { items: [{ ...base, state: 'fixed', fix: { pr_url: 'https://github.com/a/b/pull/1' } as never }], open: 0, fixed: 1 },
  });
  expect(proven.map(s => s.state)).toEqual(['done', 'now', 'done', 'now']);
});

it('says a disconnected repository is disconnected, not connected', () => {
  // Live 2026-12-21: the header said "Disconnected" while this stop said "Repository connected."
  const stops = pathStops({ connected: true, disconnected: true, assessments: [{ state: 'COMPLETED' }] as never, problems: { items: [base], open: 1, fixed: 0 } });
  expect(stops[0]).toMatchObject({ title: 'Disconnected', state: 'alert' });
  expect(stops[0]!.detail).toMatch(/Reconnect it/);
  expect(stops[0]!.detail).not.toMatch(/Repository connected/);
});

it('offers one Fix it button and reports what happened', async () => {
  const onChange = vi.fn();
  mocks.requestFix.mockResolvedValue({ id: 'fix_1', state: 'queued' });
  render(<FixAction problem={base} canFix onChange={onChange} />);
  fireEvent.click(screen.getByRole('button', { name: 'Test a candidate' }));
  await waitFor(() => expect(onChange).toHaveBeenCalled());
  expect(mocks.requestFix).toHaveBeenCalledWith('fnd_12345678');
  cleanup();

  render(<FixAction problem={{ ...base, fix: { id: 'fix_1', state: 'pr_opened', message: null, proof: { proven: true, before: {}, after: {}, problems: [] }, files: null, branch: 'ari/fix-k1', pr_url: 'https://github.com/a/b/pull/1', created_at: '', updated_at: '' } }} canFix onChange={onChange} />);
  expect(screen.queryByRole('button', { name: 'Test a candidate' })).toBeNull();
  expect(screen.getByTestId('fix-state').textContent).toContain('Pull request opened');
  expect(screen.getByRole('link', { name: /pull request/ }).getAttribute('href')).toBe('https://github.com/a/b/pull/1');
  cleanup();

  render(<FixAction problem={{ ...base, state: 'fixed', fixed_in: { assessment_id: 'asm_1', commit_sha: 'e'.repeat(40) } }} canFix onChange={onChange} />);
  expect(screen.getByTestId('problem-fixed').textContent).toContain('No longer flagged');
});

it('explains a problem Ari cannot fix and a start that failed', async () => {
  render(<FixAction problem={{ ...base, fixable: false }} canFix onChange={vi.fn()} />);
  expect(screen.queryByRole('button', { name: 'Test a candidate' })).toBeNull();
  expect(screen.getByText(/Ari has no automatic change/)).toBeTruthy();
  cleanup();
  mocks.requestFix.mockRejectedValue(new Error('network down'));
  render(<FixAction problem={base} canFix onChange={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Test a candidate' }));
  expect(await screen.findByText(/Candidate request failed/)).toBeTruthy();
});

it('withholds a clean result until findings and summaries settle, including after a failed refresh', () => {
  const reload = vi.fn();
  const data = { items: [], open: 0, fixed: 0 };
  const settled = { status: 'ready' as const, data, error: undefined, reload };
  const stale = { ...settled, refreshError: new Error('offline') };
  const step = (problems: typeof data | null) => pathStops({ connected: true, assessments: [{ state: 'COMPLETED' }] as never, problems })[1]!;
  for (const problems of [
    settledProblems({ status: 'loading', data: undefined, error: undefined, reload }, true),
    settledProblems({ status: 'error', data: undefined, error: Error('offline'), reload }, true),
    settledProblems(stale, true), settledProblems(settled, false),
  ]) {
    expect(problems).toBeNull();
    expect(step(null).state).not.toBe('done');
  }
  const view = render(<ProblemsSection projectId="p" repoId="r" canFix resource={stale} />);
  expect(screen.queryByTestId('problems-empty')).toBeNull();
  view.rerender(<ProblemsSection projectId="p" repoId="r" canFix resource={settled} />);
  expect(screen.getByTestId('problems-empty').textContent).toContain('does not verify live access');
  expect(settledProblems(settled, true)).toBe(data);
});

it.each(['unproven', 'refuted', 'closed', 'unknown'])('never offers an unauthorized action for %s', evidence_state => {
  const problem = { ...base, evidence_state, can_request: false };
  render(<FixAction problem={problem} canFix onChange={vi.fn()} />);
  expect(screen.queryByRole('button')).toBeNull();
});

it('counts a suspected policy separately and labels its owner action as a conditional test', () => {
  const policy = { ...base, kind: 'policy_allows_all', evidence_state: 'unproven' };
  const stops = pathStops({ connected: true, assessments: [{ state: 'COMPLETED' }] as never,
    problems: { items: [policy], open: 1, fixed: 0 } });
  expect(stops[1]?.detail).toBe('0 confirmed · 1 not proven.');
  expect(stops[1]?.state).not.toBe('done');
  render(<FixAction problem={policy} canFix onChange={vi.fn()} />);
  expect(screen.getByText(/only if sandbox tests reproduce/)).toBeTruthy();
});

it('describes effective delivery rather than assuming the configured mode', () => {
  const active = { configured_mode: 'auto', effective_mode: 'auto', state: 'active', authorized_by: 'owner', direct_commits_allowed: true } as const;
  expect(deliveryCopy(null)).toContain('unavailable');
  expect(deliveryCopy(active)).toContain('directly');
  expect(deliveryCopy({ ...active, effective_mode: 'pull_request', direct_commits_allowed: false })).toContain('Direct commits are disabled');
  expect(deliveryCopy({ ...active, state: 'revoked' })).toContain('inactive');
  expect(deliveryCopy({ ...active, state: 'inactive' })).toContain('inactive');
  expect(deliveryCopy({ ...active, state: 'manual', effective_mode: 'manual' })).toContain('Manual mode');
  expect(deliveryCopy({ ...active, effective_mode: 'pull_request', configured_mode: 'pull_request' })).toContain('pull requests');
});

it('labels older evidence after an incomplete recheck and prevents another request', () => {
  const previous = { ...base, incomplete_review: true, previous_observation: true, can_request: false };
  const data = { items: [previous], open: 1, fixed: 0 };
  render(<ProblemsSection projectId="p" repoId="r" canFix resource={{ status: 'ready', data, error: undefined, reload: vi.fn() }} />);
  expect(screen.getByTestId('incomplete-review').textContent).toContain('does not prove a repair');
  expect(screen.getByTestId('previous-evidence').textContent).toContain('Earlier observation');
  expect(screen.queryByRole('button')).toBeNull();
});

it('explains a draft-only server before the owner requests anything', () => {
  render(<FixAction problem={{ ...base, draft_only: true }} canFix onChange={vi.fn()} />);
  expect(screen.getByText(/cannot test it or open a pull request/)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Draft a change' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Test a candidate' })).toBeNull();
});

it('does not promise testing when the server omits capability', () => {
  render(<FixAction problem={{ ...base, draft_only: undefined }} canFix onChange={vi.fn()} />);
  expect(screen.getByRole('button', { name: 'Prepare a change' })).toBeTruthy();
});

it.each([
  ['owner_required', /Ask an organization owner/],
  ['recommendations_only', /only gives advice/],
  ['remediation_unapproved', /Check Approvals/],
])('explains %s without offering an unauthorized action', (request_blocker, copy) => {
  render(<FixAction problem={{ ...base, request_blocker, can_request: false }} canFix onChange={vi.fn()} />);
  expect(screen.getByText(copy)).toBeTruthy();
  expect(screen.queryByRole('button')).toBeNull();
});
