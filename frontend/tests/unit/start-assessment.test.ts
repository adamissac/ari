import { describe, expect, it } from 'vitest';
import { cleanSha } from '@/components/start-assessment';
import { assessmentSelection } from '@/lib/assessment-selection';
import { START_ASSESSMENT_NOTE } from '@/lib/start-assessment';
import { effectiveScopeStatus } from '@/lib/status';

describe('start assessment note', () => {
  it('names the enqueue and does not claim merge, deploy, or a secure finish', () => {
    expect(START_ASSESSMENT_NOTE).toContain('Queues a check');
    expect(START_ASSESSMENT_NOTE).toContain('test permission you approved');
    expect(START_ASSESSMENT_NOTE).toContain('never merges');
    expect(START_ASSESSMENT_NOTE).toContain('deploy');
    expect(START_ASSESSMENT_NOTE).toContain('not proof that nothing is wrong');
  });
});

describe('assessment selection defaults', () => {
  it('preselects the sole repository and its only applicable active scope', () => {
    const selection = assessmentSelection('', '', [{ id: 'rep_one' }], [
      { id: 'scope_one', name: 'One', targets: [{ repo_id: 'rep_one' }] },
      { id: 'scope_other', name: 'Other', targets: [{ repo_id: 'rep_two' }] },
    ]);

    expect(selection.repoId).toBe('rep_one');
    expect(selection.scopeId).toBe('scope_one');
    expect(selection.scopes.map(scope => scope.id)).toEqual(['scope_one']);
  });

  it('does not preselect an expired scope as the only covering scope', () => {
    const now = new Date('2026-10-26T00:00:00Z');
    const scopes = [
      {
        id: 'scope_expired',
        name: 'Expired',
        status: 'active' as const,
        expires_at: '2000-01-01T00:00:00Z',
        targets: [{ repo_id: 'rep_one' }],
      },
    ];
    const activeScopes = scopes.filter(scope => effectiveScopeStatus(scope, now) === 'active');
    const selection = assessmentSelection('', '', [{ id: 'rep_one' }], activeScopes);

    expect(selection.scopeId).toBe('');
    expect(selection.scopes).toEqual([]);
  });
});

describe('commit field', () => {
  it('accepts a pasted SHA with spaces, capitals or a commit URL', () => {
    expect(cleanSha('  3F2A9C1  ')).toBe('3f2a9c1');
    expect(cleanSha('https://github.com/acme/api/commit/3f2a9c1d0e')).toBe('3f2a9c1d0e');
    expect(cleanSha('not a sha')).toBe('not a sha'); // left for the field's pattern to reject
  });
});
