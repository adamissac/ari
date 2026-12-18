'use client';

import type { UsageSummary } from '@hackatl/frontend-transport';
import { api } from '@/lib/api';
import { useDemoView } from '@/lib/demo/use-view';
import { useResource } from '@/lib/use-resource';

const number = new Intl.NumberFormat('en-US');

/** "1,200 of 100,000", or just "1,200" when the plan has no such limit. */
function ofAllowance(used: number, allowed: number | null): string {
  return allowed === null ? number.format(used) : `${number.format(used)} of ${number.format(allowed)}`;
}

function percent(used: number, allowed: number | null): number {
  if (!allowed) return 0;
  return Math.min(100, Math.round((used / allowed) * 100));
}

/** The plain sentence under the bars: what is left, or what to do when it has run out. */
function note(u: UsageSummary): string {
  if (u.message) return u.limits_enforced ? u.message : `${u.message} (Limits are not switched on yet, so Ari keeps checking.)`;
  if (u.checks_measuring > 0) return `Counting the lines of ${u.checks_measuring === 1 ? 'a check' : `${u.checks_measuring} checks`} in progress.`;
  if (u.period === 'ever') return 'The Free plan includes one full check and one proven fix.';
  return `Resets at the start of next month.`;
}

/**
 * The compact usage meter in the console header's account menu: lines checked this month as a bar, proven
 * fixes as a count. Plain words, wraps on a phone. Hidden in the demo view (no real account).
 */
export function UsageMeter() {
  const demoView = useDemoView();
  // async: any failure, even a synchronous one, becomes the meter's error state, never the header's.
  const usage = useResource(demoView ? null : 'usage', async signal => api().usage({ signal }), 30000);
  if (demoView) return null;
  if (usage.status === 'loading') return <p className="text-xs text-muted" data-testid="usage-meter" data-state="loading">Usage…</p>;
  if (usage.status === 'error') return <p className="text-xs text-warn" data-testid="usage-meter" data-state="error">Usage: could not load right now.</p>;
  const u = usage.data;
  const monthly = u.period === 'month';
  const linesFull = u.lines_allowed !== null && u.lines_used >= u.lines_allowed;
  const linesLabel = monthly ? 'Lines checked this month' : 'Lines checked';
  return (
    <section
      aria-label="Plan usage"
      data-testid="usage-meter"
      data-state="ready"
      className="w-64 max-w-[calc(100vw-3rem)] px-2 text-xs normal-case text-muted"
    >
      <div className="flex items-baseline justify-between gap-2">
        <span className="font-semibold text-ink">{u.plan_label} plan</span>
        {usage.refreshError !== undefined && <span className="text-warn">(not refreshed)</span>}
      </div>
      <div className="mt-1 flex items-baseline justify-between gap-2">
        <span>{linesLabel}</span>
        <span className="text-ink" data-testid="usage-lines">{ofAllowance(u.lines_used, u.lines_allowed)}</span>
      </div>
      {u.lines_allowed !== null && (
        <div
          role="progressbar"
          aria-label={linesLabel}
          aria-valuemin={0}
          aria-valuemax={u.lines_allowed}
          aria-valuenow={Math.min(u.lines_used, u.lines_allowed)}
          aria-valuetext={`${ofAllowance(u.lines_used, u.lines_allowed)} lines`}
          className="mt-1 h-1.5 overflow-hidden rounded-full bg-panel-2"
        >
          <div className={`h-full rounded-full ${linesFull ? 'bg-warn' : 'bg-brand'}`} style={{ width: `${percent(u.lines_used, u.lines_allowed)}%` }} />
        </div>
      )}
      {u.checks_allowed !== null && (
        <div className="mt-1 flex items-baseline justify-between gap-2">
          <span>Full checks</span>
          <span className="text-ink" data-testid="usage-checks">{ofAllowance(u.checks_used, u.checks_allowed)}</span>
        </div>
      )}
      <div className="mt-1 flex items-baseline justify-between gap-2">
        <span>Proven fixes</span>
        <span className="text-ink" data-testid="usage-fixes">{ofAllowance(u.fixes_used, u.fixes_allowed)}</span>
      </div>
      <p className={`mt-1 ${u.message ? 'text-warn' : ''}`} data-testid="usage-note">{note(u)}</p>
    </section>
  );
}
