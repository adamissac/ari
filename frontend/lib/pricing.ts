/**
 * Proposed plans (preview; nothing can be purchased). Shown on /pricing.
 * Each tier is a stronger protection system with a monthly allowance of lines checked and of
 * proven fixes. Lines are counted as lines changed per push; a repository's first full check
 * counts its size once. Reasoning and sources: docs/strategy/BILLION_DOLLAR_PLAN.md §6.
 */
export type Availability = 'live' | 'coming';

export interface Plan {
  id: 'free' | 'starter' | 'pro' | 'team';
  name: string;
  tagline: string;
  monthlyUsd: number;
  apps: number;
  /** Lines checked a month; null on Free, which is one full check. */
  linesPerMonth: number | null;
  /** Proven fixes a month (on Free: in total). */
  provenFixes: number;
  recommended?: boolean;
}

export const PLANS: readonly Plan[] = [
  { id: 'free', name: 'Free', tagline: 'See what a stranger can see, once', monthlyUsd: 0, apps: 1, linesPerMonth: null, provenFixes: 1 },
  { id: 'starter', name: 'Starter', tagline: 'One app, watched on every push', monthlyUsd: 49.99, apps: 1, linesPerMonth: 100_000, provenFixes: 10 },
  { id: 'pro', name: 'Pro', tagline: 'A few apps with real users and real data', monthlyUsd: 129.99, apps: 3, linesPerMonth: 500_000, provenFixes: 40, recommended: true },
  { id: 'team', name: 'Team', tagline: 'Agencies and teams running many apps', monthlyUsd: 359.99, apps: 10, linesPerMonth: 2_000_000, provenFixes: 150 },
];

/** What each plan protects, and whether that protection works today or is coming. */
export interface Protection {
  label: string;
  availability: Availability;
  /** Per plan: true, false, or a short value such as "Weekly". */
  value: Record<Plan['id'], boolean | string>;
}

export const PROTECTIONS: readonly Protection[] = [
  { label: 'Findings in plain words: what leaks and why it matters', availability: 'live', value: { free: true, starter: true, pro: true, team: true } },
  { label: 'Database rules and leaked keys checked', availability: 'live', value: { free: 'Once', starter: true, pro: true, team: true } },
  { label: 'Every push checked', availability: 'live', value: { free: false, starter: true, pro: true, team: true } },
  { label: 'Storage bucket checks', availability: 'live', value: { free: false, starter: false, pro: true, team: true } },
  { label: 'Live check: what a stranger can read from your site', availability: 'coming', value: { free: false, starter: false, pro: 'Weekly', team: 'Daily' } },
  { label: 'Second-user test: can one user read another user\'s rows', availability: 'coming', value: { free: false, starter: false, pro: true, team: true } },
  { label: 'Warnings before a cloud or AI bill runs away', availability: 'coming', value: { free: false, starter: false, pro: false, team: true } },
  { label: 'Priority support', availability: 'live', value: { free: false, starter: false, pro: false, team: true } },
];

export const usd = (x: number) => (x === 0 ? '$0' : `$${x.toFixed(2)}`);
export const lines = (n: number | null) => (n === null ? 'One full check' : `${n.toLocaleString('en-US')} lines a month`);
