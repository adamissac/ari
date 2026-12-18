import { mkdir } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { env, newUser, expectNoSideScroll } from './helpers';

// GitHub discovery and metadata fixtures exercise layout; session and app routing are real.
test('workspace design stays navigable and fits desktop and phone', async ({ browser }) => {
  const page = await newUser(browser, 'e2e-alice');
  const full = env('E2E_WORKSPACE_REPO');
  const [org, repo] = full.split('/');
  const sha = env('E2E_COMMIT');
  await page.route('**/api/v1/github/repositories', route => route.fulfill({ json: { items: [
    { full_name: full, installation_id: 1, default_branch: 'main', private: true, connected_repo_id: env('E2E_WORKSPACE_REPO_ID'), disconnected: false },
    { full_name: 'northstar/design-system', installation_id: 2, default_branch: 'main', private: false, connected_repo_id: null, disconnected: false },
    { full_name: 'orbit/checkout', installation_id: 3, default_branch: 'main', private: true, connected_repo_id: null, disconnected: false },
  ], next_cursor: null, install_url: null, live_checked: true } }));
  await page.route(`**/api/v1/repositories/${env('E2E_WORKSPACE_REPO_ID')}/commits`, route => route.fulfill({ json: { items: [
    { sha, message: 'Validate payment boundaries', author: 'e2e-alice', committed_at: null, html_url: null },
  ], next_cursor: null, available: true, reason: null } }));
  const screenshots = process.env.ARI_UI_SCREENSHOTS;
  if (screenshots) await mkdir(screenshots, { recursive: true });
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 1000 });
    await page.goto('/connect');
    await expect(page.getByRole('heading', { name: 'Organizations' })).toBeVisible();
    const permissions = page.getByRole('region', { name: 'GitHub App permissions' });
    await expect(permissions).toBeVisible();
    for (const permission of ['Contents: read & write', 'Pull requests: read & write', 'Metadata: read-only', 'Events: push, pull request, repository']) {
      await expect(permissions).toContainText(permission);
    }
    await expect(page.getByRole('link', { name: 'Install the GitHub App' })).toHaveCount(0);
    await expect(page.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name: 'Projects', exact: true })).toHaveAttribute('aria-current', 'page');
    await expect(page.getByTestId(`connect-org-${org}`)).toBeVisible();
    await expectNoSideScroll(page);
    if (screenshots) await page.screenshot({ animations: 'disabled', path: `${screenshots}/organizations-${width}.png`, fullPage: true });
    await page.getByTestId(`connect-org-${org}`).click();
    await expect(page.getByTestId(`connect-repo-${full}`).getByRole('button', { name: 'Continue setup' })).toBeVisible();
    await expect(page.getByLabel('Filter repositories')).toBeVisible();
    await expectNoSideScroll(page);
    if (screenshots) await page.screenshot({ animations: 'disabled', path: `${screenshots}/repositories-${width}.png`, fullPage: true });
    await page.getByTestId(`connect-repo-${full}`).getByRole('button', { name: 'Continue setup' }).click();
    await expect(page).toHaveURL(/\/projects\/[^/]+\/setup\?repo=/);
    await expect(page.getByTestId('setup-step-1')).toBeVisible();
    await expect(page.locator('[data-testid^="setup-step-"]')).toHaveCount(1);
    await page.goto(`/connect/${org}/${repo}`);
    await expect(page).toHaveURL(`/connect/${org}/${repo}`);
    await page.getByRole('link', { name: /Validate payment boundaries/ }).click();
    await expect(page.getByRole('tab')).toHaveCount(2);
    await page.getByRole('tab', { name: 'Security check' }).click();
    await expect(page.getByTestId('commit-agent-map')).toBeVisible();
    await expectNoSideScroll(page);
    if (screenshots) await page.screenshot({ animations: 'disabled', path: `${screenshots}/agents-${width}.png`, fullPage: true });
    await page.goto('/');
    await expect(page.locator('#hero-title')).toBeVisible();
    await expect.poll(() => page.locator('#hero-title').first().evaluate(el => Number(getComputedStyle(el).opacity))).toBe(1);
    await expectNoSideScroll(page);
    if (screenshots) await page.screenshot({ animations: 'disabled', path: `${screenshots}/landing-${width}.png` });
    await page.getByTestId('landing-footer').scrollIntoViewIfNeeded();
    await expect(page.getByRole('navigation', { name: 'Footer' })).toBeVisible();
    await expectNoSideScroll(page);
    if (screenshots) await page.screenshot({ animations: 'disabled', path: `${screenshots}/footer-${width}.png` });
  }
});
