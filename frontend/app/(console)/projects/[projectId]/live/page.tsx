'use client';

import type { LiveCheckState } from '@hackatl/frontend-transport';
import Link from 'next/link';
import { useState } from 'react';
import { completedRuns, LiveResultTable, LiveSiteSetup } from '@/components/live-check';
import { useProject } from '@/components/project';
import { Button, ErrorState, Loading, PageTitle, Panel, Time } from '@/components/ui';
import { ApiError } from '@hackatl/frontend-transport';
import { api } from '@/lib/api';
import { useResource } from '@/lib/use-resource';

export default function LiveCheckPage() {
  const { project, selectedRepo } = useProject();
  const live = useResource(
    `live-check:${project.id}`,
    signal => api().liveCheck(project.id, { signal }),
    3000,
    data => data.enabled && data.checks.some(check => check.state === 'queued' || check.state === 'running'),
  );
  const [override, setOverride] = useState<LiveCheckState | null>(null);
  if (live.status === 'loading') return <Loading label="Loading live check" />;
  if (live.status === 'error') return <ErrorState error={live.error} onRetry={live.reload} />;
  const state = override && live.data.enabled ? override : live.data;
  if (!state.enabled) {
    return (
      <div className="flex flex-col gap-4" data-testid="live-disabled">
        <PageTitle title="Live check" />
        <SupabaseConnection key={project.id} projectId={project.id} />
        <p className="text-sm text-muted">Live checks are unavailable here. Repository checks alone can’t confirm what visitors can see on your site.</p>
        <div className="flex flex-wrap items-center gap-4">
          {selectedRepo ? (
            <Link className="font-semibold text-brand" href={`/projects/${project.id}/findings?repo=${encodeURIComponent(selectedRepo.id)}`}>
              View repository findings
            </Link>
          ) : (
            <Link className="font-semibold text-brand" href={`/projects/${project.id}/settings#connect-repo`}>Connect a repository</Link>
          )}
          <Button onClick={live.reload}>Refresh availability</Button>
        </div>
        {live.refreshError != null && <p role="alert">Couldn’t refresh availability. Try again.</p>}
      </div>
    );
  }
  return <LiveCheck projectId={project.id} state={state} onChange={next => { setOverride(next); live.reload(); }} reload={() => { setOverride(null); live.reload(); }} />;
}

function LiveCheck({ projectId, state, onChange, reload }: {
  projectId: string;
  state: Extract<LiveCheckState, { enabled: true }>;
  onChange: (next: LiveCheckState) => void;
  reload: () => void;
}) {
  const site = state.site;
  const isOwner = site ? site.token !== null : true;
  const runs = completedRuns(state.checks);
  const [latest, previous] = runs;
  const pending = state.checks.find(check => check.state === 'queued' || check.state === 'running');
  const lastFailed = state.checks[0]?.state === 'failed' ? state.checks[0] : null;
  const [password, setPassword] = useState('');
  const [tryWrites, setTryWrites] = useState(false);
  const [busy, setBusy] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);

  const start = async () => {
    setBusy(true);
    setRunError(null);
    try {
      await api().startLiveCheck(projectId, { test_password: password || null, try_writes: tryWrites });
      setPassword('');
      reload();
    } catch (err) {
      setRunError(err instanceof ApiError ? err.error.message : 'Ari could not start the check. Retry in a minute.');
    } finally { setBusy(false); }
  };

  return (
    <div className="flex min-w-0 flex-col gap-6">
      <PageTitle title="Live check" subtitle="Optional for Supabase apps. Using another database? Skip this step. Ari can still review your code." />

      <SupabaseConnection key={projectId} projectId={projectId} />
      {latest?.report && (
        <section data-testid="live-headline" className="rounded-xl border border-line bg-panel p-5">
          <p className="label-mono text-muted">Latest check · <Time iso={latest.finished_at} /></p>
          <h2 className="mt-1 text-xl font-semibold tracking-tight">{latest.report.headline}</h2>
          {state.fixes.length > 0 && (
            <div className="mt-3 text-sm" data-testid="live-fixes">
              <p className="text-muted">Review the related findings and available repair evidence.</p>
              <ul className="mt-1 list-disc pl-5">
                {state.fixes.map(fix => (
                  <li key={fix.finding_id}>
                    <span className="font-mono">{fix.subject}</span>:{' '}
                    <Link className="font-semibold text-brand" href={`/projects/${projectId}/findings/${fix.finding_id}`}>{fix.title}</Link>
                  </li>
                ))}
              </ul>
              <p className="mt-1 text-xs text-muted">Merge the fix, then run the live check again: the previous and latest checks show side by side.</p>
            </div>
          )}
        </section>
      )}

      {latest?.report && (
        <div className={`grid min-w-0 gap-6 ${previous?.report ? 'xl:grid-cols-2' : ''}`}>
          {previous?.report && (
            <Panel title={<>Previous check · <Time iso={previous.finished_at} /></>}><LiveResultTable report={previous.report} label="before" /></Panel>
          )}
          <Panel title={<>Latest check · <Time iso={latest.finished_at} /></>}><LiveResultTable report={latest.report} label="latest" /></Panel>
        </div>
      )}

      {site?.verified && (
        <Panel title="Run the live check">
          <div className="flex flex-col gap-3 text-sm">
            <p className="text-muted">
              Ari loads {site.origin}, takes the database address and public key from its JavaScript, and asks for data as a
              stranger{site.test_email ? ' and as your test account' : ''}. It reaches only your site and that one database address,
              and shows samples redacted.
            </p>
            {site.test_email && (
              state.can_store_test_password
                ? <label className="flex flex-col gap-1">
                    <span>Password for <span className="font-mono">{site.test_email}</span> (used for this run only)</span>
                    <input type="password" data-testid="live-test-password" autoComplete="off" className="input rounded-md border border-line bg-panel-2 px-3 py-2"
                      value={password} onChange={event => setPassword(event.target.value)} />
                  </label>
                : <p className="text-muted">This Ari server cannot store a test password safely, so the check runs as a stranger only.</p>
            )}
            <label className="flex items-center gap-2 text-muted">
              <input type="checkbox" data-testid="live-try-writes" checked={tryWrites} onChange={event => setTryWrites(event.target.checked)} />
              Also try a no-op write: Ari sets one column of one row it can already read to the value it already has.
            </label>
            <div className="flex items-center gap-3">
              <Button variant="primary" data-testid="live-run" disabled={!isOwner || busy || Boolean(pending)} onClick={() => void start()}>
                {pending ? 'Checking…' : busy ? 'Starting…' : 'Run live check'}
              </Button>
              {pending && <span role="status" className="text-xs text-muted" data-testid="live-pending">Running. This page updates when it finishes.</span>}
            </div>
            {runError && <p role="alert" data-testid="live-run-error" className="text-bad">{runError}</p>}
            {lastFailed && !pending && <p role="status" data-testid="live-last-failed" className="text-warn">The last check stopped: {lastFailed.error}</p>}
          </div>
        </Panel>
      )}

      <Panel title={site?.verified ? 'Your live site' : 'Connect your live site'}>
        <LiveSiteSetup projectId={projectId} state={state} onChange={onChange} isOwner={isOwner} />
      </Panel>
    </div>
  );
}

function SupabaseConnection({ projectId }: { projectId: string }) {
  const path = `/api/v1/projects/${encodeURIComponent(projectId)}/supabase`;
  const [status, setStatus] = useState<'idle' | 'loading' | 'ready' | 'owner' | 'disabled' | 'error'>('idle');

  async function check() {
    setStatus('loading');
    try {
      const result = await fetch(path, { cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(10000) });
      const available = result.ok && result.headers.get('content-type')?.startsWith('text/html');
      await result.body?.cancel();
      if (available) setStatus('ready');
      else if (result.status === 403) setStatus('owner');
      else if (result.status === 404) setStatus('disabled');
      else setStatus('error');
    } catch {
      setStatus('error');
    }
  }

  return (
    <section className="rounded-xl border border-line bg-panel p-4 text-sm">
      <h2 className="font-semibold">Supabase monitoring</h2>
      <p className="mb-2 text-muted">Optional daily checks for one project. Only an owner can connect it.</p>
      {status === 'ready' ? (
        <a className="font-semibold text-brand" href={path}>Manage Supabase connection</a>
      ) : (
        <Button onClick={check} disabled={status === 'loading'}>
          {status === 'loading' ? 'Checking access…' : 'Check Supabase access'}
        </Button>
      )}
      {status === 'owner' && <p role="status">Ask a project owner to connect Supabase.</p>}
      {status === 'disabled' && <p role="status">Supabase monitoring is unavailable for this project.</p>}
      {status === 'error' && <p role="alert">Couldn’t check access. Try again.</p>}
    </section>
  );
}
