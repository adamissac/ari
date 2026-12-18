import { expect, test, type Page } from '@playwright/test';
import { completeSetup, env, expectNoSideScroll, newUser } from './helpers';

/**
 * Every console route, on a 390px phone, against the real stack: no sideways scroll, every
 * visible button has a name, primary actions are at least 44px tall, and none of the old
 * product's words are on screen.
 */
const OLD_WORDS = /\bRL\b|Live Defense|Defense Lab|seven agents|7 agents|telemetry|incidents?\b|24\/7 defense/i;

async function settled(page: Page): Promise<void> {
  await page.waitForLoadState('networkidle').catch(() => undefined);
  await expect(page.getByRole('status').filter({ hasText: /^Loading/ })).toHaveCount(0, { timeout: 15_000 });
}

async function checkRoute(page: Page, path: string): Promise<void> {
  await page.goto(path);
  await settled(page);
  await expectNoSideScroll(page);
  const unnamed = await page.evaluate(() => [...document.querySelectorAll('button, [role="button"], [role="tab"], [role="switch"]')]
    .filter(el => (el as HTMLElement).offsetParent !== null)
    .filter(el => !(el.getAttribute('aria-label') || el.textContent?.trim() || el.getAttribute('title') || el.getAttribute('aria-labelledby')))
    .map(el => el.outerHTML.slice(0, 120)));
  expect(unnamed, `${path}: buttons without a name`).toEqual([]);
  const small = await page.evaluate(() => [...document.querySelectorAll('main .btn[data-variant="primary"], main a.bg-brand, main button.bg-brand')]
    .filter(el => (el as HTMLElement).offsetParent !== null)
    .map(el => ({ text: el.textContent?.trim().slice(0, 40), h: Math.round(el.getBoundingClientRect().height) }))
    .filter(el => el.h < 44));
  expect(small, `${path}: primary actions under 44px`).toEqual([]);
  const text = await page.locator('main').innerText();
  expect(text.match(OLD_WORDS)?.[0] ?? null, `${path}: old product wording`).toBeNull();
}

test('every console route fits a phone, names its buttons and uses plain words', async ({ browser }) => {
  test.setTimeout(180_000);
  const page = await newUser(browser, 'e2e-alice');
  await completeSetup(page);
  await page.setViewportSize({ width: 390, height: 844 });
  const project = env('E2E_PROJECT_ID');
  const repo = `?repo=${encodeURIComponent(env('E2E_REPO_ID'))}`;
  for (const path of [
    '/connect',
    `/projects/${project}${repo}`,
    `/projects/${project}/findings${repo}`,
    `/projects/${project}/live${repo}`,
    `/projects/${project}/settings${repo}`,
    `/projects/${project}/commits${repo}`,
    `/projects/${project}/approvals${repo}`,
    `/projects/${project}/monitoring${repo}`,
    `/projects/${project}/scopes${repo}`,
    `/projects/${project}/setup${repo}`,
  ]) await checkRoute(page, path);
});

test('the signed-out sign-in screen speaks to founders and fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/connect');
  await expect(page.getByRole('heading', { name: 'Sign in to check your app' })).toBeVisible();
  await expect(page.getByText('Sign in with GitHub, then pick the repository your app lives in.')).toBeVisible();
  const github = page.getByRole('link', { name: 'Continue with GitHub' });
  await expect(github).toBeVisible();
  await expectNoSideScroll(page);
  // Keyboard users can see where they are.
  for (let i = 0; i < 15 && !(await github.evaluate(el => el === document.activeElement)); i += 1) await page.keyboard.press('Tab');
  await expect(github).toBeFocused();
  expect(await github.evaluate(el => getComputedStyle(el).outlineStyle)).not.toBe('none');
});

test('people who ask for less motion get no running animations', async ({ browser }) => {
  const context = await browser.newContext({ reducedMotion: 'reduce' });
  const page = await context.newPage();
  await page.goto('/connect');
  const long = await page.evaluate(() => document.getAnimations()
    .filter(animation => {
      const timing = animation.effect?.getComputedTiming();
      return timing && (timing.iterations === Infinity || Number(timing.duration) > 1);
    }).length);
  expect(long).toBe(0);
  await context.close();
});
