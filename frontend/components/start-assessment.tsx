'use client';

import { ApiError } from '@hackatl/frontend-transport';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useState, type FormEvent } from 'react';
import { useProject } from '@/components/project';
import { Button, Empty, ErrorState, Field, inputClass, Mono, Panel } from '@/components/ui';
import { api, idempotencyKey } from '@/lib/api';
import { assessmentSelection } from '@/lib/assessment-selection';
import { START_ASSESSMENT_NOTE } from '@/lib/start-assessment';
import { effectiveScopeStatus } from '@/lib/status';
import { useResource } from '@/lib/use-resource';

const SHA = /^[0-9a-f]{7,40}$/;

export function StartAssessment({ onStarted }: { onStarted: () => void }) {
  const { project, selectedRepo } = useProject();
  const router = useRouter();
  // A commit chosen elsewhere (Commits list, a failed run's "start a new check") prefills the field.
  const commit = useSearchParams().get('commit')?.toLowerCase() ?? '';
  const scopes = useResource(`scopes:${project.id}`, signal => api().scopes(project.id, { signal }));
  const [scopeId, setScopeId] = useState('');
  const [sha, setSha] = useState(() => (SHA.test(commit) ? commit : ''));
  // Selecting another commit on the same page changes ?commit= without remounting this form.
  const [seenCommit, setSeenCommit] = useState(commit);
  if (commit !== seenCommit) {
    setSeenCommit(commit);
    setSha(SHA.test(commit) ? commit : '');
  }
  const [key, setKey] = useState<{ sig: string; value: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const active = scopes.status === 'ready' ? scopes.data.items.filter(scope => effectiveScopeStatus(scope) === 'active') : [];
  const selection = assessmentSelection(selectedRepo?.id ?? '', scopeId, selectedRepo ? [selectedRepo] : [], active);
  const conflict = error instanceof ApiError && error.status === 409 && error.error.code === 'IDEMPOTENCY_CONFLICT';

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!selectedRepo) return;
    const sig = `${project.id}|${selectedRepo.id}|${selection.scopeId}|${sha.trim()}`;
    const actionKey = key?.sig === sig ? key.value : idempotencyKey('assessment');
    setKey({ sig, value: actionKey });
    setBusy(true);
    setError(null);
    try {
      const assessment = await api().startAssessment(project.id, {
        scope_id: selection.scopeId,
        repo_id: selectedRepo.id,
        commit_sha: sha.trim() || null,
        snapshot_id: null,
        budget: null,
      }, actionKey);
      onStarted();
      router.push(`/projects/${project.id}/assessments/${assessment.id}?repo=${encodeURIComponent(selectedRepo.id)}`);
    } catch (err) { setError(err); } finally { setBusy(false); }
  };

  return (
    <Panel title="Check a commit" id="start-assessment">
      <p className="mb-3 text-sm text-muted" data-testid="start-assessment-note">{START_ASSESSMENT_NOTE}</p>
      {!selectedRepo ? <Empty>Connect a repository first.</Empty> : (
        <>
          <p className="mb-3 text-sm text-muted">Repository <Mono className="text-ink">{selectedRepo.full_name}</Mono></p>
          <form onSubmit={submit} className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <Field label="Test permission" hint={scopes.status === 'ready' && selection.scopes.length === 0
              ? 'No approved test permission covers this repository yet.'
              : undefined}>
              <select className={inputClass} value={selection.scopeId} onChange={event => setScopeId(event.target.value)} required name="scope">
                <option value="">Select…</option>
                {selection.scopes.map(scope => <option key={scope.id} value={scope.id}>{scopeLabel(scope.name, selectedRepo)}</option>)}
              </select>
            </Field>
            {scopes.status === 'ready' && selection.scopes.length === 0 && (
              <p className="text-xs text-muted sm:col-span-3">Ask for and approve one under <Link className="text-brand hover:underline" href={`/projects/${project.id}/scopes?repo=${encodeURIComponent(selectedRepo.id)}`}>More → Test permissions</Link>.</p>
            )}
            <Field label="Commit ID" hint="Leave blank to check the newest commit on your main branch.">
              <input className={`${inputClass} font-mono`} value={sha} onChange={event => setSha(cleanSha(event.target.value))} pattern="[0-9a-f]{7,40}" name="commit_sha" placeholder="optional" />
            </Field>
            <div className="flex items-end">
              <Button type="submit" variant="primary" disabled={busy || !selection.scopeId || (sha !== '' && !SHA.test(sha))}>Start a check</Button>
            </div>
            {error !== null && <div className="sm:col-span-3">
              <ErrorState error={error} context="Check not started" />
              {conflict && <div className="mt-2 text-sm">
                <p>This looks like a repeat of an earlier request. Look at the list of checks first: the earlier one may already be running.</p>
                <Button type="button" className="mt-2" disabled={busy} onClick={() => { setKey(null); setError(null); }}>
                  Start fresh
                </Button>
                <p className="mt-1 text-xs text-muted">Then press Start a check again. This may start a second check.</p>
              </div>}
            </div>}
          </form>
        </>
      )}
    </Panel>
  );
}

/** Scopes created from Setup are named after the repository ID; show its name instead. */
function scopeLabel(name: string, repo: { id: string; full_name: string }): string {
  return name === `Authorize ${repo.id}` ? `Sandbox testing for ${repo.full_name}` : name;
}

/** Accepts what people paste: surrounding spaces, capitals, or a GitHub commit URL. */
export function cleanSha(raw: string): string {
  const value = raw.trim().toLowerCase();
  return value.match(/\/commit\/([0-9a-f]{7,40})/)?.[1] ?? value;
}
