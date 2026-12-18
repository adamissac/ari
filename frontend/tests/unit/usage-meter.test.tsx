import type { UsageSummary } from '@hackatl/frontend-transport';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { UsageMeter } from '@/components/usage-meter';

const mocks = vi.hoisted(() => ({ useResource: vi.fn() }));
vi.mock('@/lib/use-resource', () => ({ useResource: mocks.useResource }));
afterEach(cleanup);

const starter: UsageSummary = {
  org_id: 'org_1', plan: 'starter', plan_label: 'Starter', period: 'month', month: '2026-12',
  lines_used: 25_000, lines_allowed: 100_000, checks_used: 4, checks_allowed: null, checks_measuring: 0,
  fixes_used: 3, fixes_allowed: 10, apps_used: 1, apps_allowed: 1, limits_enforced: true, message: null,
};
const ready = (data: UsageSummary) => mocks.useResource.mockReturnValue({ status: 'ready', data, reload: vi.fn() });

it('shows lines checked this month as a bar and proven fixes as a count', () => {
  ready(starter);
  render(<UsageMeter />);
  expect(screen.getByText('Starter plan')).toBeTruthy();
  expect(screen.getByText('Lines checked this month')).toBeTruthy();
  expect(screen.getByTestId('usage-lines').textContent).toBe('25,000 of 100,000');
  const bar = screen.getByRole('progressbar', { name: 'Lines checked this month' });
  expect(bar.getAttribute('aria-valuenow')).toBe('25000');
  expect(bar.getAttribute('aria-valuetext')).toBe('25,000 of 100,000 lines');
  expect((bar.firstChild as HTMLElement).style.width).toBe('25%');
  expect(screen.getByTestId('usage-fixes').textContent).toBe('3 of 10');
  expect(screen.getByTestId('usage-note').textContent).toBe('Resets at the start of next month.');
  expect(mocks.useResource).toHaveBeenCalledWith('usage', expect.any(Function), 30000);
});

it('says plainly what to do when the lines have run out', () => {
  const message = "You've used your 100,000 lines this month. Buy more lines or upgrade.";
  ready({ ...starter, lines_used: 120_000, message });
  render(<UsageMeter />);
  const bar = screen.getByRole('progressbar');
  expect((bar.firstChild as HTMLElement).style.width).toBe('100%');
  expect(bar.getAttribute('aria-valuenow')).toBe('100000');
  expect(screen.getByTestId('usage-note').textContent).toBe(message);
});

it('does not claim a refusal while limits are off', () => {
  ready({ ...starter, lines_used: 100_000, limits_enforced: false, message: "You've used your 100,000 lines this month. Buy more lines or upgrade." });
  render(<UsageMeter />);
  expect(screen.getByTestId('usage-note').textContent).toContain('Limits are not switched on yet');
});

it('free plan: full checks instead of a line allowance, no bar', () => {
  ready({ ...starter, plan: 'free', plan_label: 'Free', period: 'ever', lines_allowed: null, lines_used: 812, checks_allowed: 1, checks_used: 1, fixes_used: 0, fixes_allowed: 1 });
  render(<UsageMeter />);
  expect(screen.getByText('Lines checked')).toBeTruthy();
  expect(screen.getByTestId('usage-lines').textContent).toBe('812');
  expect(screen.queryByRole('progressbar')).toBeNull();
  expect(screen.getByTestId('usage-checks').textContent).toBe('1 of 1');
  expect(screen.getByTestId('usage-fixes').textContent).toBe('0 of 1');
});

it('says when lines are still being counted', () => {
  ready({ ...starter, checks_measuring: 1 });
  render(<UsageMeter />);
  expect(screen.getByTestId('usage-note').textContent).toBe('Counting the lines of a check in progress.');
});

it('loading and error states say so in words', () => {
  mocks.useResource.mockReturnValue({ status: 'loading', reload: vi.fn() });
  const { rerender } = render(<UsageMeter />);
  expect(screen.getByTestId('usage-meter').textContent).toBe('Usage…');
  mocks.useResource.mockReturnValue({ status: 'error', error: new Error('x'), reload: vi.fn() });
  rerender(<UsageMeter />);
  expect(screen.getByTestId('usage-meter').textContent).toBe('Usage: could not load right now.');
});

it('is hidden in the demo view', () => {
  document.cookie = 'ari_demo_view=1; Path=/';
  const { container } = render(<UsageMeter />);
  expect(container.textContent).toBe('');
  expect(mocks.useResource).toHaveBeenCalledWith(null, expect.any(Function), 30000);
  document.cookie = 'ari_demo_view=; Max-Age=0; Path=/';
});
