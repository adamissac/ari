import { expect, test, type Locator, type Page } from '@playwright/test';
import { completeSetup, env, evidenceShot, newUser } from './helpers';

const project = () => env('E2E_PROJECT_ID');

async function expectStatusBadgesInsideRows(rows: Locator, statusTestId: string) {
  const count = await rows.count();
  expect(count).toBeGreaterThan(0);
  for (let index = 0; index < count; index++) {
    const row = rows.nth(index);
    const badge = row.getByTestId(statusTestId);
    await expect(badge).toBeVisible();
    const rowBox = await row.boundingBox();
    const badgeBox = await badge.boundingBox();
    expect(rowBox).not.toBeNull();
    expect(badgeBox).not.toBeNull();
    expect(badgeBox!.x).toBeGreaterThanOrEqual(rowBox!.x);
    expect(badgeBox!.x + badgeBox!.width).toBeLessThanOrEqual(rowBox!.x + rowBox!.width + 0.5);
  }
}

async function expectNoDocumentOverflow(page: Page, context = '') {
  const { clientWidth, scrollWidth } = await page.evaluate(() => ({
    clientWidth: document.documentElement.clientWidth,
    scrollWidth: document.documentElement.scrollWidth,
  }));
  expect(scrollWidth, `${context}: document width ${scrollWidth}px > viewport ${clientWidth}px`).toBeLessThanOrEqual(clientWidth);
}

test('project page titles stay below the tab band at every route and viewport', async ({ browser }) => {
  test.setTimeout(120_000);
  const page = await newUser(browser, 'e2e-alice');
  const repo = env('E2E_REPO_ID');
  const base = `/projects/${project()}`;
  const routes = ['', '/commits', '/findings', '/approvals', '/settings', '/monitoring', '/scopes', '/expectations'];
  await completeSetup(page, project(), repo);

  for (const [width, height] of [[1440, 900], [1024, 900], [390, 844], [320, 700]] as const) {
    await page.setViewportSize({ width, height });
    for (const route of routes) {
      await page.goto(`${base}${route}?repo=${repo}`);
      const band = page.locator('.project-tabbar');
      const content = page.locator('.project-body');
      await expect(band).toBeVisible();
      await expect(content).toBeVisible();
      const tabLayout = await page.locator('.project-tab-scroll .project-tab').evaluateAll(links => links.map(link => {
        const label = link.querySelector('.project-tab-label')!;
        return {
          text: label.textContent,
          display: getComputedStyle(label).display,
          labelWidth: label.getBoundingClientRect().width,
          height: link.getBoundingClientRect().height,
        };
      }));
      expect(tabLayout.map(tab => tab.text)).toEqual(['Analytics', 'Commits', 'Findings', 'Approvals', 'Settings']);
      // From 1024px the tabs are sidebar rows for a pointer; below that they are touch targets.
      const sidebar = width >= 1024;
      expect(tabLayout.every(tab => tab.display !== 'none' && tab.labelWidth > 0 && tab.height >= (sidebar ? 32 : 44))).toBe(true);
      if (sidebar) {
        const edges = await page.evaluate(() => ({
          navRight: document.querySelector('.project-tabbar')!.getBoundingClientRect().right,
          bodyLeft: document.querySelector('.project-body')!.getBoundingClientRect().left,
          pageScrolls: document.documentElement.scrollHeight > window.innerHeight + 1,
        }));
        expect(edges.navRight, `${route} sidebar at ${width}px`).toBeLessThanOrEqual(edges.bodyLeft);
        expect(edges.pageScrolls, `${route}: only the content column scrolls at ${width}px`).toBe(false);
        continue;
      }
      if (width <= 639) {
        const overflow = await page.locator('.project-tab-scroll').evaluate(element => element.scrollWidth > element.clientWidth);
        const fadeWidth = await page.locator('.project-more').evaluate(element => parseFloat(getComputedStyle(element, '::before').width));
        expect(overflow, `tabs should scroll at ${width}px`).toBe(true);
        expect(fadeWidth, `tab fade should be visible at ${width}px`).toBeGreaterThan(0);
      }

      for (const scrollY of [0, 480]) {
        await page.evaluate(y => window.scrollTo(0, y), scrollY);
        const layout = await page.evaluate(() => {
          const tabBand = document.querySelector('.project-tabbar')!;
          const siteHeader = document.querySelector('.site-header')!;
          const projectBody = document.querySelector('.project-body')!;
          const pageTitle = projectBody.querySelector('.page-title');
          const tabRect = tabBand.getBoundingClientRect();
          const headerRect = siteHeader.getBoundingClientRect();
          return {
            tabTop: tabRect.top,
            tabBottom: tabRect.bottom + window.scrollY,
            headerBottom: headerRect.bottom,
            bodyTop: projectBody.getBoundingClientRect().top + window.scrollY,
            titleTop: pageTitle ? pageTitle.getBoundingClientRect().top + window.scrollY : null,
            position: getComputedStyle(tabBand).position,
            scrollY: window.scrollY,
            siteZIndex: Number(getComputedStyle(siteHeader).zIndex),
            tabZIndex: Number(getComputedStyle(tabBand).zIndex),
          };
        });
        expect(layout.position, `${route} at ${width}px`).toBe('sticky');
        expect(layout.siteZIndex, `${route} at ${width}px`).toBeGreaterThan(layout.tabZIndex);
        if (scrollY === 0) {
          expect(layout.bodyTop, `${route} at ${width}px`).toBeGreaterThanOrEqual(layout.tabBottom);
          if (layout.titleTop !== null) expect(layout.titleTop, `${route} title at ${width}px`).toBeGreaterThanOrEqual(layout.tabBottom);
        } else {
          expect(layout.tabTop, `${route} at ${width}px`).toBeGreaterThanOrEqual(layout.headerBottom - 1);
          if (layout.scrollY >= 300) {
            expect(layout.tabTop, `${route} at ${width}px`).toBeLessThanOrEqual(layout.headerBottom + 1);
          }
        }
      }
      await expectNoDocumentOverflow(page, `${route || '/'} at ${width}px`);
    }
  }
});

test('repo analytics and commits stay scoped to seeded payments-lite data', async ({ browser }) => {
  const page = await newUser(browser, 'e2e-alice');
  const repoId = env('E2E_REPO_ID');
  const commit = env('E2E_COMMIT');

  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: width === 1440 ? 900 : 844 });
    await page.goto(`/projects/${project()}?repo=${repoId}`);
    await expect(page.getByRole('heading', { name: 'Analytics' })).toBeVisible();
    await expect(page.getByText(/From Ari's saved records for acme\/payments-lite/)).toBeVisible();
    await expect(page.getByText('Checks run', { exact: true })).toBeVisible();
    await expectNoDocumentOverflow(page);

    await page.goto(`/projects/${project()}/commits?repo=${repoId}&commit=${commit}`);
    await expect(page.getByRole('heading', { name: 'Commits', exact: true })).toBeVisible();
    await expect(page.getByTestId(`commit-row-${commit}`)).toBeVisible();
    await page.getByRole('tab', { name: '7 agents', exact: true }).click();
    const agents = page.getByTestId('agent-team');
    await expect(agents).toBeVisible();
    for (const agent of ['scout', 'probe', 'trace', 'diagnose', 'patch', 'verify', 'fortify']) {
      await expect(agents.getByTestId(`agent-${agent}`)).toBeVisible();
    }
    const agentMap = page.getByTestId('commit-agent-map');
    await expect(agentMap.getByTestId('commit-agent-summary')).toBeVisible();
    const replayButton = agentMap.getByRole('button', { name: 'Watch the replay' });
    await expect(replayButton).toHaveAttribute('aria-expanded', 'false');
    await replayButton.click();
    const replayMap = agentMap.locator('.amap-grid-compact');
    await expect(replayMap).toBeVisible();
    if (width === 1440) {
      await replayMap.scrollIntoViewIfNeeded();
      const bounds = await replayMap.evaluate(root => ({
        mapBottom: root.querySelector('.amap-map')!.getBoundingClientRect().bottom,
        inspector: root.querySelector('.amap-inspect')!.getBoundingClientRect(),
      }));
      expect(bounds.mapBottom).toBeLessThanOrEqual(900);
      expect(bounds.inspector.top).toBeGreaterThanOrEqual(0);
      expect(bounds.inspector.bottom).toBeLessThanOrEqual(900);
    }
    if (width === 390) {
      const phasesFit = await agentMap.locator('.amap-phases-compact').evaluate(element => {
        const bounds = element.getBoundingClientRect();
        return Array.from(element.querySelectorAll('button')).every(button => {
          const buttonBounds = button.getBoundingClientRect();
          return buttonBounds.left >= bounds.left && buttonBounds.right <= bounds.right;
        });
      });
      expect(phasesFit).toBe(true);
    }
    await expectNoDocumentOverflow(page);
  }
});

test('fresh repository redirects Analytics to setup and locks project tabs', async ({ browser }) => {
  const page = await newUser(browser, 'e2e-alice');
  const me = await page.request.get(`${env('E2E_API')}/me`);
  const csrf = (await me.json()).csrf_token as string;
  const created = await page.request.post(`${env('E2E_API')}/projects`, {
    data: { name: `Setup gate ${Date.now()}` },
    headers: { 'X-CSRF-Token': csrf },
  });
  expect(created.status()).toBe(201);
  const project = await created.json();
  const connected = await page.request.post(`${env('E2E_API')}/projects/${project.id}/repositories`, {
    data: { full_name: 'acme/setup-walkthrough', installation_id: null },
    headers: { 'X-CSRF-Token': csrf },
  });
  expect(connected.status()).toBe(201);
  const repo = await connected.json();

  await page.goto(`/projects/${project.id}?repo=${repo.id}`);
  await expect(page).toHaveURL(new RegExp(`/projects/${project.id}/setup\\?repo=${repo.id}`));
  await expect(page.getByTestId('setup-step-1')).toBeVisible();
  const tabs = page.locator('.project-tab-scroll');
  await expect(tabs.locator('[aria-disabled="true"]')).toHaveCount(5);
  await expect(tabs.getByRole('link')).toHaveCount(0);
  await page.getByRole('button', { name: 'Setup' }).click();
  await expect(page.getByRole('link', { name: 'Setup' })).toBeVisible();
  // Monitoring, Authorized scopes and Expectations stay locked until setup is done.
  await expect(page.locator('.project-more-menu [aria-disabled="true"]')).toHaveCount(3);
});

test('owner edits project settings and they persist on reload', async ({ browser }) => {
  const page = await newUser(browser, 'e2e-alice');
  await page.goto(`/projects/${project()}/settings`);
  const form = page.getByRole('form', { name: 'Project settings' });
  const interval = form.getByLabel('Minimum interval between reassessments (s)');
  await expect(interval).toHaveValue(/\d+/);
  const updatedInterval = await interval.inputValue() === '900' ? '901' : '900';
  // The form renders the action row at the top and the bottom; scope to the bottom
  // row, which also carries the "Saved." status text.
  const save = form.getByRole('button', { name: 'Save settings' }).last();
  await expect(save).toBeDisabled();
  await interval.fill('abc');
  await expect(form.getByRole('alert')).toContainText('Minimum interval');
  await interval.fill(updatedInterval);
  await save.click();
  await expect(form.getByRole('status')).toContainText('Saved.');
  await page.reload();
  await expect(page.getByLabel('Minimum interval between reassessments (s)')).toHaveValue(updatedInterval);
  await evidenceShot(page, 'settings');
});

test('owner opts into defense from OFF and the setting persists after reload', async ({ browser }) => {
  const page = await newUser(browser, 'e2e-alice');
  const me = await page.request.get(`${env('E2E_API')}/me`);
  const created = await page.request.post(`${env('E2E_API')}/projects`, {
    data: { name: 'Defense opt-in' },
    headers: { 'X-CSRF-Token': (await me.json()).csrf_token },
  });
  expect(created.status()).toBe(201);
  const fresh = await created.json();
  await page.goto(`/projects/${fresh.id}/monitoring`);
  const toggle = page.getByRole('switch', { name: '24/7 defense' });
  await expect(toggle).toHaveAttribute('aria-checked', 'false');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-checked', 'true');
  await expect(toggle).toBeEnabled();
  await page.reload();
  await expect(toggle).toHaveAttribute('aria-checked', 'true');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-checked', 'false');
  await expect(toggle).toBeEnabled();
  await page.reload();
  await expect(toggle).toHaveAttribute('aria-checked', 'false');
});

test('expectations page shows the version-pinned snapshot view', async ({ browser }) => {
  const page = await newUser(browser, 'e2e-alice');
  await page.goto(`/projects/${project()}/expectations?repo=${env('E2E_REPO_ID')}`);
  await expect(page.getByRole('button', { name: 'Expectations' })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByText(/No indexed snapshot|awaiting a human decision/)).toBeVisible();
  await evidenceShot(page, 'expectations');
});

test('findings use contained mobile rows and a desktop table, and commits fit a phone', async ({ browser }) => {
  const page = await newUser(browser, 'e2e-alice');
  const repoId = env('E2E_REPO_ID');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/projects/${project()}/findings?repo=${repoId}`);
  await page.getByRole('tab', { name: /^Fixed/ }).click();
  const findingsTable = page.getByTestId('findings-table-scroll');
  const findingsMobile = page.getByTestId('findings-mobile-list');
  await expect(findingsMobile).toBeVisible();
  await expect(findingsTable).toBeHidden();
  await expectStatusBadgesInsideRows(findingsMobile.getByTestId('finding-mobile-row'), 'finding-mobile-status');
  await expectNoDocumentOverflow(page);
  await evidenceShot(page, 'findings-mobile');

  await page.setViewportSize({ width: 1440, height: 1000 });
  await expect(findingsTable).toBeVisible();
  await expect(findingsMobile).toBeHidden();

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/projects/${project()}/commits?repo=${repoId}`);
  await expectNoDocumentOverflow(page);
  await evidenceShot(page, 'project-overview-mobile');
});
