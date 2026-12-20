import { execFileSync } from 'node:child_process';
import { createHmac, randomUUID } from 'node:crypto';
import { expect, test, type Page } from '@playwright/test';
import { answerSetupSteps, env, evidenceShot, expectNoSideScroll, newUser } from './helpers';

/**
 * The whole product path on the Lovable-style sample (examples/vibe-notes-supabase), through
 * the real API, worker, queue, Postgres, git and Next app: a new user signs in, connects the
 * repository, finishes setup, sees what a stranger can see, presses Fix it, merges the pull
 * request, and the re-check on the push says "No longer flagged". GitHub itself is a test stand-in
 * at the network edge (stack.py `_fake_github`): a local bare repository and a recorded PR.
 */

const git = (...args: string[]) => execFileSync('git', ['-C', env('E2E_VIBE_WORK'), '-c', 'user.name=owner', '-c', 'user.email=owner@example.invalid', ...args], { encoding: 'utf8' }).trim();

async function csrf(page: Page): Promise<string> {
  return ((await (await page.request.get(`${env('E2E_API')}/me`)).json()) as { csrf_token: string }).csrf_token;
}

test('test an isolated candidate and distinguish partial review from resolution', async ({ browser }) => {
  test.setTimeout(420_000);
  const repoName = env('E2E_VIBE_REPO');
  const [org] = repoName.split('/');
  const page = await newUser(browser, `e2e-maya-${Date.now()}`);

  // 1. Connect the repository (the GitHub repository list is the App's view of the account).
  await page.route('**/api/v1/github/repositories', route => route.fulfill({ json: { items: [
    { full_name: repoName, installation_id: Number(env('E2E_VIBE_INSTALLATION')), default_branch: 'main', private: true, connected_repo_id: null, disconnected: false },
  ], next_cursor: null, install_url: null, live_checked: true } }));
  await page.goto(`/connect/${org}`);
  await page.getByTestId(`connect-repo-${repoName}`).getByRole('button').click();
  await expect(page).toHaveURL(/\/projects\/[^/]+\/setup\?repo=/, { timeout: 30_000 });
  await page.unroute('**/api/v1/github/repositories');
  const url = new URL(page.url());
  const projectId = url.pathname.split('/')[2]!;
  const repoId = url.searchParams.get('repo')!;

  // 2. Four setup steps; finishing starts the first check.
  await expect(page.getByTestId('setup-step-1')).toBeVisible();
  await evidenceShot(page, 'fix-it-1-setup');
  await answerSetupSteps(page);
  await page.getByRole('button', { name: 'Finish setup', exact: true }).click();
  await expect(page.getByTestId('setup-first-check')).toContainText('started the first full check');

  // 3. What a stranger can see, in plain words.
  await page.getByRole('link', { name: 'Open Overview' }).click();
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  const notes = page.getByTestId('problem').filter({ hasText: 'Not proven · Row access · public.notes' });
  await expect(notes).toBeVisible({ timeout: 180_000 });
  await expect(page.getByTestId('problem')).toHaveCount(4);
  await expect(page.getByTestId('fix-path')).toContainText('0 confirmed · 4 not proven.');
  await expect(page.getByTestId('problem').filter({ hasText: 'Possible privileged key' })).toContainText("Review the evidence manually");
  await evidenceShot(page, 'fix-it-2-stranger');

  // 4. Fix it: written, tested on a throwaway database, opened as one pull request.
  await notes.getByRole('button', { name: 'Test a candidate' }).click();
  await expect(notes.getByTestId('fix-state')).toContainText('Pull request opened', { timeout: 120_000 });
  await expect(notes.getByTestId('fix-proof')).toContainText('passed the isolated access tests');
  const pr = notes.getByRole('link', { name: /pull request/ });
  await expect(pr).toHaveAttribute('href', `https://github.com/${repoName}/pull/1`);
  await expect(notes.getByRole('button', { name: /Test a candidate/ })).toHaveCount(0); // one PR, never two
  await expect(page.getByTestId('fix-path')).toContainText('1 fix pull request opened.');
  await evidenceShot(page, 'fix-it-3-pr-opened');

  // The problem page tells the same story, with the details folded away.
  await notes.getByRole('link', { name: /public\.notes/ }).click();
  await expect(page.getByTestId('problem-card')).not.toContainText('What leaked');
  await expect(page.getByTestId('problem-card')).toContainText('Pull request opened');
  await expect(page.getByTestId('technical-details')).not.toHaveAttribute('open', '');
  await page.setViewportSize({ width: 390, height: 844 });
  await expectNoSideScroll(page);
  await evidenceShot(page, 'fix-it-4-problem-page-phone');
  await page.setViewportSize({ width: 1440, height: 900 });
  await expectNoSideScroll(page);
  await evidenceShot(page, 'fix-it-4-problem-page');

  // Asking again (a double click, a retry) returns the same request and PR.
  const findingId = new URL(page.url()).pathname.split('/')[4]!;
  const again = await page.request.post(`${env('E2E_API')}/findings/${findingId}/fix`, { headers: { 'X-CSRF-Token': await csrf(page) }, data: {} });
  expect(again.status()).toBe(202);
  const fix = await again.json() as { state: string; pr_url: string; branch: string };
  expect(fix).toMatchObject({ state: 'pr_opened', pr_url: `https://github.com/${repoName}/pull/1` });

  // 5. The owner merges the pull request; GitHub sends the push.
  const before = git('rev-parse', 'HEAD');
  git('fetch', '-q', 'origin', fix.branch);
  git('merge', '-q', '--ff-only', 'FETCH_HEAD');
  git('push', '-q', 'origin', 'main');
  const after = git('rev-parse', 'HEAD');
  const changed = git('diff', '--name-only', before, after).split('\n').filter(Boolean);
  expect(changed.every(path => path.startsWith('supabase/migrations/'))).toBe(true);
  const payload = JSON.stringify({
    ref: 'refs/heads/main', before, after, forced: false, deleted: false,
    repository: { full_name: repoName, id: 42 }, installation: { id: Number(env('E2E_VIBE_INSTALLATION')) }, sender: { login: 'owner' },
    head_commit: { id: after, timestamp: new Date().toISOString(), message: 'Merge Ari fix' },
    commits: [{ id: after, added: changed, modified: [], removed: [] }],
  });
  const delivered = await page.request.post(`${env('E2E_API')}/webhooks/github`, {
    data: payload,
    headers: {
      'Content-Type': 'application/json', 'X-GitHub-Event': 'push', 'X-GitHub-Delivery': randomUUID(),
      'X-Hub-Signature-256': `sha256=${createHmac('sha256', env('E2E_WEBHOOK_SECRET')).update(payload).digest('hex')}`,
    },
  });
  expect(delivered.status()).toBe(202);

  // 6. Check the recorded outcome of this exact recheck before asserting UI evidence.
  const assessments = `${env('E2E_API')}/projects/${projectId}/assessments?repo_id=${repoId}`;
  let partial = false;
  await expect(async () => {
    const runs = (await (await page.request.get(assessments)).json()).items;
    const run = runs.find((a: { commit_sha: string }) => a.commit_sha === after);
    expect(run?.state).toBe('COMPLETED');
    const detail = await (await page.request.get(`${env('E2E_API')}/assessments/${run.id}`)).json();
    partial = detail.agent_runs.some((agent: { status: string }) => agent.status !== 'succeeded');
  }).toPass({ timeout: 180_000, intervals: [3_000] });
  await page.goto(`/projects/${projectId}?repo=${encodeURIComponent(repoId)}`);
  const notesAfter = page.getByTestId('problem').filter({ hasText: 'public.notes' });
  if (partial) {
    await expect(page.getByTestId('incomplete-review')).toBeVisible();
    await expect(notesAfter.getByTestId('previous-evidence')).toBeVisible();
    await expect(notesAfter.getByTestId('problem-fixed')).toHaveCount(0);
  } else {
    await expect(notesAfter.getByTestId('problem-fixed')).toContainText(after.slice(0, 7));
    await expect(page.getByTestId('fix-path')).toContainText('1 no longer flagged in the latest review.');
  }
  await expect(page.getByTestId('problem').filter({ hasText: 'public.profiles' })).not.toContainText('No longer flagged');
  await evidenceShot(page, 'fix-it-5-proven-fixed');
  await page.setViewportSize({ width: 390, height: 844 });
  await expectNoSideScroll(page);
  await evidenceShot(page, 'fix-it-5-proven-fixed-phone');
});
