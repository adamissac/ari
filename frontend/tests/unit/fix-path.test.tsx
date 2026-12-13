import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { Problem } from '@hackatl/frontend-transport';
import { afterEach, expect, it, vi } from 'vitest';
import { FixAction, pathStops } from '@/components/fix-path';

const mocks = vi.hoisted(() => ({ requestFix: vi.fn() }));
vi.mock('@/lib/api', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/api')>(),
  api: () => ({ requestFix: mocks.requestFix }),
}));
afterEach(cleanup);

const base: Problem = {
  key: 'k1', finding_id: 'fnd_12345678', repo_id: 'rep_12345678', title: 'Row-level security is off for public.notes',
  kind: 'rls_disabled', severity: 'high', what: 'Anyone can read and change every row in public.notes.',
  why: 'Your app ships its database key to every browser.', state: 'open', fixed_in: null, fixable: true, fix: null,
};

it('walks the four stops from real state', () => {
  expect(pathStops({ connected: false, assessments: null, problems: null }).map(s => s.state)).toEqual(['now', 'later', 'later', 'later']);
  const running = pathStops({ connected: true, assessments: [{ state: 'RECON' }] as never, problems: { items: [], open: 0, fixed: 0 } });
  expect(running[1]).toMatchObject({ state: 'now', detail: 'Checking your app now…' });
  const leaking = pathStops({ connected: true, assessments: [{ state: 'COMPLETED' }] as never, problems: { items: [base], open: 1, fixed: 0 } });
  expect(leaking.map(s => s.state)).toEqual(['done', 'alert', 'now', 'later']);
  expect(leaking[1]!.detail).toBe('1 thing a stranger could reach.');
  const proven = pathStops({
    connected: true,
    assessments: [{ state: 'COMPLETED' }] as never,
    problems: { items: [{ ...base, state: 'fixed', fix: { pr_url: 'https://github.com/a/b/pull/1' } as never }], open: 0, fixed: 1 },
  });
  expect(proven.map(s => s.state)).toEqual(['done', 'done', 'done', 'done']);
});

it('offers one Fix it button and reports what happened', async () => {
  const onChange = vi.fn();
  mocks.requestFix.mockResolvedValue({ id: 'fix_1', state: 'queued' });
  render(<FixAction problem={base} canFix onChange={onChange} />);
  fireEvent.click(screen.getByRole('button', { name: 'Fix it' }));
  await waitFor(() => expect(onChange).toHaveBeenCalled());
  expect(mocks.requestFix).toHaveBeenCalledWith('fnd_12345678');
  cleanup();

  render(<FixAction problem={{ ...base, fix: { id: 'fix_1', state: 'pr_opened', message: null, proof: { proven: true, before: {}, after: {}, problems: [] }, files: null, branch: 'ari/fix-k1', pr_url: 'https://github.com/a/b/pull/1', created_at: '', updated_at: '' } }} canFix onChange={onChange} />);
  expect(screen.queryByRole('button', { name: 'Fix it' })).toBeNull();
  expect(screen.getByTestId('fix-state').textContent).toContain('Pull request opened');
  expect(screen.getByRole('link', { name: /pull request/ }).getAttribute('href')).toBe('https://github.com/a/b/pull/1');
  cleanup();

  render(<FixAction problem={{ ...base, state: 'fixed', fixed_in: { assessment_id: 'asm_1', commit_sha: 'e'.repeat(40) } }} canFix onChange={onChange} />);
  expect(screen.getByTestId('problem-fixed').textContent).toContain('Proven fixed');
});

it('explains a problem Ari cannot fix and a start that failed', async () => {
  render(<FixAction problem={{ ...base, fixable: false }} canFix onChange={vi.fn()} />);
  expect(screen.queryByRole('button', { name: 'Fix it' })).toBeNull();
  expect(screen.getByText(/can't write this fix by itself/)).toBeTruthy();
  cleanup();
  mocks.requestFix.mockRejectedValue(new Error('network down'));
  render(<FixAction problem={base} canFix onChange={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Fix it' }));
  expect(await screen.findByText(/Fix it did not start/)).toBeTruthy();
});
