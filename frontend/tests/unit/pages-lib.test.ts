import type { Project } from '@hackatl/frontend-transport';
import { describe, expect, it } from 'vitest';
import { draftOf, parseSettings } from '@/lib/settings';

const project = {
  id: 'prj_12345678', org_id: 'org_12345678', name: 'Payments', created_at: '2026-10-17T03:00:00Z',
  settings: {
    default_budget: { max_tokens: 400000, max_usd: 10, max_wall_clock_s: 1800 },
    monitoring_policy: { enabled: true, min_interval_s: 600, ignore_paths_only: ['tests/**', 'docs/**'], monitoring_budget: { max_tokens: 150000, max_usd: 3, max_wall_clock_s: 900 } },
    review: {
      review_pushes: true, review_pull_requests: true, review_draft_prs: false,
      include_branches: [], exclude_branches: [], include_authors: [], exclude_authors: ['*[bot]'],
      strictness: 2, comment_on_pull_requests: true, max_reviews_per_hour: null,
    },
    languages: ['python'],
    delivery_mode: 'pull_request',
    delivery_authorized_by: null, // server-owned; the form always sends null
  },
} as unknown as Project;

describe('project settings form', () => {
  it('round-trips the saved settings without loss', () => {
    const parsed = parseSettings(draftOf(project));
    expect(parsed).toEqual({ settings: project.settings });
  });

  it('rejects invalid numbers instead of coercing them', () => {
    const d = draftOf(project);
    expect(parseSettings({ ...d, maxTokens: '-1' })).toEqual({ error: expect.stringContaining('Spending limits') });
    expect(parseSettings({ ...d, monUsd: 'abc' })).toEqual({ error: expect.stringContaining('Push check limits') });
    expect(parseSettings({ ...d, maxWall: '0' })).toHaveProperty('error');
    expect(parseSettings({ ...d, interval: '1.5' })).toHaveProperty('error');
    expect(parseSettings({ ...d, name: '  ' })).toHaveProperty('error');
    expect(parseSettings({ ...d, languages: ' , ' })).toHaveProperty('error');
  });

  it('splits globs per line and drops blanks', () => {
    const parsed = parseSettings({ ...draftOf(project), ignore: 'a/**\n\n  b/*.md  \n' });
    expect('settings' in parsed && parsed.settings.monitoring_policy.ignore_paths_only).toEqual(['a/**', 'b/*.md']);
  });

  it('parses reviewer globs from commas or newlines and preserves every control', () => {
    const parsed = parseSettings({
      ...draftOf(project),
      reviewPushes: false,
      reviewDraftPrs: true,
      includeBranches: 'main, release/*\nfeature/**',
      excludeBranches: 'wip/*',
      includeAuthors: 'adam\nteammate-*',
      excludeAuthors: '*[bot], automation-*',
      strictness: 3,
      commentOnPullRequests: false,
      maxReviewsPerHour: '4',
    });
    expect('settings' in parsed && parsed.settings.review).toEqual({
      review_pushes: false,
      review_pull_requests: true,
      review_draft_prs: true,
      include_branches: ['main', 'release/*', 'feature/**'],
      exclude_branches: ['wip/*'],
      include_authors: ['adam', 'teammate-*'],
      exclude_authors: ['*[bot]', 'automation-*'],
      strictness: 3,
      comment_on_pull_requests: false,
      max_reviews_per_hour: 4,
    });
  });

  it('rejects invalid reviewer caps and lists over 50 entries', () => {
    const d = draftOf(project);
    expect(parseSettings({ ...d, maxReviewsPerHour: '0' })).toHaveProperty('error');
    expect(parseSettings({ ...d, maxReviewsPerHour: '1.5' })).toHaveProperty('error');
    expect(parseSettings({ ...d, includeAuthors: Array(51).fill('author').join(',') })).toHaveProperty('error');
  });
});
