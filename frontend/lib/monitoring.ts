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
    ? 'Monitoring is on for this project: each push to a connected repository can start a re-check.'
    : 'Monitoring is off for this project: pushes are recorded but start no re-check.';
  if (!input.eventsKnown) {
    return `${watch} Recorded events have not loaded.`;
  }
  const count = input.eventsTruncated
    ? `The newest page has ${input.eventCount} recorded events`
    : input.eventCount === 0
      ? 'No recorded events yet'
      : `${input.eventCount} recorded event${input.eventCount === 1 ? '' : 's'}`;
  const simulated = input.simulatedCount > 0
    ? `, ${input.simulatedCount} labelled simulated`
    : '';
  return `${watch} ${count}${simulated}.`;
}
