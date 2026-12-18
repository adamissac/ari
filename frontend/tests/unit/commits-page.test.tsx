import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const proven = { id: 'fnd-1', assessment_id: 'asm-1', kind: 'functional', status: 'validated', title: 'Refund ignores the cap', severity: null };
const state = vi.hoisted(() => ({ sha: 'b'.repeat(40), findings: [] as unknown[] }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => ({ get: (key: string) => key === 'commit' ? state.sha : null, toString: () => `repo=repo-1&commit=${state.sha}` }),
}));
vi.mock('@/components/project', () => ({ useProject: () => ({
  project: { id: 'project-1', settings: { monitoring_policy: { enabled: false } } },
  selectedRepo: { id: 'repo-1', full_name: 'acme/payments-lite', default_branch: 'main' },
}) }));
vi.mock('@/components/commit-assessment-chips', () => ({
  CommitAssessmentProvider: ({ children }: { children: React.ReactNode }) => children,
  CommitAssessmentChip: () => null,
}));
vi.mock('@/components/start-assessment', () => ({ StartAssessment: () => null }));
vi.mock('@/lib/use-resource', () => ({
  useResource: (key: string | null) => {
    const run = { id: 'asm-1', repo_id: 'repo-1', commit_sha: state.sha, state: 'COMPLETED', created_at: '2026-10-25T00:00:00Z', trigger: 'manual', usage: { llm_calls: 1, usd: 0 } };
    const agentRun = (id: string, agent: 'scout' | 'trace') => ({
      id, assessment_id: 'asm-1', agent, step_key: 'recon', attempt: 1, status: 'succeeded',
      provider_mode: 'fake', model_id: 'scripted-model', started_at: '2026-10-25T00:00:00Z', ended_at: '2026-10-25T00:00:10Z',
      usage: { input_tokens: 10, output_tokens: 20, cache_read_input_tokens: 0, usd: 0, sandbox_seconds: 1, llm_calls: 1, tool_calls: 1 },
      tool_calls: [{ turn: 0, tool_name: `read_${agent}`, outcome: 'ok', error_code: null, duration_ms: 10, input_sha256: 'sha256', output_artifact_id: null }],
      error: null, prompt_version: null, input_artifact_id: null, output_artifact_id: null, transcript_artifact_id: null,
    });
    const detail = {
      assessment: { id: 'asm-1', repo_id: 'repo-1', commit_sha: state.sha, state: 'COMPLETED', project_id: 'project-1' },
      agent_runs: [agentRun('scout-run', 'scout'), agentRun('trace-run', 'trace')],
      findings: [],
    };
    const data = key?.startsWith('commits:') ? { items: [{ sha: 'a'.repeat(40), message: 'GitHub commit', committed_at: '2026-10-24T00:00:00Z' }], available: true, reason: null }
      : key?.startsWith('commits-asm:') ? { items: [run], next_cursor: null }
      : key?.startsWith('commits-findings:') ? { items: state.findings, next_cursor: null }
      : key?.startsWith('commit-agent-detail:') ? detail
      : { items: [], next_cursor: null };
    return { status: 'ready', data, error: undefined, refreshError: undefined, reload: vi.fn() };
  },
}));

import CommitsPage from '@/app/(console)/projects/[projectId]/commits/page';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
beforeEach(() => { vi.stubGlobal('matchMedia', () => ({ matches: false })); state.findings = [proven]; });

it('merges GitHub and assessment-only commits and switches to the recorded agents tab', () => {
  render(<CommitsPage />);
  expect(screen.getByTestId(`commit-row-${'a'.repeat(40)}`)).toBeTruthy();
  expect(screen.getByTestId(`commit-row-${state.sha}`)).toBeTruthy();
  fireEvent.click(screen.getByRole('tab', { name: 'Security check' }));
  const recordedMap = screen.getByTestId('commit-agent-map');
  expect(recordedMap.querySelector('.amap-grid-compact')).toBeNull();
  expect([...screen.getByTestId('commit-agent-summary').querySelectorAll('li > span:first-child')].map(node => node.textContent)).toEqual([
    'Scout', 'Probe', 'Trace', 'Diagnose', 'Patch', 'Fortify', 'Verify',
  ]);
  fireEvent.click(screen.getByRole('button', { name: 'Watch the replay' }));
  expect(recordedMap.querySelector('.amap-grid-compact')).toBeTruthy();
  expect(recordedMap.querySelector('.amap-rail-compact')).toBeTruthy();
  expect([...recordedMap.querySelectorAll('.amap-compact-agent-list button')].map(button => button.getAttribute('data-testid'))).toEqual([
    'demo-agent-scout', 'demo-agent-probe', 'demo-agent-trace', 'demo-agent-diagnose', 'demo-agent-patch', 'demo-agent-fortify', 'demo-agent-verify',
  ]);
  expect(recordedMap.querySelectorAll('.amap-compact-agent-list .amap-compact-dot')).toHaveLength(7);
  expect(recordedMap.querySelectorAll('.amap-rail-compact .amap-group')).toHaveLength(0);
  expect(recordedMap.nextElementSibling?.getAttribute('data-testid')).toBe('agent-team');
  expect(screen.getByTestId('agent-team').querySelectorAll('button[data-testid^="agent-"]')).toHaveLength(8);
  expect(screen.getByTestId('agent-run-scout-run').textContent).toContain('Test provider (scripted)');

  const phase = [...screen.getByTestId('commit-agent-map').querySelectorAll('.amap-phase')]
    .find(button => button.textContent?.includes('Trace'))!;
  expect([...recordedMap.querySelectorAll('.amap-phase')].filter(button => button.getAttribute('aria-pressed') === 'true')).toHaveLength(1);
  expect([...recordedMap.querySelectorAll('.amap-phase[data-state="done"]')].every(button => button.querySelector('.amap-phase-check'))).toBe(true);
  fireEvent.click(phase);
  expect(phase.getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByTestId('demo-agent-trace').getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('slider', { name: 'Replay position' }).getAttribute('value')).toBe('1');
  const activeNode = recordedMap.querySelector('.amap-node[data-active]');
  expect(activeNode).toBeTruthy();
  expect(activeNode?.getAttribute('style')).toContain('--beam');
});

it('a commit with no proven problem is one line, and the filter hides it from Found something', () => {
  state.findings = [{ ...proven, status: 'hypothesis' }];
  render(<CommitsPage />);
  expect(screen.getByTestId('commit-clean').textContent).toContain('No issues found');
  expect(screen.getByTestId('commit-clean').textContent).toContain('1 suspicion was flagged but not proven');
  expect(screen.queryByRole('tab', { name: 'Security check' })).toBeNull();
  expect(screen.getByTestId('commit-filter-found').textContent).toBe('Found something0');
  expect(screen.getByTestId('commit-filter-clean').textContent).toBe('No issues1');
  fireEvent.click(screen.getByTestId('commit-filter-found'));
  expect(screen.queryByTestId(`commit-row-${state.sha}`)).toBeNull();
  expect(screen.queryByTestId(`commit-row-${'a'.repeat(40)}`)).toBeNull();
  fireEvent.click(screen.getByTestId('commit-filter-clean'));
  expect(screen.getByTestId(`commit-row-${state.sha}`)).toBeTruthy();
});

it('Found something keeps commits with a proven problem', () => {
  render(<CommitsPage />);
  fireEvent.click(screen.getByTestId('commit-filter-found'));
  expect(screen.getByTestId(`commit-row-${state.sha}`)).toBeTruthy();
});
