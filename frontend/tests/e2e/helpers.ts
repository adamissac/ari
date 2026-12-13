import { expect, type Browser, type Page } from '@playwright/test';

export const env = (name: string): string => {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is not set; run through tests/e2e/stack.py`);
  return value;
};

/** Sign in through the real backend dev-login endpoint via the rendered form. */
export async function signIn(page: Page, login: string): Promise<void> {
  await page.goto('/projects'); // the home page is public; console pages show sign-in
  await page.getByLabel('GitHub login').fill(login);
  await page.getByRole('button', { name: 'Development sign-in' }).click();
  await expect(page.getByTestId('signed-in-user')).toHaveText(login);
}

export async function newUser(browser: Browser, login: string): Promise<Page> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await signIn(page, login);
  return page;
}

export async function completeSetup(
  page: Page,
  projectId = env('E2E_PROJECT_ID'),
  repoId = env('E2E_REPO_ID'),
): Promise<void> {
  await page.goto(`/projects/${projectId}/setup?repo=${encodeURIComponent(repoId)}`);
  // Setup is saved on the server, so a second user of the same repo resumes where it was left.
  const step = page.locator('[data-testid^="setup-step-"]');
  const done = page.getByTestId('setup-done');
  await expect(step.or(done)).toBeVisible();
  // Setup already finished (by this or another user): it is shown as complete, never asked again.
  if (await done.isVisible()) return;
  await answerSetupSteps(page);
  await page.getByRole('button', { name: 'Finish setup', exact: true }).click();
  await expect(page.getByTestId('setup-done')).toBeVisible();
}

/** Answer the four setup steps (repository, check every push, allow safe testing) up to Start. */
export async function answerSetupSteps(page: Page): Promise<void> {
  const step = page.locator('[data-testid^="setup-step-"]');
  for (let guard = 0; guard < 4; guard += 1) {
    await expect(step).toBeVisible();
    const id = await step.getAttribute('data-testid');
    if (id === 'setup-step-8') return;
    if (id === 'setup-step-6') {
      const approve = page.getByRole('button', { name: /Approve sandbox testing/ });
      if (await approve.isVisible().catch(() => false)) await approve.click();
      await expect(page.getByText(/Testing authorized/)).toBeVisible();
    }
    await page.getByRole('button', { name: 'Continue', exact: true }).click();
    await expect(step).not.toHaveAttribute('data-testid', id!);
  }
  await expect(page.getByTestId('setup-step-8')).toBeVisible();
}

/** Full-page screenshot of real executed test data (never fixtures), kept with the test results. */
export async function evidenceShot(page: Page, name: string): Promise<void> {
  await page.screenshot({ path: `test-results/evidence/${name}.png`, fullPage: true });
}

/** No sideways scrolling at the current viewport; on failure, name the widest leaf elements. */
export async function expectNoSideScroll(page: Page): Promise<void> {
  const report = await page.evaluate(() => {
    const limit = window.innerWidth + 1;
    const wide = [...document.querySelectorAll('body *')]
      .filter(e => e.getBoundingClientRect().right > limit && ![...e.children].some(c => c.getBoundingClientRect().right > limit))
      .slice(0, 8)
      .map(e => `${e.tagName.toLowerCase()}.${String(e.className).split(' ').slice(0, 4).join('.')} right=${Math.round(e.getBoundingClientRect().right)}`);
    return { width: document.documentElement.scrollWidth, limit, wide };
  });
  expect(report.width, `page is ${report.width}px wide at ${report.limit - 1}px: ${report.wide.join(' | ')}`).toBeLessThanOrEqual(report.limit);
}
