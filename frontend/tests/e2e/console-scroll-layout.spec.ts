import { mkdir } from 'node:fs/promises';
import path from 'node:path';
import { expect, test } from '@playwright/test';
import { completeSetup, env, newUser } from './helpers';

test('console navigation stays in place while the overview scrolls', async ({ browser }) => {
  const page = await newUser(browser, 'e2e-alice');
  const projectId = env('E2E_PROJECT_ID');
  const repoId = env('E2E_REPO_ID');
  await completeSetup(page, projectId, repoId);
  const captureDir = process.env.CAPTURE_DIR;
  if (captureDir) await mkdir(captureDir, { recursive: true });

  for (const [width, height] of [[1440, 900], [390, 844]] as const) {
    await page.setViewportSize({ width, height });
    await page.goto(`/projects/${projectId}?repo=${repoId}`);
    await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
    await expect(page.getByTestId('fix-path')).toBeVisible();
    await page.getByTestId('activity').locator('summary').first().click();
    await expect(page.getByText('Review attempts', { exact: true })).toBeVisible();
    await page.waitForTimeout(300);

    if (width >= 1024) {
      // Sidebar layout: the page itself never scrolls; the content column does.
      const before = await page.locator('.project-tabbar').evaluate(el => Math.round(el.getBoundingClientRect().top));
      await page.locator('.project-body').evaluate(el => el.scrollTo(0, 300));
      await expect.poll(() => page.locator('.project-body').evaluate(el => el.scrollTop)).toBeGreaterThan(0);
      expect(await page.evaluate(() => window.scrollY)).toBe(0);
      expect(await page.locator('.site-header').evaluate(el => Math.round(el.getBoundingClientRect().top))).toBe(0);
      expect(await page.locator('.project-tabbar').evaluate(el => Math.round(el.getBoundingClientRect().top))).toBe(before);
      if (captureDir) await page.screenshot({ path: path.join(captureDir, `analytics-${width}-scroll-300.png`), fullPage: false });
      continue;
    }

    for (const scrollY of [50, 300]) {
      await page.evaluate(y => window.scrollTo(0, y), scrollY);
      await page.waitForTimeout(150);
      await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(scrollY);
      const layout = await page.evaluate(() => {
        const rect = (selector: string) => {
          const element = document.querySelector(selector);
          if (!element) return null;
          const bounds = element.getBoundingClientRect();
          const style = getComputedStyle(element);
          const alpha = Number(style.backgroundColor.match(/[,/]\s*([\d.]+)\s*\)$/)?.[1] ?? 1);
          return {
            top: Math.round(bounds.top),
            bottom: Math.round(bounds.bottom),
            height: Math.round(bounds.height),
            position: style.position,
            zIndex: style.zIndex,
            background: style.backgroundColor,
            borderImageSource: style.borderImageSource,
            backgroundAlpha: alpha,
            backdropFilter: style.backdropFilter,
          };
        };
        return {
          scrollY: window.scrollY,
          viewport: [window.innerWidth, window.innerHeight],
          documentWidth: document.documentElement.scrollWidth,
          siteHeader: rect('.site-header'),
          projectHeader: rect('.project-shell > header'),
          tabBand: rect('.project-tabbar'),
        };
      });
      expect(layout.siteHeader?.top).toBe(0);
      expect(layout.siteHeader?.backgroundAlpha).toBeGreaterThanOrEqual(0.95);
      expect(layout.siteHeader?.backdropFilter).toBe('none');
      expect(Number(layout.siteHeader?.zIndex)).toBeGreaterThan(Number(layout.tabBand?.zIndex));
      expect(layout.tabBand?.position).toBe('sticky');
      expect(layout.tabBand!.top).toBeGreaterThanOrEqual(layout.siteHeader!.bottom);
      expect(layout.tabBand?.backgroundAlpha).toBeGreaterThanOrEqual(0.95);
      expect(layout.tabBand?.backdropFilter).toBe('none');
      if (scrollY === 300) {
        expect(Math.abs(layout.tabBand!.top - layout.siteHeader!.bottom)).toBeLessThanOrEqual(1);
      }
      console.log(JSON.stringify({ route: 'analytics', ...layout }));
      if (captureDir) {
        await page.screenshot({
          path: path.join(captureDir, `analytics-${width}-scroll-${scrollY}.png`),
          fullPage: false,
        });
      }
    }
  }

  await page.setViewportSize({ width: 320, height: 700 });
  await page.goto(`/projects/${projectId}/monitoring?repo=${repoId}`);
  await expect(page.getByTestId('monitoring-stats')).toBeVisible();
  const overflow = await page.evaluate(() => {
    const width = document.documentElement.clientWidth;
    const elements = [...document.querySelectorAll('body *')].flatMap(element => {
      const bounds = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      if (bounds.width === 0 || style.display === 'none') return [];
      const rightOverflow = Math.max(0, bounds.right - width);
      const scrollOverflow = Math.max(0, element.scrollWidth - element.clientWidth);
      if (rightOverflow < 1 && scrollOverflow < 1) return [];
      return [{
        tag: element.tagName.toLowerCase(),
        className: typeof element.className === 'string' ? element.className : '',
        testId: element.getAttribute('data-testid'),
        right: Math.round(bounds.right),
        width: Math.round(bounds.width),
        clientWidth: element.clientWidth,
        scrollWidth: element.scrollWidth,
        rightOverflow: Math.round(rightOverflow),
        scrollOverflow: Math.round(scrollOverflow),
        text: (element.textContent ?? '').trim().replace(/\s+/g, ' ').slice(0, 90),
      }];
    }).sort((a, b) => b.rightOverflow - a.rightOverflow || b.scrollOverflow - a.scrollOverflow);
    return { viewport: width, documentWidth: document.documentElement.scrollWidth, elements: elements.slice(0, 20) };
  });
  console.log(JSON.stringify({ route: 'monitoring', ...overflow }));
  expect(overflow.documentWidth).toBeLessThanOrEqual(overflow.viewport);
  if (captureDir) {
    await page.screenshot({ path: path.join(captureDir, 'monitoring-320.png'), fullPage: false });
  }
});
