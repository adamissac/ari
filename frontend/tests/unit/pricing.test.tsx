import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import PricingPage from '@/app/pricing/page';
import { perApp, PLANS } from '@/lib/pricing';

afterEach(cleanup);

it('shows the four plans, the FAQ and the preview-pricing note', () => {
  render(<PricingPage />);
  expect(screen.getByRole('heading', { level: 1, name: 'ARI pricing' })).toBeTruthy();
  for (const name of ['Founder', 'Growth', 'Scale', 'Enterprise']) expect(screen.getByRole('heading', { name })).toBeTruthy();
  for (const [id, price] of [['founder', '$49.99'], ['growth', '$129.99'], ['scale', '$359.99']] as const) expect(screen.getByTestId(`plan-${id}`).textContent).toContain(price);
  expect(screen.getByTestId('plan-enterprise').textContent).toContain('Custom');
  expect(screen.getByRole('table')).toBeTruthy(); // one grouped comparison table
  expect(screen.getByTestId('plan-growth').textContent).toContain('5 apps watched');
  expect(screen.getByTestId('plan-founder').textContent).toContain('1 app watched');
  for (const old of [/source lines/i, /per assessment/i, /Pay for the commits/]) expect(screen.queryByText(old)).toBeNull();
  expect(screen.getByText('Recommended')).toBeTruthy();
  expect(screen.getByText('Does Ari ever change our code on its own?')).toBeTruthy();
  expect(screen.getByTestId('pricing-preview').textContent).toContain('nothing can be purchased');
  expect(screen.getByTestId('pricing-proposal').textContent).toContain('proposals');
  const cta = screen.getByRole('heading', { name: 'See what a stranger can see, before a stranger does.' }).parentElement;
  expect(cta?.classList.contains('pricing-cta')).toBe(true);
  expect(cta?.classList.contains('hero-ink')).toBe(false);
  expect(screen.queryByText(/free trial/i)).toBeNull();
  expect(screen.queryByText(/SSO/)).toBeNull();
  // One primary action, the same as the landing page.
  for (const link of screen.getAllByRole('link', { name: 'Check my app' })) expect(link.getAttribute('href')).toBe('/connect');
  expect(screen.queryByText('Open the console')).toBeNull();
});

it('keeps the owner\'s price points, priced per app watched', () => {
  const row = (id: string) => PLANS.find(p => p.id === id)!;
  expect(PLANS.map(p => [p.name, p.monthlyUsd, p.apps, p.deepChecks])).toEqual([
    ['Founder', 49.99, 1, 7],
    ['Growth', 129.99, 5, 20],
    ['Scale', 359.99, 20, 60],
    ['Enterprise', null, null, null],
  ]);
  expect(['founder', 'growth', 'scale', 'enterprise'].map(id => perApp(row(id)))).toEqual(['$49.99', '$26.00', '$18.00', 'Custom']);
});
