'use client';

import { ApiError, ProtocolError, type PublicReport } from '@hackatl/frontend-transport';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { ErrorState, Loading } from '@/components/ui';
import { api } from '@/lib/api';
import { formatTime, relativeTime } from '@/lib/format';
import { reportHeadline, reportVerdict } from '@/lib/report-share';
import { useResource } from '@/lib/use-resource';

/** The public, read-only security report a project owner shared. No sign-in, no console. */
export default function SharedReportPage() {
  const params = useParams();
  const token = typeof params.token === 'string' ? params.token : '';
  const report = useResource(token ? `report:${token}` : null, signal => api().publicReport(token, { signal }));
  return (
    <article className="mx-auto flex w-full max-w-3xl min-w-0 flex-col gap-6 py-4" data-testid="shared-report">
      {report.status === 'loading' && <Loading label="Loading the security report" />}
      {report.status === 'error' && (gone(report.error)
        ? <Gone />
        : <ErrorState error={report.error} onRetry={report.reload} context="Could not load this security report" />)}
      {report.status === 'ready' && <Report report={report.data} />}
      <footer className="border-t border-line pt-4 text-sm text-muted">
        <Link href="/" className="text-brand hover:underline" data-testid="report-cta">Check your own app with Ari</Link>
      </footer>
    </article>
  );
}

/** Unknown, turned off and expired links look the same on purpose; so does a malformed one. */
function gone(error: unknown): boolean {
  return (error instanceof ApiError && error.status === 404)
    || (error instanceof ProtocolError && error.message === 'Invalid resource identifier');
}

function Gone() {
  return (
    <section className="flex flex-col gap-2" data-testid="report-gone">
      <h1 className="text-2xl font-semibold tracking-tight">This report link does not work</h1>
      <p className="max-w-prose text-muted">The owner may have turned it off, or it expired. Ask them for a new link.</p>
    </section>
  );
}

function Report({ report }: { report: PublicReport }) {
  const open = report.problems.filter(p => p.state === 'open');
  const fixed = report.problems.filter(p => p.state === 'fixed');
  return (
    <>
      <header className="flex min-w-0 flex-col gap-2">
        <p className="label-mono text-faint">Security report</p>
        <h1 className="break-words text-3xl font-semibold tracking-tight" data-testid="report-project">{report.project_name}</h1>
        {report.repositories.length > 0 && <p className="break-words font-mono text-sm text-muted" data-testid="report-repos">{report.repositories.join(' · ')}</p>}
        <p className="text-sm text-muted" data-testid="report-checked">
          {report.last_checked_at
            ? <>Last checked <time dateTime={report.last_checked_at} title={formatTime(report.last_checked_at)}>{relativeTime(report.last_checked_at)}</time></>
            : 'Not checked yet'}
        </p>
      </header>
      <section aria-label="Summary" className="rounded-lg border border-line p-4" data-testid="report-summary">
        <p className={`text-lg font-semibold ${report.open === 0 ? 'text-ok' : 'text-ink'}`} data-testid="report-headline">{reportHeadline(report)}</p>
        <p className="mt-1 text-sm text-muted">{reportVerdict(report)}</p>
        <dl className="mt-3 grid grid-cols-2 gap-3 text-center">
          <div className="rounded-md bg-panel-2 px-3 py-2"><dt className="text-xs text-muted">Open</dt><dd className="font-mono text-2xl font-semibold text-ink" data-testid="report-open">{report.open}</dd></div>
          <div className="rounded-md bg-panel-2 px-3 py-2"><dt className="text-xs text-muted">Proven fixed</dt><dd className="font-mono text-2xl font-semibold text-ok" data-testid="report-fixed">{report.fixed}</dd></div>
        </dl>
      </section>
      {report.problems.length === 0 ? (
        <p className="rounded-lg border border-dashed border-control/60 px-4 py-8 text-center text-sm text-muted" data-testid="report-empty">
          {report.last_checked_at ? 'No problems found. Nothing in this app was open to a stranger.' : 'No results yet. The report fills in once Ari finishes its first check.'}
        </p>
      ) : (
        <>
          {open.length > 0 && <ProblemList title="Still open" items={open} />}
          {fixed.length > 0 && <ProblemList title="Proven fixed" items={fixed} />}
        </>
      )}
      <p className="text-xs text-faint">Ari checks an app the way a stranger would. A problem counts as proven fixed only after a fresh check no longer finds it. This page is read-only and shows no code or evidence.</p>
    </>
  );
}

function ProblemList({ title, items }: { title: string; items: PublicReport['problems'] }) {
  return (
    <section className="flex min-w-0 flex-col gap-2">
      <h2 className="text-lg font-semibold tracking-tight">{title}</h2>
      <ul className="problem-list">
        {items.map((p, i) => (
          <li key={`${p.state}-${i}`} className="problem-row" data-state={p.state} data-testid="report-problem">
            <div className="min-w-0">
              <p className="problem-what break-words">{p.title}</p>
              <p className="problem-why">{p.why}</p>
            </div>
            <p className={`problem-status ${p.state === 'fixed' ? 'is-fixed' : 'is-bad'}`}>{p.state === 'fixed' ? '✓ Proven fixed' : 'Open'}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}
