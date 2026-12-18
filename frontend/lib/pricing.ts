/**
 * Proposed plans (preview; nothing can be purchased). Shown on /pricing.
 * Priced by apps watched: every plan checks every push and proves every fix it opens.
 * Deep checks (the seven-agent sandbox assessment) are metered because they cost Ari model time.
 * Reasoning: docs/strategy/BILLION_DOLLAR_PLAN.md §6.
 */
export interface Plan {
  id: string;
  name: string;
  tagline: string;
  monthlyUsd: number | null; // null = contact us
  apps: number | null; // GitHub repositories watched; null = custom
  deepChecks: number | null; // deep checks a month; null = custom
  recommended?: boolean;
}

export const PLANS: readonly Plan[] = [
  { id: 'founder', name: 'Founder', tagline: 'One app with its first real users', monthlyUsd: 49.99, apps: 1, deepChecks: 7 },
  { id: 'growth', name: 'Growth', tagline: 'A team shipping every week, or a few apps', monthlyUsd: 129.99, apps: 5, deepChecks: 20, recommended: true },
  { id: 'scale', name: 'Scale', tagline: 'Agencies and teams running many apps', monthlyUsd: 359.99, apps: 20, deepChecks: 60 },
  { id: 'enterprise', name: 'Enterprise', tagline: 'Written scope, reports and two-person approval', monthlyUsd: null, apps: null, deepChecks: null },
];

export const usd = (x: number) => `$${x.toFixed(2)}`;
/** Monthly price divided by apps watched, to the cent. */
export const perApp = (p: Plan): string =>
  p.monthlyUsd === null || !p.apps ? 'Custom' : usd(Math.round((p.monthlyUsd / p.apps) * 100) / 100);
