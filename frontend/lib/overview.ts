import { bucketCounts } from '@/lib/findings';

const RUNNING = new Set([
  'CREATED', 'SCOPE_CHECK', 'INDEXING', 'FUNCTIONAL_REVIEW', 'RECON', 'VALIDATION',
  'ANALYSIS', 'DIAGNOSIS', 'REMEDIATION', 'HARDENING', 'REPORTING',
]);


export interface OverviewInput {
  projectId: string;
  repoCount: number;
  /** Null while scopes are loading or failed to load; never treated as zero. */
  activeScopeCount: number | null;
  monitoringEnabled: boolean;
  assessments: readonly { id: string; state: string; created_at: string }[];
  findings: readonly { status: string; kind: string }[];
}

export interface Overview {
  headline: string;
  detail: string;
  codeOpen: number;
  securityOpen: number;
  /** Suspicions no test has confirmed or ruled out (functional and security). */
  untested: number;
  /** Tests that ran but could not decide (functional and security). */
  inconclusive: number;
  verifiedFixes: number;
  monitoring: 'enabled' | 'disabled';
  action: { label: string; href: string };
}

/** One next step and three counts, taken only from records the page already loaded. */
export function projectOverview(input: OverviewInput): Overview {
  const projectBase = `/projects/${input.projectId}`;
  const latest = [...input.assessments].sort((a, b) => (a.created_at < b.created_at ? 1 : -1))[0];
  const all = bucketCounts(input.findings);
  const codeOpen = bucketCounts(input.findings, 'functional').confirmed;
  const securityOpen = bucketCounts(input.findings, 'security').confirmed;
  const verifiedFixes = all.fixed;
  const base = { codeOpen, securityOpen, untested: all.untested, inconclusive: all.inconclusive, verifiedFixes, monitoring: input.monitoringEnabled ? 'enabled' as const : 'disabled' as const };

  if (input.repoCount === 0) {
    return {
      ...base,
      headline: 'No repository is connected yet.',
      detail: 'Connect a repository before any check can run.',
      action: { label: 'Connect a repository', href: `${projectBase}/settings#connect-repo` },
    };
  }
  if (input.activeScopeCount === null) {
    return {
      ...base,
      headline: 'A repository is connected. Test permissions did not load.',
      detail: 'Ari cannot tell whether testing is approved until they load.',
      action: { label: 'Open test permissions', href: `/projects/${input.projectId}/scopes` },
    };
  }
  if (input.activeScopeCount === 0) {
    return {
      ...base,
      headline: 'A repository is connected. No safe test environment is approved.',
      detail: 'Ari only tests a throwaway copy of your app, and only after a project owner says yes. Owners can approve their own.',
      action: { label: 'Approve testing', href: `/projects/${input.projectId}/scopes` },
    };
  }
  if (!latest) {
    return {
      ...base,
      headline: 'Nothing has been checked yet.',
      detail: 'Testing is approved. Next, check one commit.',
      action: { label: 'Check a commit', href: `${projectBase}/commits#start-assessment` },
    };
  }
  if (RUNNING.has(latest.state)) {
    return {
      ...base,
      headline: 'A check is running.',
      detail: 'Open it to follow along. Each step shows up as it is recorded.',
      action: { label: 'Watch the check', href: `/projects/${input.projectId}/assessments/${latest.id}` },
    };
  }
  if (latest.state === 'AWAITING_APPROVAL') {
    return {
      ...base,
      headline: 'A check is waiting for your approval.',
      detail: 'Approving lets Ari write a fix and re-test it. Nothing is merged or deployed.',
      action: { label: 'Review the proposed fix', href: `/projects/${input.projectId}/approvals` },
    };
  }
  if (latest.state === 'FAILED' || latest.state === 'BUDGET_EXHAUSTED' || latest.state === 'CANCELLED') {
    return {
      ...base,
      headline: latest.state === 'FAILED' ? 'The latest check failed.' : `The latest check is ${latest.state === 'CANCELLED' ? 'cancelled' : 'out of budget'}.`,
      detail: 'Open the check to see what went wrong. This is not a clean result.',
      action: { label: 'Open the check', href: `/projects/${input.projectId}/assessments/${latest.id}` },
    };
  }
  const open = codeOpen + securityOpen;
  const unsure = [
    base.untested > 0 ? `${base.untested} untested suspicion${base.untested === 1 ? '' : 's'}` : null,
    base.inconclusive > 0 ? `${base.inconclusive} inconclusive test result${base.inconclusive === 1 ? '' : 's'}` : null,
  ].filter(Boolean).join(' and ');
  return {
    ...base,
    headline: open > 0
      ? `The latest check finished. ${open} proven problem${open === 1 ? '' : 's'} still need${open === 1 ? 's' : ''} a fix${unsure ? `, plus ${unsure}` : ''}.`
      : unsure ? `The latest check finished. No proven problems, but ${unsure} remain.`
      : 'The latest check finished. No open problems are in this list.',
    detail: 'Proven fixed means Ari re-ran the tests after the fix and the problem was gone. It does not mean the whole app is safe.',
    action: { label: 'See the problems', href: `/projects/${input.projectId}/findings` },
  };
}
