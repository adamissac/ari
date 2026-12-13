import { expect, test, type Page } from '@playwright/test';
import { completeSetup, env, evidenceShot, newUser } from './helpers';

/**
 * The live check through the real UI, API, worker and Postgres. The "deployed app" is the
 * vibe-notes sample on its local stand-in (stack.py), which enforces the app's real Postgres
 * policies. `PUT /__ari_demo/token` on it stands in for the owner deploying the token file.
 */

async function ownProject(page: Page): Promise<{ projectId: string; repoId: string }> {
  const csrf = ((await (await page.request.get(`${env('E2E_API')}/me`)).json()) as { csrf_token: string }).csrf_token;
  const stamp = Date.now();
  const created = await page.request.post(`${env('E2E_API')}/projects`, { data: { name: `Live ${stamp}` }, headers: { 'X-CSRF-Token': csrf } });
  expect(created.status()).toBe(201);
  const projectId = (await created.json()).id as string;
  const connected = await page.request.post(`${env('E2E_API')}/projects/${projectId}/repositories`, {
    data: { full_name: `acme/vibe-notes-${stamp}`, installation_id: null },
    headers: { 'X-CSRF-Token': csrf },
  });
  expect(connected.status()).toBe(201);
  return { projectId, repoId: (await connected.json()).id as string };
}

async function deployToken(page: Page, token: string): Promise<void> {
  const r = await page.request.put(`${env('E2E_LIVE_SITE')}/__ari_demo/token`, { data: token });
  expect(r.ok()).toBe(true);
}

test('onboarding verifies the live site, then the live check shows what a stranger can read', async ({ browser }) => {
  const page = await newUser(browser, 'e2e-live-owner');
  const { projectId, repoId } = await ownProject(page);
  await completeSetup(page, projectId, repoId);

  // Onboarding: the live-site step sits on the finished setup view.
  const step = page.getByTestId('setup-live-site');
  await expect(step).toBeVisible();
  await page.getByTestId('live-site-url').fill('http://myapp.example');
  await page.getByTestId('live-site-save').click();
  await expect(page.getByTestId('live-site-error')).toContainText('https');

  await page.getByTestId('live-site-url').fill(env('E2E_LIVE_SITE'));
  await page.getByTestId('live-site-save').click();
  const token = (await page.getByTestId('live-token').textContent())!.trim();
  expect(token).toMatch(/^ari-verify-[0-9a-f]{32}$/);
  await expect(page.getByTestId('live-verify-step')).toContainText('public/.well-known/ari-verification.txt');

  // Before verification the Live check page shows the token and offers nothing to run.
  await page.goto(`/projects/${projectId}/live`);
  await expect(page.getByTestId('live-token')).toHaveText(token);
  await expect(page.getByTestId('live-run')).toHaveCount(0);
  await page.goto(`/projects/${projectId}/setup?repo=${encodeURIComponent(repoId)}`);
  await expect(page.getByTestId('setup-live-site')).toBeVisible();

  // Not deployed yet: a plain reason.
  await page.getByTestId('live-verify').click();
  await expect(page.getByTestId('live-verify-error')).toContainText("did not contain this project's token");
  await evidenceShot(page, 'live-check-verify-failed');

  await deployToken(page, token);
  await page.getByTestId('live-verify').click();
  await expect(page.getByTestId('live-verified')).toContainText('is verified');

  // A real user's account is refused; an ari-test account needs the confirmation.
  await page.getByTestId('live-test-email').fill('maya.chen@example.com');
  await page.getByTestId('live-test-confirm').check();
  await page.getByTestId('live-test-save').click();
  await expect(page.getByTestId('live-test-error')).toContainText('ari-test');
  await page.getByTestId('live-test-email').fill(env('E2E_LIVE_TEST_EMAIL'));
  await page.getByTestId('live-test-save').click();
  await expect(page.getByTestId('live-test-saved')).toContainText(env('E2E_LIVE_TEST_EMAIL'));
  await evidenceShot(page, 'live-check-onboarding-verified');

  // The live check page: stranger-read headline first.
  await page.getByTestId('setup-live-open').click();
  await expect(page).toHaveURL(new RegExp(`/projects/${projectId}/live`));
  await page.getByTestId('live-test-password').fill(env('E2E_LIVE_TEST_PASSWORD'));
  await page.getByTestId('live-run').click();
  const headline = page.getByTestId('live-headline');
  await expect(headline).toContainText("A stranger could read 3 users' emails from public.profiles", { timeout: 60_000 });
  const latest = page.getByTestId('live-table-latest');
  await expect(latest).toContainText('public.notes');
  await expect(latest).toContainText('6 rows');
  await expect(latest).toContainText('downloads them with no key');
  // Other users' data never appears in full: samples are redacted on the server.
  await expect(page.getByText(/omar\.haddad|lena\.fischer/)).toHaveCount(0);
  await evidenceShot(page, 'live-check-headline');

  // A second run gives before and after.
  await expect(page.getByTestId('live-run')).toBeEnabled();
  await page.getByTestId('live-try-writes').check();
  await page.getByTestId('live-run').click();
  await expect(page.getByTestId('live-table-before')).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId('live-table-latest')).toContainText('could change a row');

  // The token is taken down: the next run stops before reading anything, and says why.
  await deployToken(page, '');
  await expect(page.getByTestId('live-run')).toBeEnabled();
  await page.getByTestId('live-run').click();
  await expect(page.getByTestId('live-last-failed')).toContainText('verification file is no longer on your site', { timeout: 60_000 });
  await evidenceShot(page, 'live-check-token-removed');
});
