'use client';

import { ApiError, type LiveCheckRun, type LiveCheckState, type LiveReport, type LiveTableResult } from '@hackatl/frontend-transport';
import Link from 'next/link';
import { useState } from 'react';
import { Button } from '@/components/ui';
import { api } from '@/lib/api';
import { useResource } from '@/lib/use-resource';

type Enabled = Extract<LiveCheckState, { enabled: true }>;

/** The server's own plain sentence when it gave one; anything else is a generic retry message. */
function plain(error: unknown): string {
  if (error instanceof ApiError) return error.error.message;
  return 'Ari could not reach its server. Retry in a minute.';
}

/**
 * Onboarding step: give the deployed address, put Ari's token on the site, verify, and
 * optionally name a test account. Owners only; others see the state read-only.
 */
export function LiveSiteSetup({ projectId, state, onChange, isOwner = true }: {
  projectId: string;
  state: Enabled;
  onChange: (next: LiveCheckState) => void;
  isOwner?: boolean;
}) {
  const site = state.site;
  const [url, setUrl] = useState(site?.site_url ?? '');
  const [email, setEmail] = useState(site?.test_email ?? '');
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<{ where: string; text: string } | null>(null);
  const act = async (where: string, run: () => Promise<LiveCheckState>) => {
    setBusy(where);
    setError(null);
    try { onChange(await run()); } catch (err) { setError({ where, text: plain(err) }); } finally { setBusy(null); }
  };
  const errorFor = (where: string) => error?.where === where
    ? <p role="alert" data-testid={`live-${where}-error`} className="mt-2 text-sm text-bad">{error.text}</p>
    : null;

  return (
    <div data-testid="live-site-setup" className="flex flex-col gap-5">
      <form className="flex flex-col gap-2" onSubmit={event => { event.preventDefault(); void act('site', () => api().setLiveSite(projectId, url)); }}>
        <label htmlFor="live-site-url" className="text-sm font-medium">Your live site&apos;s address</label>
        <div className="flex flex-wrap gap-2">
          <input id="live-site-url" data-testid="live-site-url" className="input min-w-0 flex-1 rounded-md border border-line bg-panel-2 px-3 py-2 font-mono text-sm"
            placeholder="https://myapp.com" value={url} onChange={event => setUrl(event.target.value)} disabled={!isOwner} />
          <Button type="submit" disabled={!isOwner || busy !== null || !url.trim()} data-testid="live-site-save">
            {busy === 'site' ? 'Saving…' : site ? 'Change address' : 'Get my token'}
          </Button>
        </div>
        {errorFor('site')}
      </form>

      {site && !site.verified && (
        <div data-testid="live-verify-step" className="rounded-lg border border-line p-4 text-sm">
          <p className="font-medium">Prove the site is yours</p>
          <ol className="mt-2 list-decimal space-y-1 pl-5 text-muted">
            <li>Create a file at <span className="font-mono text-ink">{state.verify_path}</span> on {site.origin}. In a Lovable, Vite or Next.js app, that is <span className="font-mono text-ink">public{state.verify_path}</span>.</li>
            <li>Put only this token in it:</li>
          </ol>
          {site.token
            ? <pre data-testid="live-token" className="mt-2 overflow-x-auto rounded-md bg-panel-2 px-3 py-2 font-mono text-ink">{site.token}</pre>
            : <p className="mt-2 text-muted">Only a project owner can see the token.</p>}
          <p className="mt-2 text-muted">Deploy, then press Verify. Ari fetches only that one file until the site is verified.</p>
          <Button variant="primary" className="mt-3" data-testid="live-verify" disabled={!isOwner || busy !== null}
            onClick={() => void act('verify', () => api().verifyLiveSite(projectId))}>
            {busy === 'verify' ? 'Checking…' : 'Verify'}
          </Button>
          {errorFor('verify')}
        </div>
      )}

      {site?.verified && (
        <>
          <p role="status" data-testid="live-verified" className="text-sm text-ok">
            {site.origin} is verified. Ari can check it from the outside.
          </p>
          <form className="rounded-lg border border-line p-4 text-sm" onSubmit={event => {
            event.preventDefault();
            void act('test', () => api().setLiveTestAccount(projectId, { email: email.trim() || null, confirm_test_account: confirmed }));
          }}>
            <p className="font-medium">Test account (optional)</p>
            <p className="mt-1 text-muted">
              With a test account, Ari also checks what one signed-in user can see of other users&apos; data.
              Create a new account in your app for Ari, with <span className="font-mono text-ink">ari-test</span> before the @,
              like <span className="font-mono text-ink">you+ari-test@yourapp.com</span>. Ari never signs in as a real user.
              Only the email is saved; you give the password each time you run the check.
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <input data-testid="live-test-email" aria-label="Test account email" className="input min-w-0 flex-1 rounded-md border border-line bg-panel-2 px-3 py-2 font-mono text-sm"
                placeholder="you+ari-test@yourapp.com" value={email} onChange={event => setEmail(event.target.value)} disabled={!isOwner} />
              <Button type="submit" data-testid="live-test-save" disabled={!isOwner || busy !== null}>
                {busy === 'test' ? 'Saving…' : email.trim() ? 'Save test account' : 'Remove test account'}
              </Button>
            </div>
            {email.trim() && (
              <label className="mt-2 flex items-center gap-2 text-muted">
                <input type="checkbox" data-testid="live-test-confirm" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />
                This is a test account I created for Ari, not a real user.
              </label>
            )}
            {site.test_email && <p className="mt-2 text-muted" data-testid="live-test-saved">Saved: <span className="font-mono text-ink">{site.test_email}</span></p>}
            {errorFor('test')}
          </form>
        </>
      )}
    </div>
  );
}

function count(n: number | null): string {
  return n === null ? 'could not read' : n === 0 ? 'nothing' : `${n} row${n === 1 ? '' : 's'}`;
}

function write(value: string): string {
  return value === 'changed' ? 'could change a row' : value === 'blocked' ? 'blocked' : 'not tried';
}

export function LiveResultTable({ report, label }: { report: LiveReport; label: string }) {
  const exposed = (t: LiveTableResult) => Boolean(t.stranger_rows) || t.stranger_write === 'changed' || Boolean(t.user_other_rows) || t.user_write_other === 'changed';
  return (
    <table className="w-full text-left text-sm" data-testid={`live-table-${label}`}>
      <caption className="sr-only">Live check results, {label}</caption>
      <thead className="text-xs text-muted">
        <tr><th className="py-2 pr-3 font-medium">What</th><th className="py-2 pr-3 font-medium">A stranger reads</th><th className="py-2 pr-3 font-medium">A stranger&apos;s write</th><th className="py-2 pr-3 font-medium">A test user reads others&apos;</th><th className="py-2 font-medium">…and writes others&apos;</th></tr>
      </thead>
      <tbody className="divide-y divide-line">
        {report.tables.map(t => (
          <tr key={t.table} className={exposed(t) ? 'text-ink' : 'text-muted'}>
            <td className="py-2 pr-3 font-mono">public.{t.table}</td>
            <td className="py-2 pr-3">{count(t.stranger_rows)}</td>
            <td className="py-2 pr-3">{write(t.stranger_write)}</td>
            <td className="py-2 pr-3">{t.user_other_rows === null ? '—' : count(t.user_other_rows)}</td>
            <td className="py-2">{write(t.user_write_other)}</td>
          </tr>
        ))}
        {report.buckets.map(b => (
          <tr key={b.bucket} className={b.public ? 'text-ink' : 'text-muted'}>
            <td className="py-2 pr-3 font-mono">bucket {b.bucket}</td>
            <td className="py-2 pr-3" colSpan={4}>
              {b.stranger_listed === null ? 'cannot list files' : `lists ${b.stranger_listed} file${b.stranger_listed === 1 ? '' : 's'}`}
              {b.public ? ', downloads them with no key' : b.public === false ? ', cannot download them' : ''}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Newest completed run first; the one before it is the "before" for a before/after view. */
export function completedRuns(checks: LiveCheckRun[]): LiveCheckRun[] {
  return checks.filter(check => check.state === 'completed' && check.report !== null);
}

/**
 * Onboarding: after setup, ask for the live site. Renders nothing while the server flag is off
 * or the state cannot be loaded, so setup never depends on it.
 */
export function LiveSiteOnboarding({ projectId }: { projectId: string }) {
  const live = useResource(`live-onboarding:${projectId}`, signal => api().liveCheck(projectId, { signal }));
  const [override, setOverride] = useState<LiveCheckState | null>(null);
  const state = override ?? (live.status === 'ready' ? live.data : null);
  if (!state?.enabled) return null;
  const isOwner = state.site ? state.site.token !== null : true;
  return (
    <section data-testid="setup-live-site" className="mt-5 rounded-lg border border-line p-4">
      <p className="label-mono text-muted">Next: your live site</p>
      <h3 className="mt-1 font-semibold">Check what a stranger can read from your live app</h3>
      <p className="mt-1 text-sm text-muted">
        Reading the code shows what might be open. The live check asks your deployed site the way anyone on the internet can,
        and shows what actually comes back. It only runs on a site you prove is yours.
      </p>
      <div className="mt-4"><LiveSiteSetup projectId={projectId} state={state} onChange={setOverride} isOwner={isOwner} /></div>
      {state.site?.verified && (
        <p className="mt-4 text-sm">
          <Link data-testid="setup-live-open" className="font-semibold text-brand" href={`/projects/${projectId}/live`}>Run the live check</Link>
        </p>
      )}
    </section>
  );
}
