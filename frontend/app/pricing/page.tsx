import type { Metadata } from 'next';
import Link from 'next/link';
import { Fragment } from 'react';
import { BRAND_NAME } from '@/components/brand';
import { Faq } from '@/components/faq';
import { DEMO_ONLY } from '@/lib/deployment';
import { perAssessment, PLANS, usd, type Plan } from '@/lib/pricing';

const START = DEMO_ONLY ? { href: '/access', label: 'Sign in' } : { href: '/connect', label: 'Check my app' };

export const metadata: Metadata = {
  title: `Pricing · ${BRAND_NAME}`,
  description: `${BRAND_NAME} plans: Founder, Growth, Scale and Enterprise. Every plan checks every push, proves each fix and opens it as one pull request.`,
};

/* Preview pricing: prices are proposals; nothing can be purchased.
   A card per plan with the action under the price and what the plan adds over the one before,
   then one grouped comparison table. Reasoning: docs/strategy/BILLION_DOLLAR_PLAN.md §6. */
const INCLUDED = [
  'Every push checked for what a stranger can read or change',
  'Each problem in plain words: what leaks and why it matters',
  'Fix it: the change drafted for you',
  'Each fix proven on a throwaway database before you see it',
  'One pull request per fix; Ari never merges for you',
  'Proven fixed only after the next push confirms it',
  'The deep check: seven security agents in a sandbox you approve',
];

const ENTERPRISE_ADDS = [
  'SARIF and rules-of-engagement reports',
  'Findings mapped to CWE, CVSS, OWASP LLM Top 10, ATT&CK, D3FEND',
  'Scope and rules of engagement agreed in writing',
  'Two-person approval for scopes and fixes',
  'Persisted audit trail of every approval and decision',
];

const FAQ = [
  { q: 'What is a full check?', a: 'The deep check of one commit: the seven security agents inside the sandbox you approve, plus proof for any fix. The quick check Ari runs on every push for Supabase problems is not counted.' },
  { q: 'What counts as assessed source lines?', a: 'In this proposal, the source lines Ari reads across all full checks in a month. Checking a 50,000-line repository three times counts as 150,000 lines.' },
  { q: 'Does Ari ever change our code on its own?', a: 'No. Fix it opens a pull request, and only after the fix passed its own test on a throwaway database. You review it and you merge it.' },
  { q: 'What does Ari check?', a: 'Your own repositories, and your live site only after you prove you own it with a token file. It never targets anyone else\'s app.' },
  { q: 'Can I buy a plan today?', a: 'Not yet. This is a preview: the plans above are proposals and nothing can be purchased. You can connect a repository and try the product.' },
];

function Check({ label }: { label: string }) {
  return (
    <svg role="img" aria-label={label} viewBox="0 0 16 16" className="h-4 w-4 shrink-0 text-muted">
      <path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

const isEnterprise = (plan: Plan) => plan.monthlyUsd === null;

/** What a plan card lists: Founder lists the core loop, the others what they add over the plan before. */
function features(plan: Plan, previous: Plan | undefined): string[] {
  if (isEnterprise(plan)) return ['Custom full-check and source-line volumes', ...ENTERPRISE_ADDS.slice(0, 4)];
  const usage = [`${plan.assessments} full checks a month`, `${plan.sourceLines} source lines`, `${perAssessment(plan)} per full check`];
  return previous ? usage : [...usage, 'Every push checked as a stranger would', 'Fix it, proven before the pull request', 'Proven fixed after the next push'];
}

const TABLE: { group: string; rows: { label: string; value: (plan: Plan) => string | boolean }[] }[] = [
  { group: 'Usage per month', rows: [
    { label: 'Full checks', value: plan => plan.assessments === null ? 'Custom' : String(plan.assessments) },
    { label: 'Assessed source lines', value: plan => plan.sourceLines },
    { label: 'Price per included full check', value: perAssessment },
  ] },
  { group: 'Check, fix and prove', rows: INCLUDED.map(label => ({ label, value: () => true })) },
  { group: 'Reporting and governance', rows: ENTERPRISE_ADDS.map(label => ({ label, value: isEnterprise })) },
];

export default function PricingPage() {
  return (
    <div className="pricing mx-auto max-w-6xl">
      <header className="pt-12 md:pt-20" aria-labelledby="pricing-title">
        <h1 id="pricing-title" className="font-display text-4xl font-medium tracking-tight md:text-6xl">{BRAND_NAME} pricing</h1>
        <p className="mt-4 max-w-xl text-base text-muted">Every plan checks every push, shows what a stranger can see, and proves each fix before it reaches you as a pull request. Plans differ in how many deep checks you run.</p>
        <p className="mt-4 inline-flex items-center gap-2 text-sm text-faint" data-testid="pricing-proposal">
          <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-warn" />Preview: plans are proposals
        </p>
      </header>

      <section aria-label="Plans" className="mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {PLANS.map((plan, index) => {
          const previous = PLANS[index - 1];
          return (
            <article key={plan.id} className={`price-card ${plan.recommended ? 'price-card-featured' : ''}`} aria-labelledby={`plan-${plan.id}`} data-testid={`plan-${plan.id}`}>
              <div className="flex h-6 items-center justify-between gap-3">
                <h2 id={`plan-${plan.id}`} className="text-base font-medium">{plan.name}</h2>
                {plan.recommended && <span className="plan-badge">Recommended</span>}
              </div>
              <p className="mt-1 min-h-10 text-sm text-muted">{plan.tagline}</p>
              <p className="mt-6 flex items-baseline gap-1.5">
                <span className="font-display text-3xl font-medium tabular-nums tracking-tight">{isEnterprise(plan) ? 'Custom' : usd(plan.monthlyUsd ?? 0)}</span>
                {!isEnterprise(plan) && <span className="text-sm text-faint">/ month</span>}
              </p>
              <div className="mt-6">
                {isEnterprise(plan)
                  ? <Link href="/#how" className="plan-cta w-full">See how it works</Link>
                  : <Link href={START.href} className={`plan-cta w-full ${plan.recommended ? 'plan-cta-primary' : ''}`}>{START.label}</Link>}
              </div>
              <p className="mt-6 border-t border-line pt-6 text-sm text-muted">{previous ? `Everything in ${previous.name}, plus` : 'Includes'}</p>
              <ul className="mt-3 flex flex-col gap-3 text-sm text-ink-2">
                {features(plan, previous).map(f => <li key={f} className="flex gap-2.5"><Check label="Included" />{f}</li>)}
              </ul>
            </article>
          );
        })}
      </section>

      <section aria-labelledby="compare-title" className="mt-20">
        <h2 id="compare-title" className="text-lg font-medium">Compare plans</h2>
        <div className="mt-6 overflow-x-auto">
          <table className="price-table">
            <thead>
              <tr><th scope="col"><span className="sr-only">Feature</span></th>{PLANS.map(plan => <th key={plan.id} scope="col">{plan.name}</th>)}</tr>
            </thead>
            <tbody>
              {TABLE.map(section => (
                <Fragment key={section.group}>
                  <tr className="price-table-group"><th scope="rowgroup" colSpan={PLANS.length + 1}>{section.group}</th></tr>
                  {section.rows.map(row => (
                    <tr key={row.label}>
                      <th scope="row">{row.label}</th>
                      {PLANS.map(plan => {
                        const v = row.value(plan);
                        return <td key={plan.id}>{v === true ? <Check label="Included" /> : v === false ? <span className="text-faint" aria-label="Not included">–</span> : v}</td>;
                      })}
                    </tr>
                  ))}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="faq-title" className="mt-20 grid gap-8 border-t border-line pt-10 md:grid-cols-[18rem_1fr] md:gap-10">
        <div>
          <h2 id="faq-title" className="text-lg font-medium">Questions</h2>
          <p className="mt-2 text-sm text-muted">How plans, full checks and assessed lines would work.</p>
        </div>
        <Faq items={FAQ} />
      </section>

      <section aria-labelledby="pricing-cta" className="pricing-cta mb-16 mt-20 grid gap-x-10 gap-y-2 border-t border-line pt-10 md:grid-cols-[1fr_auto] md:items-center">
        <h2 id="pricing-cta" className="max-w-xl text-2xl font-medium tracking-tight">See what a stranger can see, before a stranger does.</h2>
        <div className="row-span-2 mt-4 flex gap-2 md:col-start-2 md:row-start-1 md:mt-0">
          <Link href={START.href} className="plan-cta plan-cta-primary">{START.label}</Link>
          <Link href="/#how" className="plan-cta">See how it works</Link>
        </div>
        <p className="text-sm text-faint" data-testid="pricing-preview">Prices in USD. These plans are proposals and nothing can be purchased yet.</p>
      </section>
    </div>
  );
}
