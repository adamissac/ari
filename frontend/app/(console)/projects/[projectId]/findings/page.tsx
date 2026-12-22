'use client';

import Link from 'next/link';
import { useState } from 'react';
import { useProject } from '@/components/project';
import { Async, Badge, Button, Empty, Mono, PageTitle, Panel, Time } from '@/components/ui';
import { api } from '@/lib/api';
import { collapseFindings as collapse, findingTab as tabOf, OPEN_REASON } from '@/lib/findings';
import { shortSha } from '@/lib/format';
import { FINDING_STATUS, SEVERITY } from '@/lib/status';
import { useResource } from '@/lib/use-resource';

const TABS = [
  ['confirmed', 'Confirmed'],
  ['fixed', 'Fixed'],
  ['unconfirmed', 'Not proven'],
  ['dismissed', 'Ruled out'],
] as const;
type Tab = (typeof TABS)[number][0];

const NOTE: Record<Tab, string> = {
  confirmed: 'Confirmed on the listed commits. An older result may no longer apply. Check the latest code before changing it.',
  fixed: "These changes passed tests. Check GitHub to see whether they shipped.",
  unconfirmed: "Possible issues only. No test confirmed them. Start with confirmed problems instead.",
  dismissed: 'A test showed the problem is not there, or someone accepted the risk or closed it.',
};

export default function FindingsPage() {
  const { project, selectedRepo } = useProject();
  const findings = useResource(selectedRepo ? `findings:${project.id}:${selectedRepo.id}` : null, s => api().findings(project.id, { signal: s, dedupe: true, repoId: selectedRepo!.id }));
  const assessments = useResource(selectedRepo ? `findings-assessments:${project.id}:${selectedRepo.id}` : null, s => api().assessments(project.id, { signal: s, repoId: selectedRepo!.id }));
  const approvals = useResource(selectedRepo ? `findings-approvals:${project.id}:${selectedRepo.id}` : null, s => api().approvals(project.id, { signal: s, repoId: selectedRepo!.id }), 15000);
  const authority = useResource(`delivery-authority:${project.id}`, s => api().deliveryAuthority(project.id, { signal: s }), 30000);
  const pendingIds = new Set(approvals.status === 'ready' ? approvals.data.items.filter(a => a.subject_type === 'remediation' && a.status === 'pending').map(a => a.subject_id) : []);
  const waiting = approvals.status === 'ready' ? approvals.data.items.filter(a => a.subject_type === 'remediation' && a.status === 'pending').length : 0;
  const automatic = authority.status === 'ready' && !authority.refreshError && authority.data.state === 'active';
  const [tab, setTab] = useState<Tab>('confirmed');
  const latest = assessments.status === 'ready' && !assessments.refreshError
    ? assessments.data.items.find(a => a.repo_id === selectedRepo?.id) : undefined;
  const counts = findings.status === 'ready' ? collapse(findings.data.items).reduce<Record<Tab, number>>((n, g) => { n[tabOf(g.status)]++; return n; }, { confirmed: 0, fixed: 0, unconfirmed: 0, dismissed: 0 }) : null;
  return (
    <div className="flex min-w-0 flex-col gap-6">
      <PageTitle title="Problems" subtitle={selectedRepo?.full_name ?? 'No repository connected'} />
      {!selectedRepo && <Empty>No repository connected. <Link className="text-brand hover:underline" href={`/projects/${project.id}/settings#connect-repo`}>Connect a repository</Link>.</Empty>}
      {selectedRepo && waiting > 0 && (
        <div role="status" data-testid="findings-approval-banner" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-warn/40 bg-warn/10 px-4 py-3 text-sm">
          <p><span className="font-medium text-ink">{waiting} fix{waiting === 1 ? ' is' : 'es are'} waiting for your approval.</span> Review the evidence before approving a proposed change.</p>
          <span className="flex flex-wrap gap-3">
            <Link className="inline-flex items-center rounded-lg bg-brand px-4 py-2 font-medium text-on-brand hover:bg-brand-deep" href={`/projects/${project.id}/approvals?repo=${encodeURIComponent(selectedRepo.id)}`}>Approve fixes</Link>
            {!automatic && <Link className="inline-flex items-center text-brand hover:underline" href={`/projects/${project.id}/settings`}>Settings</Link>}
          </span>
        </div>
      )}
      {selectedRepo && <Panel title="Review history">
      <div role="tablist" aria-label="Finding groups" className="mb-3 flex flex-wrap gap-1">
        {TABS.map(([t, label]) => (
          <button key={t} role="tab" type="button" aria-selected={tab === t} onClick={() => setTab(t)}
            className={`rounded-md px-3 py-1.5 text-sm ${tab === t ? 'bg-panel-2 text-ink ring-1 ring-accent/50' : 'text-muted hover:text-ink'}`}>{label}{counts && <span className="ml-1.5 tabular-nums text-faint">{counts[t]}</span>}</button>
        ))}
      </div>
      <p className="mb-3 text-sm text-muted" data-testid="finding-group-note">{NOTE[tab]}</p>
      {findings.status === 'ready' && <TabBreakdown tab={tab} items={collapse(findings.data.items)} pendingIds={pendingIds} />}
      <Async resource={findings} label="findings">
        {page => {
          const repoItems = page.items;
          const items = collapse(repoItems).filter(f => tabOf(f.status) === tab);
          const earlier = latest ? items.filter(f => f.assessment_id !== latest.id).length : 0;
          if (repoItems.length === 0 && assessments.status === 'ready' && assessments.data.items.length === 0) {
            return (
              <div data-testid="findings-no-review">
                <Empty>Ari has not reviewed {selectedRepo.full_name} yet, so there are no findings. Findings appear here after the first review finishes.</Empty>
                <div className="mt-3 flex justify-center">
                  <Link className="inline-flex items-center rounded-lg bg-brand px-4 py-2 text-sm font-medium text-on-brand hover:bg-brand-deep" href={`/projects/${project.id}/commits?repo=${encodeURIComponent(selectedRepo.id)}#start-assessment`}>Run a review</Link>
                </div>
              </div>
            );
          }
          if (items.length === 0 && tab === 'confirmed' && counts && counts.fixed > 0) {
            return (
              <>
                <Empty>No open confirmed items in this list. {counts.fixed} passed fix tests.</Empty>
                <div className="mt-3 flex justify-center">
                  <Button variant="primary" onClick={() => setTab('fixed')}>View fixed findings</Button>
                </div>
              </>
            );
          }
          if (items.length === 0) return <Empty>{tab === 'unconfirmed' ? 'Nothing unproven.' : tab === 'dismissed' ? 'Nothing ruled out.' : tab === 'fixed' ? 'No fix has been accepted by independent tests yet.' : 'No open confirmed items in this list.'}</Empty>;
          return (
            <>
              {tab === 'confirmed' && (
                <p className="mb-3 text-sm text-muted" data-testid="review-age">
                  {latest?.state === 'COMPLETED' && !latest.error && !findings.refreshError
                    ? `${items.length - earlier} from the latest review · ${earlier} from other reviews. A new review may cover different files or branches.`
                    : 'Showing saved results. No complete latest review could be verified.'}
                  {!selectedRepo.disconnected && <Link className="ml-2 text-brand underline" href={`/projects/${project.id}/commits?repo=${encodeURIComponent(selectedRepo.id)}#start-assessment`}>Review a commit</Link>}
                </p>
              )}
              <div className="hidden min-w-0 overflow-x-auto sm:block" data-testid="findings-table-scroll">
                <table className="w-full min-w-[640px] text-left text-sm">
                  <thead className="text-xs tracking-wider text-faint">
                    <tr><th className="py-1.5 pr-3">Finding</th><th className="pr-4">Status</th><th className="pr-3">Severity</th><th className="pr-3">Commit</th><th>Updated</th></tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {items.map(f => (
                      <tr key={f.id}>
                        <td className="py-2 pr-3"><Link className="hover:text-accent" href={`/projects/${project.id}/findings/${f.id}?repo=${encodeURIComponent(selectedRepo.id)}`}>{f.title}</Link>{f.repeats > 0 && <span className="ml-2 whitespace-nowrap text-xs text-faint" data-testid="finding-repeats">{f.repeats} more record{f.repeats === 1 ? '' : 's'}</span>}</td>
                        <td className="whitespace-nowrap pr-4">{pendingIds.has(f.id) ? <Badge view={WAITING} /> : <Badge view={FINDING_STATUS[f.status]} />}</td>
                        <td className="pr-3">{f.severity ? <Badge view={SEVERITY[f.severity.level]} /> : <span className="text-faint">—</span>}</td>
                        <td className="pr-3"><Mono>{shortSha(f.commit_sha)}</Mono></td>
                        <td className="text-muted"><Time iso={f.updated_at} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="flex min-w-0 flex-col gap-2 sm:hidden" data-testid="findings-mobile-list">
                {items.map(f => (
                  <article key={f.id} className="min-w-0 rounded-md border border-line bg-panel-2/40 p-3" data-testid="finding-mobile-row">
                    <Link className="block break-words hover:text-accent" href={`/projects/${project.id}/findings/${f.id}?repo=${encodeURIComponent(selectedRepo.id)}`}>{f.title}</Link>
                    <div className="mt-2 flex flex-wrap gap-2">
                      <span data-testid="finding-mobile-status">{pendingIds.has(f.id) ? <Badge view={WAITING} /> : <Badge view={FINDING_STATUS[f.status]} />}</span>
                      {f.repeats > 0 && <span className="text-xs text-faint">{f.repeats} more record{f.repeats === 1 ? '' : 's'}</span>}
                      {f.severity && <Badge view={SEVERITY[f.severity.level]} />}
                      <Mono>{shortSha(f.commit_sha)}</Mono>
                      <span className="text-xs text-muted"><Time iso={f.updated_at} /></span>
                    </div>
                  </article>
                ))}
              </div>
            </>
          );
        }}
      </Async>
    </Panel>
      }
    </div>
  );
}

const WAITING = { label: 'Waiting for your approval', tone: 'warn', glyph: '⏸' } as const;

/** Why the proven problems in the Confirmed tab are still open. */
function TabBreakdown({ tab, items, pendingIds }: { tab: Tab; items: readonly { id: string; status: string }[]; pendingIds: ReadonlySet<string> }) {
  if (tab !== 'confirmed') return null;
  const reasons = new Map<string, number>();
  for (const f of items) {
    if (tabOf(f.status) !== tab) continue;
    const reason = pendingIds.has(f.id) ? 'waiting for your approval before Ari writes the fix' : OPEN_REASON[f.status] ?? f.status;
    reasons.set(reason, (reasons.get(reason) ?? 0) + 1);
  }
  if (!reasons.size) return null;
  return (
    <ul className="mb-3 flex flex-col gap-0.5 text-sm text-muted" data-testid="finding-group-breakdown">
      {[...reasons].sort((a, b) => b[1] - a[1]).map(([reason, n]) => <li key={reason}><span className="tabular-nums text-ink">{n}</span> {reason}</li>)}
    </ul>
  );
}
