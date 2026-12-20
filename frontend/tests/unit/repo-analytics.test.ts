import { collapseFindings } from "@/lib/findings";
import { projectOverview } from "@/lib/overview";
import type { Assessment, Finding } from '@hackatl/frontend-transport';
import { describe, expect, it } from 'vitest';
import { repoAnalytics } from '@/lib/repo-analytics';

const assessment = (overrides: Partial<Assessment>): Assessment => ({
  id: 'assessment-1',
  project_id: 'project-1',
  snapshot_id: null,
  commit_sha: 'abc123',
  repo_id: 'repo-1',
  scope_id: 'scope-1',
  trigger: 'manual',
  reassessment_request_id: null,
  state: 'COMPLETED',
  budget: {} as Assessment['budget'],
  usage: {} as Assessment['usage'],
  error: null,
  created_by: null,
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
  completed_at: '2026-10-01T00:04:12Z',
  ...overrides,
});

const finding = (overrides: Partial<Finding>): Finding => ({
  id: 'finding-1',
  assessment_id: 'assessment-1',
  snapshot_id: null,
  commit_sha: 'abc123',
  kind: 'functional',
  title: 'Open finding',
  status: 'validated',
  severity: { level: 'high' } as Finding['severity'],
  subject_refs: [],
  expectation_ids: [],
  evidence: [],
  confidence: 0.9,
  produced_by_run_id: null,
  history: [],
  standards: null,
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-02T00:00:00Z',
  ...overrides,
});

describe('repoAnalytics', () => {
  it('counts only the selected repo and reuses Findings status groups', () => {
    // Findings arrive already filtered to the repository by the server.
    const assessments = [
      assessment({ id: 'a1', commit_sha: 'sha-1', created_at: '2026-10-25T00:00:00Z', completed_at: '2026-10-25T00:04:12Z' }),
      assessment({ id: 'a2', commit_sha: 'sha-1', state: 'AWAITING_APPROVAL', created_at: '2026-10-26T00:00:00Z', completed_at: null }),
      assessment({ id: 'a3', repo_id: 'repo-2', commit_sha: 'other-sha', created_at: '2026-10-26T00:00:00Z' }),
    ];
    const findings = [
      finding({ id: 'open', assessment_id: 'a1', snapshot_id: null }),
      finding({ id: 'fixed', assessment_id: 'a2', status: 'verified', severity: null }),
      finding({ id: 'snapshot', assessment_id: 'other', snapshot_id: 'selected-snapshot', status: 'hypothesis' }),
    ];
    const result = repoAnalytics({
      repoId: 'repo-1',
      assessments,
      findings,
      now: new Date('2026-10-27T12:00:00Z'),
    });
    expect(result.commitsChecked).toBe(1);
    expect(result.checksRun).toBe(2);
    expect(result.openFindings).toBe(1);
    expect(result.fixesVerified).toBe(1);
    expect(result.byStatusGroup).toEqual({ open: 1, fixed: 1, closed: 0 });
    expect(result.bySeverity).toMatchObject({ high: 2, unassessed: 1 });
    expect(result.medianDurationMs).toBe(252000);
    expect(result.checksPerDay).toHaveLength(30);
    expect(result.checksPerDay.at(-2)).toMatchObject({ date: '2026-10-26', active: 1 });
    expect(result.topOpen.map(item => item.id)).toEqual(['open']);
  });

  it('returns a zeroed 30-day result for empty records', () => {
    const result = repoAnalytics({
      repoId: 'repo-1',
      assessments: [],
      findings: [],
      now: new Date('2026-10-27T12:00:00Z'),
    });
    expect(result).toMatchObject({
      commitsChecked: 0,
      checksRun: 0,
      openFindings: 0,
      fixesVerified: 0,
      byStatusGroup: { open: 0, fixed: 0, closed: 0 },
      medianDurationMs: null,
      topOpen: [],
    });
    expect(result.checksPerDay).toHaveLength(30);
  });
});

it('counts a pending fixture review as one attempt and zero checked commits', () => {
  const run = assessment({ commit_sha: '66f556a3ca9e4fc625d845d94c74b62ed126a3b5', state: 'RECON', completed_at: null });
  const input = { repoId: 'repo-1', findings: [], now: new Date(run.created_at) };
  expect(repoAnalytics({ ...input, assessments: [run] })).toMatchObject({ commitsChecked: 0, checksRun: 1 });
  expect(repoAnalytics({ ...input, assessments: [run, { ...run, state: 'FAILED' }] })).toMatchObject({ commitsChecked: 0, checksRun: 2 });
});

it('groups repeated records without merging confirmed and unproven dispositions', () => {
  const items = ['Policy', 'Bucket', 'Row access', 'Key'].flatMap(title =>
    ['first', 'second'].map(id => finding({ title, id: title + id, status: 'hypothesis' })));
  const grouped = collapseFindings(items);
  expect(items).toHaveLength(8);
  expect(grouped).toHaveLength(4);
  expect(grouped.every(row => row.repeats === 1)).toBe(true);
  const mixed = collapseFindings([...items, finding({ title: 'Bucket', status: 'validated', kind: 'security' })]);
  expect(mixed).toHaveLength(5);
  const summary = projectOverview({ projectId: 'p', repoCount: 1, activeScopeCount: 1, monitoringEnabled: false,
    assessments: [assessment({})], findings: mixed });
  expect(summary.untested).toBe(4);
  expect(summary.securityOpen).toBe(1);
});

it('does not count inconclusive records as confirmed or errored reviews as checked', () => {
  const failed = assessment({ error: { message: 'incomplete' } as Assessment['error'] });
  const records = [finding({ status: 'inconclusive' }), finding({ status: 'refuted' })];
  const counts = repoAnalytics({ repoId: 'repo-1', assessments: [failed], findings: records, now: new Date() });
  expect(counts).toMatchObject({ openFindings: 0, commitsChecked: 0, topOpen: [] });
  const summary = projectOverview({ projectId: 'p', repoCount: 1, activeScopeCount: 1, monitoringEnabled: false,
    assessments: [failed], findings: records });
  expect(summary.headline).toContain('error');
});
