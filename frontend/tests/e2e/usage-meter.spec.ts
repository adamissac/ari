import { expect, test, type Page } from '@playwright/test';
import { completeSetup, env, evidenceShot, expectNoSideScroll, newUser } from './helpers';

const number = (text: string | null): number => Number((text ?? '').split(' of ')[0]?.replace(/,/g, '') ?? NaN);

/** Open the account menu in the console header and read "Lines checked" from the meter. */
async function linesOnMeter(page: Page): Promise<number> {
  await page.reload();
  await page.getByTestId('header-account').click();
  const meter = page.getByTestId('usage-meter');
  await expect(meter).toHaveAttribute('data-state', 'ready');
  return number(await meter.getByTestId('usage-lines').textContent());
}

test('a signed-in owner sees the usage meter, starts a check, and the lines go up', async ({ browser }) => {
  const projectId = env('E2E_USAGE_PROJECT_ID');
  const repoId = env('E2E_USAGE_REPO_ID');
  const page = await newUser(browser, 'e2e-alice');
  await completeSetup(page, projectId, repoId);

  await page.goto(`/projects/${projectId}/commits?repo=${encodeURIComponent(repoId)}`);
  await page.getByTestId('header-account').click();
  const meter = page.getByTestId('usage-meter');
  await expect(meter).toHaveAttribute('data-state', 'ready');
  await expect(meter).toContainText('Free plan');
  await expect(meter).toContainText('Lines checked');
  await expect(meter).toContainText('Proven fixes');
  await expect(meter.getByTestId('usage-note')).toBeVisible();
  const before = number(await meter.getByTestId('usage-lines').textContent());
  await evidenceShot(page, 'usage-meter-before');
  await page.keyboard.press('Escape');

  // A real check of the bound repository at the exact commit (limits are off in this stack).
  await page.getByLabel('Commit SHA').fill(env('E2E_COMMIT'));
  await page.getByRole('button', { name: 'Start assessment' }).click();
  await page.waitForURL(/\/assessments\/asm_/);

  // The worker counts the repository's size once it has the source; the meter shows it.
  await expect.poll(() => linesOnMeter(page), { timeout: 120_000, intervals: [1_000, 2_000, 5_000] }).toBeGreaterThan(before);
  await expect(page.getByTestId('usage-meter')).toContainText('Full checks');
  await evidenceShot(page, 'usage-meter-after');

  // The same meter on a phone: it fits without sideways scrolling.
  await page.setViewportSize({ width: 375, height: 800 });
  await page.reload();
  await page.getByTestId('header-account').click();
  await expect(page.getByTestId('usage-meter')).toHaveAttribute('data-state', 'ready');
  await expectNoSideScroll(page);
  await evidenceShot(page, 'usage-meter-phone');
});
