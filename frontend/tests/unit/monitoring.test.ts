import { describe, expect, it } from 'vitest';
import { monitoringSummary } from '@/lib/monitoring';

const base = {
  monitoringEnabled: true,
  eventsKnown: true,
  eventCount: 2,
  simulatedCount: 1,
  eventsTruncated: false,
};

describe('monitoring summary', () => {
  it('keeps simulated events labelled', () => {
    const text = monitoringSummary(base);
    expect(text).toContain('Monitoring is on');
    expect(text).toContain('2 recorded events');
    expect(text).toContain('1 labelled simulated');
  });

  it('does not invent events that have not loaded', () => {
    const text = monitoringSummary({ ...base, eventsKnown: false, eventCount: 9 });
    expect(text).toContain('have not loaded');
    expect(text).not.toContain('9');
  });

  it('says when monitoring is off and the feed is empty', () => {
    const text = monitoringSummary({ ...base, monitoringEnabled: false, eventCount: 0, simulatedCount: 0 });
    expect(text).toContain('Monitoring is off');
    expect(text).toContain('start no re-check');
    expect(text).toContain('No recorded events yet');
  });

  it('says when only the newest page is shown', () => {
    expect(monitoringSummary({ ...base, eventsTruncated: true, eventCount: 50 })).toContain('newest page has 50');
  });
});
