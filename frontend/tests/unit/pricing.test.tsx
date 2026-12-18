import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import PricingPage from '@/app/pricing/page';
import { PLANS, PROTECTIONS } from '@/lib/pricing';

afterEach(cleanup);

it('shows the four plans, the FAQ and the preview-pricing note', () => {
  render(<PricingPage />);
  expect(screen.getByRole('heading', { level: 1, name: 'ARI pricing' })).toBeTruthy();
  for (const name of ['Free', 'Starter', 'Pro', 'Team']) expect(screen.getByRole('heading', { name })).toBeTruthy();
  for (const [id, price] of [['free', '$0'], ['starter', '$49.99'], ['pro', '$129.99'], ['team', '$359.99']] as const) {
    expect(screen.getByTestId(`plan-${id}`).textContent).toContain(price);
  }
  expect(screen.getByTestId('plan-free').textContent).toContain('1 proven fix');
  expect(screen.getByTestId('plan-starter').textContent).toContain('100,000 lines a month');
  expect(screen.getByTestId('plan-pro').textContent).toContain('500,000 lines a month');
  expect(screen.getByTestId('plan-team').textContent).toContain('150 proven fixes a month');
  expect(screen.getByRole('table')).toBeTruthy(); // one comparison table
  expect(screen.getByText('Recommended').closest('[data-testid]')?.getAttribute('data-testid')).toBe('plan-pro');
  expect(screen.getByText('How are lines counted?')).toBeTruthy();
  expect(screen.getByText('Does Ari ever change our code on its own?')).toBeTruthy();
  expect(screen.getByTestId('pricing-preview').textContent).toContain('nothing can be purchased');
  expect(screen.getByTestId('pricing-proposal').textContent).toContain('proposals');
  const cta = screen.getByRole('heading', { name: 'See what a stranger can see, before a stranger does.' }).parentElement;
  expect(cta?.classList.contains('pricing-cta')).toBe(true);
  expect(cta?.classList.contains('hero-ink')).toBe(false);
  expect(screen.queryByText(/free trial/i)).toBeNull();
  expect(screen.queryByText(/SSO/)).toBeNull();
  expect(screen.queryByText(/unlimited|no limit/i)).toBeNull(); // fixes are an allowance, never unlimited
  // One primary action, the same as the landing page.
  for (const link of screen.getAllByRole('link', { name: 'Check my app' })) expect(link.getAttribute('href')).toBe('/connect');
});

it('marks everything that is not live yet as Coming, on the cards and in the table', () => {
  render(<PricingPage />);
  const coming = PROTECTIONS.filter(p => p.availability === 'coming').map(p => p.label);
  expect(coming).toEqual([
    'Live check: what a stranger can read from your site',
    'Second-user test: can one user read another user\'s rows',
    'Warnings before a cloud or AI bill runs away',
  ]);
  const table = screen.getByRole('table');
  for (const label of coming) expect(within(table).getByRole('rowheader', { name: `${label} Coming` })).toBeTruthy();
  const team = screen.getByTestId('plan-team');
  expect(within(team).getByText(/bill runs away/).textContent).toContain('Coming');
  expect(within(screen.getByTestId('plan-pro')).getByText(/Live check/).textContent).toMatch(/weekly.*Coming/);
});

it('matches Adam\'s tiers: each one more apps, more lines and more proven fixes', () => {
  expect(PLANS.map(p => [p.name, p.monthlyUsd, p.apps, p.linesPerMonth, p.provenFixes])).toEqual([
    ['Free', 0, 1, null, 1],
    ['Starter', 49.99, 1, 100_000, 10],
    ['Pro', 129.99, 3, 500_000, 40],
    ['Team', 359.99, 10, 2_000_000, 150],
  ]);
});
