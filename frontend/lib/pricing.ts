/** Proposed plans (preview; nothing can be purchased). Shown on /pricing; reasoning in docs/strategy/BILLION_DOLLAR_PLAN.md §6. */
export interface Plan {
  id: string;
  name: string;
  tagline: string;
  monthlyUsd: number | null; // null = contact us
  assessments: number | null;
  sourceLines: string;
  recommended?: boolean;
}

export const PLANS: readonly Plan[] = [
  { id: 'founder', name: 'Founder', tagline: 'One app with its first real users', monthlyUsd: 49.99, assessments: 7, sourceLines: '1 million' },
  { id: 'growth', name: 'Growth', tagline: 'A team shipping every week, or a few apps', monthlyUsd: 129.99, assessments: 20, sourceLines: '5 million', recommended: true },
  { id: 'scale', name: 'Scale', tagline: 'Agencies and teams running many apps', monthlyUsd: 359.99, assessments: 60, sourceLines: '20 million' },
  { id: 'enterprise', name: 'Enterprise', tagline: 'Written scope, reports and two-person approval', monthlyUsd: null, assessments: null, sourceLines: 'Custom' },
];

export const usd = (x: number) => `$${x.toFixed(2)}`;
/** Monthly price divided by included assessments, to the cent. */
export const perAssessment = (p: Plan): string =>
  p.monthlyUsd === null || !p.assessments ? 'Custom' : usd(Math.round((p.monthlyUsd / p.assessments) * 100) / 100);
