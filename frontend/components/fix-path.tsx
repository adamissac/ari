'use client';

import type { DeliveryAuthority, Assessment, FixRequest, Problem, ProblemList } from '@hackatl/frontend-transport';
import Link from 'next/link';
import { useState } from 'react';
import { Term } from '@/components/term';
import { Button, ErrorState, Loading } from '@/components/ui';
import { api } from '@/lib/api';
import { shortSha } from '@/lib/format';
import type { Resource } from '@/lib/use-resource';

// Older servers lack the evidence and permission fields. Fail closed on those responses.
type EvidenceProblem = Problem & { request_blocker?: string | null; draft_only?: boolean; evidence_state?: string; can_request?: boolean; incomplete_review?: boolean; previous_observation?: boolean };

export function deliveryCopy(authority: DeliveryAuthority | null): string {
  if (!authority) return 'Automatic delivery status unavailable. Check Settings before relying on it.';
  if (authority.state !== 'active' || authority.effective_mode === 'manual') {
    return authority.state === 'manual' ? 'Manual mode. Review proposed changes yourself.' : 'Automatic delivery is inactive. Check owner authorization in Settings.';
  }
  if (authority.effective_mode === 'auto' && authority.direct_commits_allowed) {
    return 'Auto-commit can apply eligible verified changes directly. Check the commit before deploying.';
  }
  return authority.configured_mode === 'auto'
    ? 'Direct commits are disabled here. Eligible verified changes can open pull requests.'
    : 'Eligible verified changes can open pull requests for review.';
}

export function settledProblems(resource: Resource<ProblemList>, ready: boolean) {
  return ready && resource.status === 'ready' && resource.refreshError == null ? resource.data : null;
}

type StopState = 'done' | 'now' | 'later' | 'alert';
interface Stop { title: string; detail: string; state: StopState }

export function pathStops({ connected, disconnected = false, assessments, problems }: {
  connected: boolean;
  /** The selected repository was disconnected: saved results still show, new pushes don't. */
  disconnected?: boolean;
  assessments: Assessment[] | null;
  problems: ProblemList | null;
}): Stop[] {
  const latest = assessments?.[0];
  const checked = assessments?.some(a => a.state === 'COMPLETED') ?? false;
  const open = problems?.open ?? 0;
  const confirmed = problems?.items.filter((p: EvidenceProblem) => p.state === 'open' && p.evidence_state === 'confirmed').length ?? 0;
  const fixed = problems?.fixed ?? 0;
  const prs = problems?.items.filter(p => p.fix?.pr_url).length ?? 0;
  return [
    connected && disconnected
      ? { title: 'Disconnected', detail: 'Repository disconnected. Reconnect it to review new pushes; saved results are below.', state: 'alert' }
      : { title: 'Connected', detail: connected ? 'Repository connected.' : 'Connect your repository to start.', state: connected ? 'done' : 'now' },
    {
      title: 'Repository review',
      detail: !assessments ? 'Review status unavailable.'
        : latest?.error ? 'The latest review recorded an error.'
        : latest?.state === 'FAILED' ? 'The review stopped before it finished.'
        : latest?.state === 'CANCELLED' ? 'Review cancelled.'
        : latest?.state === 'BUDGET_EXHAUSTED' ? 'The review reached its limit.'
        : latest && latest.state !== 'COMPLETED' ? 'No final result yet.'
        : !checked ? 'Not checked yet.'
        : !problems ? 'Results unavailable.'
        : open === 0 ? 'No current items reported. Coverage may be incomplete.'
        : `${confirmed} confirmed · ${open - confirmed} not proven.`,
      state: !connected ? 'later' : !checked || !problems || latest?.error || latest?.state !== 'COMPLETED' ? 'now' : confirmed > 0 ? 'alert' : 'now',
    },
    {
      title: 'Next step',
      detail: prs > 0 ? `${prs} fix ${prs === 1 ? 'pull request' : 'pull requests'} opened.` : open > 0 ? 'Open an item to see what Ari found.' : 'Review results when available.',
      state: prs > 0 ? 'done' : open > 0 ? 'now' : 'later',
    },
    {
      title: 'Recheck',
      detail: fixed > 0 ? `${fixed} no longer flagged in the latest review.` : 'Run a fresh review after changes.',
      state: fixed > 0 ? 'now' : 'later',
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
  drafting: 'Drafting a candidate',
  proving: 'Testing a candidate',
  opening_pr: 'Opening the pull request',
  pr_opened: 'Pull request opened',
  drafted: 'Untested draft · no pull request',
  proven: 'Sandbox tests passed · no pull request',
  failed: 'Candidate request stopped',
};
const WORKING = new Set<FixRequest['state']>(['queued', 'drafting', 'proving', 'opening_pr']);

export function fixInProgress(fix: FixRequest | null | undefined): boolean {
  return !!fix && WORKING.has(fix.state);
}

/** The single action on a problem, and what happened to it. */
const BLOCKERS = new Map([
  ['recommendations_only', 'This server only gives advice. Make the change in your repository, then review the new commit.'],
  ['owner_required', 'Ask an organization owner to request this change.'],
  ['scope_inactive', 'Check the repository connection and ask an owner to approve a new sandbox review.'],
  ['sandbox_required', 'Ask an owner to include sandbox testing in a new review.'],
  ['approver_changed', 'The original approver is no longer an owner. Ask a current owner to approve a new review.'],
  ['remediation_unapproved', 'A change in this review lacks approval. Check Approvals before requesting another change.'],
]);

export function FixAction({ problem, canFix, onChange }: { problem: EvidenceProblem; canFix: boolean; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const eligible = problem.evidence_state === 'confirmed' || problem.evidence_state === 'unproven';
  if (!eligible) return <p className="text-sm text-muted">Review the recorded evidence before taking action.</p>;
  const fix = problem.fix;
  if (problem.state === 'fixed') {
    return (
      <p className="problem-status" data-testid="problem-fixed">
        No longer flagged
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
  const draft = problem.draft_only === true;
  const unknown = problem.draft_only == null;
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
          {fix.proof.proven ? 'The candidate passed the isolated access tests. Live access has not been verified.' : 'The test on a throwaway database did not pass.'}
        </p>
      )}
      {problem.fixable && canFix && problem.can_request === true && !(draft && fix?.state === 'drafted') && !working && fix?.state !== 'pr_opened' && (
        <>
        <p className="text-sm text-muted">{
          draft ? 'Ari can write a suggested database change here. It cannot test it or open a pull request. Review and test the draft before use.'
          : unknown ? 'Ari can prepare a draft. Testing and delivery depend on the server settings.'
          : 'Ari can open a pull request only if sandbox tests reproduce the issue and verify the change. This action never auto-commits.'
        }</p>
        <Button variant="primary" onClick={() => void ask()} disabled={busy} data-testid="fix-it">
          {busy ? 'Starting…' : draft ? 'Draft a change' : unknown ? 'Prepare a change' : again ? 'Retry candidate test' : 'Test a candidate'}
        </Button>
        </>
      )}
      {problem.fixable && (!canFix || problem.can_request !== true) && !fix && <p className="text-sm text-muted">{BLOCKERS.get(problem.request_blocker ?? '') ?? 'Check the repository connection and finish a review before requesting a change.'}</p>}
      {!problem.fixable && <p className="text-sm text-muted">{problem.evidence_state === 'unproven' ? 'No test confirmed this. Check whether the code still allows the reported behavior before editing it.' : 'Ari has no automatic change for this result. Check the affected code on your current branch, then review the new commit.'}</p>}
      {fix?.files && !fix.pr_url && <FixFiles files={fix.files} />}
      {error !== null && <ErrorState error={error} context="Candidate request failed" />}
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

export function ProblemRow({ problem, href, canFix, onChange }: { problem: EvidenceProblem; href: string; canFix: boolean; onChange: () => void }) {
  return (
    <li className="problem-row" data-state={problem.state} data-testid="problem">
      <div className="min-w-0">
        {problem.incomplete_review && problem.previous_observation &&
          <p data-testid="previous-evidence" className="text-sm text-warn">Earlier observation · no complete recheck</p>}
        <p className="problem-what">
          <Link href={href} className="hover:underline">{problem.evidence_state === 'confirmed' || problem.evidence_state === 'unproven' ? problem.what : 'Review evidence unavailable'}</Link>
        </p>
        <p className="problem-why">{problem.evidence_state === 'confirmed' || problem.evidence_state === 'unproven' ? problem.why : 'Open the finding to check its status.'}</p>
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
  if (resource.status === 'loading') return <Loading label="Loading review evidence" />;
  if (resource.status === 'error') return <ErrorState error={resource.error} onRetry={resource.reload} context="Could not load problems" />;
  if (resource.refreshError != null) return <ErrorState error={resource.refreshError} onRetry={resource.reload} context="Could not refresh problems" />;
  const { items } = resource.data;
  if (items.length === 0) {
    return <p className="empty-state rounded-lg border border-dashed border-control/60 px-4 py-8 text-center text-sm text-muted" data-testid="problems-empty">No items reported by completed reviews. This does not verify live access.</p>;
  }
  return (
    <>
    {items.some((p: EvidenceProblem) => p.incomplete_review) &&
      <p role="status" className="text-sm text-warn" data-testid="incomplete-review">Review incomplete. Saved evidence is shown. A missing result does not prove a repair.</p>}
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
    </>
  );
}
