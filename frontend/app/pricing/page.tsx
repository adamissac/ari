import type { Metadata } from 'next';
import Link from 'next/link';
import { Fragment } from 'react';
import { BRAND_NAME } from '@/components/brand';
import { Faq } from '@/components/faq';
import { DEMO_ONLY } from '@/lib/deployment';
import { lines, PLANS, PROTECTIONS, usd, type Plan, type Protection } from '@/lib/pricing';

const START = DEMO_ONLY ? { href: '/access', label: 'Sign in' } : { href: '/connect', label: 'Check my app' };

export const metadata: Metadata = {
  title: `Pricing · ${BRAND_NAME}`,
  description: `${BRAND_NAME} plans: Free, Starter, Pro and Team. Each tier checks more of your app, more often, and proves more fixes a month.`,
};

/* Preview pricing: prices are proposals; nothing can be purchased.
   A card per plan with the action under the price and what the plan adds over the one before,
   then one comparison table. Anything not working today is marked "Coming".
   Reasoning and sources: docs/strategy/BILLION_DOLLAR_PLAN.md §6. */

const FAQ = [
  { q: 'How are lines counted?', a: 'By the lines each push changes, not your whole app every time. The first full check of an app counts its size once. We estimate a typical app built with an AI tool at 5,000 to 30,000 lines, so its first check fits inside Starter.' },
  { q: 'What happens when I run out?', a: 'Ari would warn you before checks stop, and you could buy more lines or move up a plan. Findings and fixes you already have stay where they are.' },
  { q: 'What is a proven fix?', a: 'A change Ari writes and then tests on a throwaway copy of your database: strangers must lose access and your users must keep theirs. Only then does it open a pull request. A fix that fails its own test is not counted.' },
  { q: 'Does Ari ever change our code on its own?', a: 'No. Every fix arrives as a pull request. You review it and you merge it.' },
  { q: 'What does "Coming" mean?', a: 'It is designed and partly built, but not switched on for customers yet. The live check is waiting on a security review; bill warnings are still being built. They are included in your plan when they launch.' },
  { q: 'Can I buy a plan today?', a: 'Not yet. This is a preview: the plans above are proposals and nothing can be purchased. You can connect a repository and try the product.' },
];

function Check({ label }: { label: string }) {
  return (
    <svg role="img" aria-label={label} viewBox="0 0 16 16" className="h-4 w-4 shrink-0 text-muted">
      <path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function Coming() {
  return <span className="plan-coming">Coming</span>;
}

const apps = (n: number) => (n === 1 ? '1 app' : `${n} apps`);
const fixes = (plan: Plan) => plan.id === 'free' ? '1 proven fix' : `${plan.provenFixes} proven fixes a month`;

/** What a card lists: the allowance, then the protections this plan adds over the one before. */
function features(plan: Plan, previous: Plan | undefined): { label: string; coming: boolean }[] {
  const allowance = [apps(plan.apps), lines(plan.linesPerMonth), fixes(plan)].map(label => ({ label, coming: false }));
  const has = (p: Protection, id: Plan['id'] | undefined) => id !== undefined && p.value[id] !== false;
  const added = PROTECTIONS
    .filter(p => has(p, plan.id) && (!has(p, previous?.id) || p.value[plan.id] !== p.value[previous!.id]))
    .map(p => ({ label: typeof p.value[plan.id] === 'string' ? `${p.label}: ${String(p.value[plan.id]).toLowerCase()}` : p.label, coming: p.availability === 'coming' }));
  return [...allowance, ...added];
}

const ALLOWANCE: { label: string; value: (plan: Plan) => string }[] = [
  { label: 'Apps', value: plan => String(plan.apps) },
  { label: 'Lines checked a month', value: plan => plan.linesPerMonth === null ? 'One full check' : plan.linesPerMonth.toLocaleString('en-US') },
  { label: 'Proven fixes', value: plan => plan.id === 'free' ? '1' : `${plan.provenFixes} a month` },
];

export default function PricingPage() {
  return (
    <div className="pricing mx-auto max-w-6xl">
      <header className="pt-12 md:pt-20" aria-labelledby="pricing-title">
        <h1 id="pricing-title" className="font-display text-4xl font-medium tracking-tight md:text-6xl">{BRAND_NAME} pricing</h1>
        <p className="mt-4 max-w-xl text-base text-muted">Each plan is a stronger safety net: more apps, more lines checked each month, more fixes proven before they reach you as a pull request.</p>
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
                <span className="font-display text-3xl font-medium tabular-nums tracking-tight">{usd(plan.monthlyUsd)}</span>
                <span className="text-sm text-faint">{plan.monthlyUsd === 0 ? 'forever' : '/ month'}</span>
              </p>
              <div className="mt-6">
                <Link href={START.href} className={`plan-cta w-full ${plan.recommended ? 'plan-cta-primary' : ''}`}>{START.label}</Link>
              </div>
              <p className="mt-6 border-t border-line pt-6 text-sm text-muted">{previous ? `Everything in ${previous.name}, plus` : 'Includes'}</p>
              <ul className="mt-3 flex flex-col gap-3 text-sm text-ink-2">
                {features(plan, previous).map(f => (
                  <li key={f.label} className="flex gap-2.5"><Check label="Included" /><span>{f.label}{f.coming && <> <Coming /></>}</span></li>
                ))}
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
              <tr className="price-table-group"><th scope="rowgroup" colSpan={PLANS.length + 1}>Allowance</th></tr>
              {ALLOWANCE.map(row => (
                <tr key={row.label}><th scope="row">{row.label}</th>{PLANS.map(plan => <td key={plan.id}>{row.value(plan)}</td>)}</tr>
              ))}
              <Fragment>
                <tr className="price-table-group"><th scope="rowgroup" colSpan={PLANS.length + 1}>Protection</th></tr>
                {PROTECTIONS.map(row => (
                  <tr key={row.label}>
                    <th scope="row">{row.label}{row.availability === 'coming' && <> <Coming /></>}</th>
                    {PLANS.map(plan => {
                      const v = row.value[plan.id];
                      return <td key={plan.id}>{v === true ? <Check label="Included" /> : v === false ? <span className="text-faint" aria-label="Not included">–</span> : v}</td>;
                    })}
                  </tr>
                ))}
              </Fragment>
            </tbody>
          </table>
        </div>
        <p className="mt-4 text-sm text-faint">Over your allowance? Buy more lines or move up a plan.</p>
      </section>

      <section aria-labelledby="faq-title" className="mt-20 grid gap-8 border-t border-line pt-10 md:grid-cols-[18rem_1fr] md:gap-10">
        <div>
          <h2 id="faq-title" className="text-lg font-medium">Questions</h2>
          <p className="mt-2 text-sm text-muted">How lines, fixes and the plans would work.</p>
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
