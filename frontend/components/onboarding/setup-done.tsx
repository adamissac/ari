import Link from 'next/link';
import { LiveSiteOnboarding } from '@/components/live-check';
import { Button } from '@/components/ui';

const WORKSPACE_LINKS = [
  ['Overview', '', 'Review saved evidence and available actions.'],
  ['Problems', '/findings', 'Review confirmed findings and unproven suspicions.'],
  ['Live check', '/live', 'Check your deployed site from the outside, the way a stranger would.'],
  ['Settings', '/settings', 'Change how Ari checks and how fixes arrive.'],
] as const;

export function SetupDone({ projectId, repoId, onBack, firstCheck = null, firstCheckId = null }: {
  projectId: string;
  repoId: string;
  onBack: () => void;
  /** Result of the first full check Finish setup started, if it started one. */
  firstCheck?: 'started' | 'failed' | null;
  firstCheckId?: string | null;
}) {
  const base = `/projects/${projectId}`;
  const repoQuery = `repo=${encodeURIComponent(repoId)}`;

  return (
    <section data-testid="setup-done" className="rounded-xl border border-line bg-panel p-5 sm:p-6">
      <p className="text-sm font-semibold text-ok">Setup complete</p>
      <h2 className="mt-1 text-xl font-semibold tracking-tight">{firstCheck === 'failed' ? 'Your review needs attention' : 'See your review status'}</h2>
      <p className="mt-1 text-sm text-muted">Overview shows your latest review. Open a result to see the evidence and what you can do next.</p>
      {firstCheck === 'started' && (
        <p role="status" data-testid="setup-first-check" className="mt-3 text-sm text-ok">
          Ari started the first full check of this repository.{' '}
          {firstCheckId && <Link className="font-semibold text-brand" href={`${base}/assessments/${firstCheckId}?${repoQuery}`}>Watch it run</Link>}
        </p>
      )}
      {firstCheck === 'failed' && (
        <p role="status" data-testid="setup-first-check" className="mt-3 text-sm text-warn">
          The first full check did not start. Start it from{' '}
          <Link className="font-semibold text-brand" href={`${base}/commits?${repoQuery}#start-assessment`}>Checked commits</Link>.
        </p>
      )}
      <div className="mt-5 flex flex-wrap items-center gap-3">
        <a href={`${base}?${repoQuery}`} className="btn inline-flex min-h-11 items-center rounded-lg bg-brand px-4 text-sm font-medium text-on-brand hover:bg-brand-deep">Open Overview</a>
        <Button onClick={onBack}>Back to setup</Button>
      </div>
      <LiveSiteOnboarding projectId={projectId} />
      <details className="mt-5">
        <summary className="cursor-pointer text-sm font-medium text-brand">Where to find everything</summary>
      <div className="mt-5 divide-y divide-line border-y border-line">
        {WORKSPACE_LINKS.map(([label, route, description]) => (
          <div key={label} className="py-3">
            <Link href={`${base}${route}?${repoQuery}`} className="font-semibold text-ink hover:text-brand">{label}</Link>
            <p className="mt-1 text-sm text-muted">{description}</p>
          </div>
        ))}
      </div>
      </details>
    </section>
  );
}
