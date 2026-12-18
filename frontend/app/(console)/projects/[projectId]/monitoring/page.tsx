'use client';

import type { MonitoringEvent } from '@hackatl/frontend-transport';
import Link from 'next/link';
import { DefenseSwitch } from '@/components/defense-switch';
import { DeliverySwitch } from '@/components/delivery-switch';
import { useProject } from '@/components/project';
import { Async, Badge, Details, Empty, Mono, PageTitle, Panel, StatGrid, Tag, Time } from '@/components/ui';
import { api } from '@/lib/api';
import { shortSha } from '@/lib/format';
import { monitoringSummary } from '@/lib/monitoring';
import { EVENT_STATUS } from '@/lib/status';
import { useResource } from '@/lib/use-resource';

export default function MonitoringPage() {
  const { project, selectedRepo, reloadProject } = useProject();
  const events = useResource(`events:${project.id}`, s => api().monitoringEvents(project.id, { signal: s }), 10000);
  const reassess = useResource(`reassess:${project.id}`, s => api().reassessments(project.id, { signal: s }), 10000);
  const repoEvents = events.status === 'ready' && selectedRepo
    ? events.data.items.filter(event => event.repo_id === selectedRepo.id)
    : [];
  const unassignedEventCount = events.status === 'ready'
    ? events.data.items.filter(event => event.repo_id === null).length
    : 0;
  const repoReassessments = reassess.status === 'ready' && selectedRepo
    ? reassess.data.items.filter(request => request.repo_id === selectedRepo.id)
    : [];
  const summary = monitoringSummary({
    monitoringEnabled: project.settings.monitoring_policy.enabled,
    eventsKnown: events.status === 'ready',
    eventCount: repoEvents.length,
    simulatedCount: repoEvents.filter(event => event.simulated).length,
    eventsTruncated: events.status === 'ready' && events.data.items.length >= 50,
  });
  return (
    <div className="flex min-w-0 flex-col gap-6">
      <PageTitle title="Push history" subtitle={selectedRepo ? <>Every push Ari received for <span className="font-mono text-ink">{selectedRepo.full_name}</span>, and the checks it started.</> : 'Connect a repository to see its pushes.'}
        actions={<div className="flex flex-wrap gap-3"><DefenseSwitch project={project} onChange={() => reloadProject()} /><DeliverySwitch project={project} onChange={() => reloadProject()} /></div>} />
      <StatGrid testId="monitoring-stats" items={[
        { label: 'Pushes received', value: events.status === 'ready' ? repoEvents.length : '…' },
        { label: 'Test pushes (not real)', value: events.status === 'ready' ? repoEvents.filter(event => event.simulated).length : '…' },
        { label: 'Checks started', value: reassess.status === 'ready' ? repoReassessments.length : '…' },
      ]} />
      <div className="grid min-w-0 grid-cols-1 gap-6 xl:grid-cols-[3fr_2fr]">
        <Panel title="Pushes">
          <Async resource={events} label="pushes">
            {page => <EventFeed items={selectedRepo ? page.items.filter(event => event.repo_id === selectedRepo.id) : []} />}
          </Async>
        </Panel>
        <Panel title="Checks started by a push">
          <Async resource={reassess} label="push checks">
            {page => {
              const items = selectedRepo ? page.items.filter(request => request.repo_id === selectedRepo.id) : [];
              return items.length === 0 ? <Empty>No push has started a check yet. Turn on Check every push above and push a commit.</Empty> : (
              <ul className="divide-y divide-line text-sm">
                {items.map(r => (
                  <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                    <span className="flex flex-wrap items-center gap-2">
                      <Tag tone={r.status === 'blocked_no_scope' ? 'warn' : r.status === 'started' ? 'ok' : 'neutral'}>{r.status === 'blocked_no_scope' ? 'needs test permission' : r.status.replaceAll('_', ' ')}</Tag>
                      commit <Mono>{shortSha(r.head_sha)}</Mono> · {r.event_ids.length} push{r.event_ids.length === 1 ? '' : 'es'}
                    </span>
                    <span className="text-xs text-muted">
                      {r.assessment_id ? <Link className="text-accent hover:underline" href={`/projects/${project.id}/assessments/${r.assessment_id}`}>Open the check</Link> : r.reason} · <Time iso={r.created_at} />
                    </span>
                  </li>
                ))}
              </ul>
              );
            }}
          </Async>
        </Panel>
      </div>
      <Details summary="About this page">
        <p data-testid="monitoring-summary">{summary}</p>
        {unassignedEventCount > 0 && <p>{unassignedEventCount} push{unassignedEventCount === 1 ? '' : 'es'} could not be matched to a repository and {unassignedEventCount === 1 ? 'is' : 'are'} not listed here.</p>}
        <p>GitHub tells Ari about each push. This page refreshes every 10 seconds.</p>
      </Details>
    </div>
  );
}

function EventFeed({ items }: { items: MonitoringEvent[] }) {
  const { project } = useProject();
  if (items.length === 0) {
    return <Empty>No pushes received yet. Push a commit to this repository and it shows up here within a few seconds.</Empty>;
  }
  const last = items[0];
  return (
    <>
      <p className="mb-2 text-xs text-muted">Last received <Time iso={last?.received_at} /> · {items.length} most recent pushes</p>
      <ol className="divide-y divide-line" data-testid="monitoring-feed">
        {items.map(e => (
          <li key={e.id} className="py-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <Tag tone="accent">{e.source}</Tag>
              <Tag>{e.type.replace('_', ' ')}</Tag>
              {e.simulated && <Tag tone="warn">test push, not real</Tag>}
              <Badge view={EVENT_STATUS[e.status]} />
              <span className="text-xs text-muted">{e.ref ?? ''}{e.pr_number ? ` · PR #${e.pr_number}` : ''} · received <Time iso={e.received_at} /></span>
            </div>
            {e.commit_range && <p className="mt-1 text-xs text-muted">commits <Mono>{shortSha(e.commit_range.base_sha)}</Mono> → <Mono>{shortSha(e.commit_range.head_sha)}</Mono></p>}
            {e.status_reason && <p className="mt-1 text-xs text-muted">{e.status_reason}</p>}
            {e.impact && (
              <p className="mt-1 text-xs text-muted">
                Touched {e.impact.changed_paths.length} file{e.impact.changed_paths.length === 1 ? '' : 's'}{e.impact.findings.length > 0 ? <> and {e.impact.findings.length} known problem{e.impact.findings.length === 1 ? '' : 's'}: {e.impact.findings.map((f, i) => <Link key={f} className="text-accent hover:underline" href={`/projects/${project.id}/findings/${f}`}>{i > 0 ? ', ' : ''}problem {i + 1}</Link>)}</> : ''}
              </p>
            )}
          </li>
        ))}
      </ol>
    </>
  );
}
