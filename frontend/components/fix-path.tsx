'use client';

import type { Assessment, FixRequest, Problem, ProblemList } from '@hackatl/frontend-transport';
import Link from 'next/link';
import { useState } from 'react';
import { Term } from '@/components/term';
import { Button, ErrorState, Loading } from '@/components/ui';
import { api } from '@/lib/api';
import { shortSha } from '@/lib/format';
import type { Resource } from '@/lib/use-resource';

/**
 * The product in one line: connect → what a stranger can see → fix it → proven fixed.
 * Each stop is a real state read from the API, never a decoration.
 */



type StopState = 'done' | 'now' | 'later' | 'alert';
interface Stop { title: string; detail: string; state: StopState }

export function pathStops({ connected, assessments, problems }: {
  connected: boolean;
  assessments: Assessment[] | null;
  problems: ProblemList | null;
}): Stop[] {
  const latest = assessments?.[0];
  const checked = assessments?.some(a => a.state === 'COMPLETED') ?? false;
  const open = problems?.open ?? 0;
  const fixed = problems?.fixed ?? 0;
  const prs = problems?.items.filter(p => p.fix?.pr_url).length ?? 0;
  return [
    { title: 'Connected', detail: connected ? 'Repository connected.' : 'Connect your repository to start.', state: connected ? 'done' : 'now' },
    {
      title: 'Repository review',
      detail: !assessments ? 'Review status unavailable.'
        : latest && latest.state !== 'COMPLETED' ? 'Last recorded state: ' + latest.state.toLowerCase().replaceAll('_', ' ') + '.'
        : !checked ? 'Not checked yet.'
        : !problems ? 'Results unavailable.'
        : open === 0 ? 'No open problems reported.'
        : `${open} open ${open === 1 ? 'problem' : 'problems'}.`,
      state: !connected ? 'later' : !checked || !problems || latest?.state !== 'COMPLETED' ? 'now' : open > 0 ? 'alert' : 'done',
    },
    {
      title: 'Fix it',
      detail: prs > 0 ? `${prs} fix ${prs === 1 ? 'pull request' : 'pull requests'} opened.` : open > 0 ? 'Press Fix it on a problem below.' : 'Nothing to fix yet.',
      state: prs > 0 ? 'done' : open > 0 ? 'now' : 'later',
    },
    {
      title: 'Proven fixed',
      detail: fixed > 0 ? `${fixed} proven fixed by a fresh check.` : 'Merge the fix; Ari re-checks on the push.',
      state: fixed > 0 ? 'done' : 'later',
    },
  ];
}

export function FixPath({ stops }: { stops: Stop[] }) {
  return (
    <ol className="fix-path" aria-label="Your path" data-testid="fix-path">
      {stops.map((stop, i) => (
        <li key={stop.title} className="fix-path-stop" data-state={stop.state} aria-current={stop.state === 'now' || stop.state === 'alert' ? 'step' : undefined}>
          <span className="fix-path-mark" aria-hidden="true">{stop.state === 'done' ? '✓' : i + 1}</span>
          <span className="min-w-0">
            <span className="fix-path-title">{stop.title}</span>
            <span className="fix-path-detail">{stop.detail}</span>
          </span>
        </li>
      ))}
    </ol>
  );
}

const FIX_WORDS: Record<FixRequest['state'], string> = {
  queued: 'Starting',
  drafting: 'Writing the fix',
  proving: 'Testing the fix',
  opening_pr: 'Opening the pull request',
  pr_opened: 'Pull request opened',
  drafted: 'Fix written, not opened',
  proven: 'Fix proven, not opened',
  failed: 'Fix did not work',
};
const WORKING = new Set<FixRequest['state']>(['queued', 'drafting', 'proving', 'opening_pr']);

export function fixInProgress(fix: FixRequest | null | undefined): boolean {
  return !!fix && WORKING.has(fix.state);
}

/** The single action on a problem, and what happened to it. */
export function FixAction({ problem, canFix, onChange }: { problem: Problem; canFix: boolean; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const fix = problem.fix;
  if (problem.state === 'fixed') {
    return (
      <p className="problem-status is-fixed" data-testid="problem-fixed">
        <span aria-hidden="true">✓ </span><Term t="proven_fixed">Proven fixed</Term>
        {problem.fixed_in && <span className="text-muted"> in <span className="font-mono">{shortSha(problem.fixed_in.commit_sha)}</span></span>}
      </p>
    );
  }
  const ask = async () => {
    setBusy(true);
    setError(null);
    try {
      await api().requestFix(problem.finding_id);
      onChange();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const working = fixInProgress(fix);
  const again = fix && (fix.state === 'failed' || fix.state === 'drafted' || fix.state === 'proven');
  return (
    <div className="flex min-w-0 flex-col items-start gap-2" data-testid="fix-action">
      {fix && (
        <p role="status" aria-live="polite" className={`problem-status ${fix.state === 'failed' ? 'is-bad' : ''}`} data-testid="fix-state">
          {working && <span aria-hidden="true" className="loading-dot" />}{FIX_WORDS[fix.state]}
          {fix.pr_url && <> · <a className="text-brand underline-offset-2 hover:underline" href={fix.pr_url} target="_blank" rel="noreferrer">Review the <Term t="pull_request">pull request</Term></a></>}
        </p>
      )}
      {fix?.message && !fix.pr_url && <p className="max-w-prose text-sm text-muted">{fix.message}</p>}
      {fix?.proof && (
        <p className="text-sm text-muted" data-testid="fix-proof">
          {fix.proof.proven ? 'Tested on a throwaway copy of your database: another user can no longer read or change these rows.' : 'The test on a throwaway database did not pass.'}
        </p>
      )}
      {problem.fixable && canFix && !working && fix?.state !== 'pr_opened' && (
        <Button variant="primary" onClick={() => void ask()} disabled={busy} data-testid="fix-it">
          {busy ? 'Starting…' : again ? 'Try Fix it again' : 'Fix it'}
        </Button>
      )}
      {problem.fixable && !canFix && !fix && <p className="text-sm text-muted">Only a project owner can press Fix it.</p>}
      {!problem.fixable && <p className="text-sm text-muted">Ari can&apos;t write this fix by itself yet. Open the problem for the steps.</p>}
      {fix?.files && !fix.pr_url && <FixFiles files={fix.files} />}
      {error !== null && <ErrorState error={error} context="Fix it did not start" />}
    </div>
  );
}

function FixFiles({ files }: { files: Record<string, string> }) {
  return (
    <details className="w-full min-w-0">
      <summary className="cursor-pointer text-sm text-brand">Show the <Term t="migration">migration</Term> Ari wrote</summary>
      {Object.entries(files).map(([path, sql]) => (
        <div key={path} className="mt-2 min-w-0">
          <p className="font-mono text-xs text-muted">{path}</p>
          <pre className="mt-1 max-h-64 overflow-auto rounded-md bg-night p-3 text-xs">{sql}</pre>
        </div>
      ))}
    </details>
  );
}

export function ProblemRow({ problem, href, canFix, onChange }: { problem: Problem; href: string; canFix: boolean; onChange: () => void }) {
  return (
    <li className="problem-row" data-state={problem.state} data-testid="problem">
      <div className="min-w-0">
        <p className="problem-what">
          <Link href={href} className="hover:underline">{problem.what}</Link>
        </p>
        <p className="problem-why">{problem.why}</p>
      </div>
      <FixAction problem={problem} canFix={canFix} onChange={onChange} />
    </li>
  );
}

export function ProblemsSection({ resource, projectId, repoId, canFix }: {
  resource: Resource<ProblemList>;
  projectId: string;
  repoId: string;
  canFix: boolean;
}) {
  if (resource.status === 'loading') return <Loading label="Loading what a stranger can see" />;
  if (resource.status === 'error') return <ErrorState error={resource.error} onRetry={resource.reload} context="Could not load problems" />;
  const { items } = resource.data;
  if (items.length === 0) {
    return <p className="empty-state rounded-lg border border-dashed border-control/60 px-4 py-8 text-center text-sm text-muted" data-testid="problems-empty">No problems yet. Ari lists here anything a stranger could read or change, as soon as a check finishes.</p>;
  }
  return (
    <ul className="problem-list" data-testid="problems">
      {items.map(p => (
        <ProblemRow
          key={p.key}
          problem={p}
          canFix={canFix}
          onChange={resource.reload}
          href={`/projects/${projectId}/findings/${p.finding_id}?repo=${encodeURIComponent(repoId)}`}
        />
      ))}
    </ul>
  );
}
