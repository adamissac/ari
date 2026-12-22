import { expect, test } from '@playwright/test';
import { answerSetupSteps, env, evidenceShot, expectNoSideScroll, newUser } from './helpers';

/**
 * Share report, through the real API, worker, Postgres and Next app on the Lovable-style sample
 * (examples/vibe-notes-supabase): the owner makes a read-only link, a signed-out visitor opens
 * it and sees plain words only, the owner turns it off, and the visitor sees it no longer works.
 */
test('make a share link, open it signed out, turn it off', async ({ browser }) => {
  test.setTimeout(300_000);
  const repoName = env('E2E_VIBE_SHARE_REPO');
  const [org] = repoName.split('/');
  const page = await newUser(browser, `e2e-share-${Date.now()}`);

  await page.route('**/api/v1/github/repositories', route => route.fulfill({ json: { items: [
    { full_name: repoName, installation_id: Number(env('E2E_VIBE_INSTALLATION')), default_branch: 'main', private: true, connected_repo_id: null, disconnected: false },
  ], next_cursor: null, install_url: null, live_checked: true } }));
  await page.goto(`/connect/${org}`);
  await page.getByTestId(`connect-repo-${repoName}`).getByRole('button').click();
  await expect(page).toHaveURL(/\/projects\/[^/]+\/setup\?repo=/, { timeout: 30_000 });
  await page.unroute('**/api/v1/github/repositories');
  await answerSetupSteps(page);
  await page.getByRole('button', { name: 'Finish setup', exact: true }).click();
  await expect(page.getByTestId('setup-first-check')).toContainText('started the first full check');
  await page.getByRole('link', { name: 'See what a stranger can see' }).click();
  await expect(page.getByTestId('problem')).toHaveCount(4, { timeout: 180_000 });

  // 1. The owner makes a link; it is shown once.
  const share = page.getByTestId('share-report');
  await share.getByRole('button', { name: 'Make a share link' }).click();
  const url = await share.getByTestId('share-url').inputValue();
  expect(url).toMatch(/\/report\/[A-Za-z0-9_-]{43}$/);
  await expect(share.getByTestId('share-link')).toHaveAttribute('data-state', 'active');
  await evidenceShot(page, 'share-1-link-made');

  // 2. A visitor with no account opens it.
  const visitor = await (await browser.newContext()).newPage();
  await visitor.goto(url);
  await expect(visitor.getByTestId('report-headline')).toHaveText('Checked by Ari: 4 open problems, 0 proven fixed.', { timeout: 30_000 });
  await expect(visitor.getByTestId('report-problem')).toHaveCount(4);
  await expect(visitor.getByTestId('report-problem').filter({ hasText: 'Anyone can read and change every row in public.notes.' })).toBeVisible();
  await expect(visitor.getByTestId('report-repos')).toHaveText(repoName);
  await expect(visitor.getByTestId('report-cta')).toHaveText('Check your own app with Ari');
  await expect(visitor.locator('meta[name="robots"]')).toHaveAttribute('content', /noindex/);
  await expect(visitor.getByRole('navigation', { name: 'Primary' })).toHaveCount(0); // no console chrome
  const body = await visitor.locator('main').innerText();
  for (const leak of ['supabase/migrations', '.sql', 'fnd_', 'rep_', 'prj_', 'usr_']) expect(body).not.toContain(leak);
  await visitor.setViewportSize({ width: 390, height: 844 });
  await expectNoSideScroll(visitor);
  await evidenceShot(visitor, 'share-2-report-phone');
  await visitor.setViewportSize({ width: 1440, height: 900 });
  await evidenceShot(visitor, 'share-2-report');

  // 3. The owner turns it off; the same link now says it does not work.
  await share.getByRole('button', { name: 'Turn off' }).click();
  await expect(share.getByTestId('share-link')).toHaveAttribute('data-state', 'revoked');
  await expect(share.getByTestId('share-made')).toHaveCount(0);
  await visitor.reload();
  await expect(visitor.getByTestId('report-gone')).toContainText('This report link does not work');
  await expect(visitor.getByTestId('report-problem')).toHaveCount(0);
  const api = await visitor.request.get(`${env('E2E_API')}/reports/${url.split('/').at(-1)}`);
  expect(api.status()).toBe(404);
  await evidenceShot(visitor, 'share-3-turned-off');
});
