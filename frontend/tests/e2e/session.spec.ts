import { expect, test, type Page } from '@playwright/test';
import { env, signIn } from './helpers';

/** Sign out through the account menu and confirm the browser really is signed out. */
async function signOutViaMenu(page: Page, login: string): Promise<void> {
  await page.getByRole('button', { name: `Signed in as ${login}` }).first().click();
  await page.getByRole('menuitem', { name: 'Sign out' }).click();
  await expect(page.getByText('Sign out failed; you are still signed in')).toHaveCount(0);
  await page.goto('/projects');
  await expect(page.getByRole('button', { name: 'Development sign-in' })).toBeVisible();
  const me = await page.request.get(`${env('E2E_API')}/me`);
  expect(me.status()).toBe(401);
}

test('signing out ends the session, and a reload stays signed out', async ({ page }) => {
  await signIn(page, 'session-alice');
  await page.reload();
  await expect(page.getByTestId('signed-in-user')).toHaveText('session-alice'); // persists
  await signOutViaMenu(page, 'session-alice');
});

test('signing out still works after the session ended elsewhere', async ({ page }) => {
  await signIn(page, 'session-bob');
  await page.goto('/connect');
  await expect(page.getByTestId('signed-in-user')).toHaveText('session-bob');
  // End the session behind the page's back, as an expiry or another tab would.
  const api = env('E2E_API');
  const me = await (await page.request.get(`${api}/me`)).json();
  const ended = await page.request.post(`${api}/auth/logout`, {
    headers: { 'X-CSRF-Token': me.csrf_token },
  });
  expect(ended.status()).toBe(204);
  await signOutViaMenu(page, 'session-bob');
});

test('the next person to sign in on the same browser sees only their own account', async ({ page }) => {
  await signIn(page, 'session-carol');
  await signOutViaMenu(page, 'session-carol');
  await signIn(page, 'session-dave');
  const me = await (await page.request.get(`${env('E2E_API')}/me`)).json();
  expect(me.user.github_login).toBe('session-dave');
  await expect(page.getByText('session-carol')).toHaveCount(0);
});
