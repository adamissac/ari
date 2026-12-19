'use client';

import type { ReportLink } from '@hackatl/frontend-transport';
import { useState } from 'react';
import { Button, ErrorState, Loading, Time } from '@/components/ui';
import { api } from '@/lib/api';
import { formatTime } from '@/lib/format';
import { reportUrl } from '@/lib/report-share';
import { useResource } from '@/lib/use-resource';

const STATE_WORDS: Record<ReportLink['state'], string> = { active: 'Working', revoked: 'Turned off', expired: 'Expired' };

/**
 * Owner only: make a read-only link to this project's security report, copy it, turn it off.
 * The link is shown once: Ari keeps only a fingerprint of it.
 */
export function ShareReport({ projectId }: { projectId: string }) {
  const links = useResource(`report-links:${projectId}`, signal => api().reportLinks(projectId, { signal }));
  const [made, setMade] = useState<{ id: string; url: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<{ error: unknown; context: string } | null>(null);

  const create = async () => {
    setBusy('create');
    setError(null);
    setCopied(false);
    try {
      const link = await api().createReportLink(projectId);
      setMade({ id: link.id, url: reportUrl(window.location.origin, link.token) });
      links.reload();
    } catch (e) {
      setError({ error: e, context: 'The link was not made' });
    } finally {
      setBusy(null);
    }
  };
  const revoke = async (id: string) => {
    setBusy(id);
    setError(null);
    try {
      await api().revokeReportLink(id);
      if (made?.id === id) setMade(null);
      links.reload();
    } catch (e) {
      setError({ error: e, context: 'The link was not turned off' });
    } finally {
      setBusy(null);
    }
  };
  const copy = async () => {
    if (!made) return;
    try {
      await navigator.clipboard.writeText(made.url);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <section aria-labelledby="share-heading" className="flex min-w-0 flex-col gap-3" data-testid="share-report">
      <h2 id="share-heading" className="text-xl font-semibold tracking-tight">Share report</h2>
      <p className="max-w-prose text-sm text-muted">
        Send a cofounder, client or investor a read-only page with what Ari checked, what is still open and what is proven fixed. It shows plain words only: no code, no file names, no evidence. Anyone with the link can open it until it expires or you turn it off.
      </p>
      <div>
        <Button variant="primary" onClick={() => void create()} disabled={busy !== null} data-testid="share-create">
          {busy === 'create' ? 'Making the link…' : 'Make a share link'}
        </Button>
      </div>
      {made && (
        <div className="flex min-w-0 flex-col gap-2 rounded-lg border border-brand/40 p-3" data-testid="share-made">
          <label htmlFor="share-url" className="text-sm font-medium text-ink">Your link</label>
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <input id="share-url" readOnly value={made.url} onFocus={e => e.currentTarget.select()} data-testid="share-url"
              className="min-w-0 flex-1 rounded-md border border-control bg-bg px-2.5 py-1.5 font-mono text-xs text-ink" />
            <Button onClick={() => void copy()} data-testid="share-copy">{copied ? 'Copied' : 'Copy'}</Button>
          </div>
          <p className="text-xs text-muted" role="status">Copy it now. Ari keeps only a fingerprint of the link, so it cannot show it again.</p>
        </div>
      )}
      {error && <ErrorState error={error.error} context={error.context} />}
      {links.status === 'loading' && <Loading label="Loading your share links" />}
      {links.status === 'error' && <ErrorState error={links.error} onRetry={links.reload} context="Could not load your share links" />}
      {links.status === 'ready' && links.data.length > 0 && (
        <ul className="divide-y divide-line border-y border-line" data-testid="share-links">
          {links.data.map(link => (
            <li key={link.id} className="flex min-w-0 flex-wrap items-center justify-between gap-2 py-2.5 text-sm" data-testid="share-link" data-state={link.state}>
              <span className="min-w-0">
                <span className={link.state === 'active' ? 'font-medium text-ink' : 'text-muted'}>{STATE_WORDS[link.state]}</span>
                <span className="text-muted"> · made <Time iso={link.created_at} /> · {link.state === 'active' ? `works until ${formatTime(link.expires_at)}` : link.state === 'revoked' ? <>turned off <Time iso={link.revoked_at} /></> : `ended ${formatTime(link.expires_at)}`}</span>
              </span>
              {link.state === 'active' && (
                <Button variant="ghost" onClick={() => void revoke(link.id)} disabled={busy !== null} data-testid="share-revoke">
                  {busy === link.id ? 'Turning off…' : 'Turn off'}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
