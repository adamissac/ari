import { expect, test, type Page } from '@playwright/test';
import { env, newUser } from './helpers';

/**
 * Screenshots of the main screens, desktop and phone, for docs/screens. Only runs when
 * E2E_SCREENS names an output folder (for example E2E_SCREENS=before).
 */
const out = process.env.E2E_SCREENS;
test.skip(!out, 'set E2E_SCREENS to capture screens');

async function shoot(page: Page, name: string): Promise<void> {
  await page.waitForLoadState('networkidle').catch(() => undefined);
  await page.waitForTimeout(600);
  await page.screenshot({ path: `../docs/screens/${out}/${name}.png`, fullPage: false });
}

for (const [device, viewport] of [['desktop', { width: 1440, height: 900 }], ['phone', { width: 390, height: 844 }]] as const) {
  test(`main screens on ${device}`, async ({ browser }) => {
    const page = await newUser(browser, 'e2e-alice');
    await page.setViewportSize(viewport);
    await page.goto('/');
    await shoot(page, `${device}-1-home`);
    await page.goto('/projects');
    await shoot(page, `${device}-2-projects`);
    await page.goto('/connect');
    await shoot(page, `${device}-3-connect`);
    const project = env('E2E_PROJECT_ID');
    await page.goto(`/projects/${project}`);
    await shoot(page, `${device}-4-project`);
    await page.goto(`/projects/${project}/findings`);
    await shoot(page, `${device}-5-findings`);
    const first = page.locator(`a[href*="/projects/${project}/findings/"]`).first();
    if (await first.count()) {
      await first.click();
      await shoot(page, `${device}-6-finding`);
    }
    await page.goto(`/projects/${project}/live`);
    await shoot(page, `${device}-7-live`);
    for (const [index, route] of ['commits', 'approvals', 'monitoring', 'scopes', 'settings'].entries()) {
      await page.goto(`/projects/${project}/${route}`);
      await shoot(page, `${device}-${8 + index}-${route}`);
    }
    expect(true).toBe(true);
  });
}
