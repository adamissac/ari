'use client';

import { api } from '@/lib/api';
import { useResource } from '@/lib/use-resource';

const messages = new Map([
  ['leased', 'A worker claimed this review recently. Step progress is tracked separately.'],
  ['queued', 'Queued. Waiting for a worker.'],
  ['waiting', 'Waiting for a prerequisite.'],
  ['stale', 'Worker contact expired. Waiting for recovery. Review the run log before retrying.'],
  ['approval', 'Waiting for approval.'],
  ['cancelling', 'Cancellation requested.'],
  ['cancelled', 'Cancelled.'],
  ['failed', 'Review failed. Check the recorded error before retrying.'],
  ['dead', 'Retries exhausted. Check the run log before starting another review.'],
  ['timed_out', 'The worker timed out. Review the run log.'],
  ['recovery_required', 'An operator needs to review this job before retrying.'],
  ['budget_exhausted', 'Review budget exhausted.'],
  ['completed', 'Review completed.'],
]);
const unknown = 'Worker activity unconfirmed. The phase is the last saved step.';

export function ReviewActivity({ id }: { id: string }) {
  const activity = useResource('review-activity:' + id, signal => api().reviewActivity(id, { signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]) }), 10000);
  return <span className="block text-sm" role="status">
    {activity.status === 'loading' ? 'Checking worker status…' :
      activity.status === 'ready' && !activity.refreshError ? messages.get(activity.data.activity) ?? unknown : unknown}
    {activity.status === 'error' && <button type="button" className="ml-2 underline" onClick={activity.reload}>Retry status</button>}
  </span>;
}
