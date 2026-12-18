export interface MonitoringSummaryInput {
  monitoringEnabled: boolean;
  eventsKnown: boolean;
  eventCount: number;
  simulatedCount: number;
  eventsTruncated: boolean;
}

/** Plain summary of the recorded repository events; never counts what has not loaded. */
export function monitoringSummary(input: MonitoringSummaryInput): string {
  const watch = input.monitoringEnabled
    ? 'Push checks are on: each push to a connected repository can start a new check.'
    : 'Push checks are off: pushes are noted but start no new check.';
  if (!input.eventsKnown) {
    return `${watch} The push list has not loaded.`;
  }
  const count = input.eventsTruncated
    ? `The newest page has ${input.eventCount} recorded pushes`
    : input.eventCount === 0
      ? 'No pushes recorded yet'
      : `${input.eventCount} recorded push${input.eventCount === 1 ? '' : 'es'}`;
  const simulated = input.simulatedCount > 0
    ? `, ${input.simulatedCount} labelled simulated`
    : '';
  return `${watch} ${count}${simulated}.`;
}
