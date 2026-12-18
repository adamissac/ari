'use client';

import type { Repository } from '@hackatl/frontend-transport';
import { ApiError } from '@hackatl/frontend-transport';
import { useState } from 'react';
import { Button, ErrorState, Loading, Tag } from '@/components/ui';
import { api } from '@/lib/api';
import { useResource } from '@/lib/use-resource';

type RecipeEvent = {
  action: string;
  subject_id: string;
  at: string;
  details: Record<string, unknown>;
};

type RecipeAuditResult = { items: RecipeEvent[]; truncated: boolean };

export async function loadRecipeAudit(projectId: string, repoId: string, signal: AbortSignal): Promise<RecipeAuditResult> {
  const items: RecipeEvent[] = [];
  let cursor: string | undefined;
  for (let pageNumber = 0; pageNumber < 4; pageNumber += 1) {
    const page = await api().auditEvents(projectId, { signal, limit: 500, ...(cursor === undefined ? {} : { cursor }) });
    items.push(...page.items);
    if (page.items.some(event => event.action.startsWith('recipe.') && event.subject_id === repoId)) {
      return { items, truncated: false };
    }
    if (page.next_cursor === null) return { items, truncated: false };
    cursor = page.next_cursor;
  }
  return { items, truncated: cursor !== undefined };
}

function reasonText(event: RecipeEvent): string {
  return typeof event.details.reason === 'string' ? event.details.reason : 'No reason provided.';
}

/**
 * What an unsupported result means for the owner, in plain words. Keyed by the backend's
 * stable `code`; older events without one fall back to the recorded reason.
 */
export function unsupportedExplanation(event: RecipeEvent): { what: string; next: string } {
  const code = typeof event.details.code === 'string' ? event.details.code : null;
  if (code === 'harness_exists') {
    return {
      what: 'This repository already has deploy/sandbox_target.py, so Ari will not write a recipe over it.',
      next: 'Add build_recipe.json yourself, or remove that file and check again.',
    };
  }
  if (code === 'no_runnable_app' && event.details.stack === 'supabase') {
    return {
      what: 'This looks like a Supabase app with no server Ari can start in its sandbox yet.',
      next: 'Each review still reads your Supabase migrations and browser code and flags what they expose: tables without row-level security, policies that let anyone write, and keys that reach the browser. Those findings stay unconfirmed, because nothing was run against your database.',
    };
  }
  if (code === 'no_runnable_app') {
    return {
      what: 'Ari could not find a part of this app it can start in its sandbox yet. Today it can start a FastAPI app, or a Node app with API routes or Firestore security rules.',
      next: 'Ari still reviews each commit and flags what it finds. Those findings stay unconfirmed until it can run the app, because Ari only calls a finding confirmed after a real test proves it.',
    };
  }
  return { what: reasonText(event), next: 'You can still run reviews. Findings stay unconfirmed until Ari can run the app.' };
}

function httpsUrl(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' ? url.toString() : null;
  } catch {
    return null;
  }
}

/** One line for the setup summary: whether Ari can run the app, and what it still does if not. */
export function unsupportedSummary(event: RecipeEvent): string {
  const supabase = event.details.code === 'no_runnable_app' && event.details.stack === 'supabase';
  return supabase
    ? 'Not possible yet (Supabase app with no server). Ari still reads your migrations and code.'
    : 'Not possible yet. Ari still reads your code.';
}

function Result({ event, compact }: { event: RecipeEvent; compact: boolean }) {
  if (compact) {
    if (event.action === 'recipe.unsupported') return <span className="text-sm text-warn" data-testid="recipe-unsupported-summary">{unsupportedSummary(event)}</span>;
    const status = event.action === 'recipe.pr_opened'
      ? { label: 'PR opened', tone: 'info' as const }
      : event.action === 'recipe.unsupported'
        ? { label: 'Not possible yet', tone: 'warn' as const }
        : event.action === 'recipe.invalid' || event.action === 'recipe.failed'
          ? { label: event.action === 'recipe.invalid' ? 'INVALID' : 'FAILED', tone: 'bad' as const }
          : event.action === 'recipe.skipped'
            ? { label: 'SKIPPED', tone: 'neutral' as const }
            : { label: 'RECIPE EVENT', tone: 'neutral' as const };
    return <Tag tone={status.tone}>{status.label}</Tag>;
  }
  if (event.action === 'recipe.pr_opened') {
    const url = httpsUrl(event.details.url);
    return (
      <div className="space-y-2">
        <Tag tone="info">PR opened</Tag>
        <p className="text-sm text-muted">Ari opened a pull request adding build_recipe.json. It has not run yet; the first assessment after you merge it proves it.</p>
        {url && <a className="text-sm text-brand underline-offset-2 hover:underline" href={url} target="_blank" rel="noreferrer">View pull request</a>}
      </div>
    );
  }
  if (event.action === 'recipe.skipped') return <><Tag>Skipped</Tag><p className="mt-2 text-sm text-muted">{reasonText(event)}</p></>;
  if (event.action === 'recipe.unsupported') {
    const { what, next } = unsupportedExplanation(event);
    return (
      <div className="space-y-2" data-testid="recipe-unsupported">
        <Tag tone="warn">{"Can't run this app yet"}</Tag>
        <p className="text-sm text-muted">{what}</p>
        <p className="text-sm text-muted">{next}</p>
      </div>
    );
  }
  if (event.action === 'recipe.invalid') {
    const reasons = Array.isArray(event.details.reasons) ? event.details.reasons.filter((item): item is string => typeof item === 'string') : [];
    return <><Tag tone="bad">Invalid</Tag>{reasons.length > 0 ? <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-muted">{reasons.map((reason, i) => <li key={`${i}-${reason}`}>{reason}</li>)}</ul> : <p className="mt-2 text-sm text-muted">No validation reasons provided.</p>}</>;
  }
  if (event.action === 'recipe.failed') return <><Tag tone="bad">Failed</Tag><p className="mt-2 text-sm text-muted">{reasonText(event)}</p></>;
  return <><Tag>RECIPE EVENT</Tag><p className="mt-2 text-sm text-muted">{event.action}</p></>;
}

export function BuildRecipeReadiness({ projectId, repo, compact = false }: { projectId: string; repo: Repository; compact?: boolean }) {
  const events = useResource(
    repo.installation_id == null ? null : `recipe-audit:${projectId}:${repo.id}`,
    signal => loadRecipeAudit(projectId, repo.id, signal),
  );

  if (repo.installation_id == null) {
    return compact ? <Tag>NOT CONNECTED</Tag> : <p className="text-sm text-muted">No build recipe is proposed for repositories not connected through the GitHub App.</p>;
  }
  if (events.status === 'loading') return compact ? <span className="text-xs text-faint">Loading…</span> : <Loading label="Loading build-recipe result" />;
  if (events.status === 'error') {
    if (events.error instanceof ApiError && events.error.status === 403) {
      return compact ? <Tag tone="warn">OWNER ONLY</Tag> : <p className="text-sm text-muted">Only project owners can read the build-recipe result.</p>;
    }
    return <ErrorState error={events.error} onRetry={events.reload} context="Could not load the build-recipe result" />;
  }

  const latest = events.data.items
    .filter(event => event.action.startsWith('recipe.') && event.subject_id === repo.id)
    .sort((a, b) => Date.parse(b.at) - Date.parse(a.at))[0];
  if (!latest) {
    if (compact) return <Tag>NO RESULT YET</Tag>;
    return (
      <div className="space-y-2">
        <Tag>NO RESULT YET</Tag>
        <p className="text-sm text-muted">{events.data.truncated
          ? 'No build-recipe result in the 2,000 most recent audit events for this project.'
          : 'Ari proposes a build recipe in the background after connecting. Nothing has been recorded for this repository yet.'}</p>
        <Button onClick={events.reload}>Refresh</Button>
      </div>
    );
  }
  // Not a dead end: after fixing the cause (or adding a runnable app), the owner asks again.
  if (!compact && (latest.action === 'recipe.failed' || latest.action === 'recipe.invalid' || latest.action === 'recipe.unsupported')) {
    return <div className="space-y-3"><Result event={latest} compact={false} /><RetryRecipe key={latest.at} repoId={repo.id} onRefresh={events.reload} /></div>;
  }
  return <Result event={latest} compact={compact} />;
}

/**
 * A failed proposal is not a dead end: the owner can ask Ari to try again after fixing the cause.
 * Keyed by the result it retries, so a newer result resets it.
 */
function RetryRecipe({ repoId, onRefresh }: { repoId: string; onRefresh: () => void }) {
  const [state, setState] = useState<'idle' | 'busy' | 'queued'>('idle');
  const [error, setError] = useState<unknown>(null);
  const retry = async () => {
    setState('busy');
    setError(null);
    try { await api().retryBuildRecipe(repoId); setState('queued'); onRefresh(); } catch (err) { setError(err); setState('idle'); }
  };
  return (
    <div>
      {state === 'queued'
        ? <p role="status" className="flex flex-wrap items-center gap-3 text-sm text-muted">Retry queued. Ari re-reads the repository and records a new result here. <Button onClick={onRefresh}>Refresh</Button></p>
        : <Button onClick={() => void retry()} disabled={state === 'busy'}>{state === 'busy' ? 'Queuing…' : 'Check again'}</Button>}
      {error !== null && <div className="mt-2"><ErrorState error={error} context="Could not queue a retry" /></div>}
    </div>
  );
}
