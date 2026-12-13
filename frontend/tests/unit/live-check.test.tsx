import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { ApiClient, type LiveCheckState, type LiveReport, type MeResponse } from '@hackatl/frontend-transport';
import { LiveResultTable, LiveSiteOnboarding, LiveSiteSetup } from '@/components/live-check';
import { setApiClient } from '@/lib/api';

const session: MeResponse = {
  user: { id: 'usr_12345678', github_login: 'tester', display_name: null, created_at: '2026-10-23T00:00:00Z' },
  memberships: [],
  csrf_token: 'test-csrf',
};
const base = { enabled: true as const, verify_path: '/.well-known/ari-verification.txt', checks: [], fixes: [], can_store_test_password: true };
const unverified: LiveCheckState = {
  ...base,
  site: { site_url: 'https://myapp.example', origin: 'https://myapp.example', token: 'ari-verify-0123456789abcdef', verified: false, verified_at: null, test_email: null },
};

afterEach(() => { cleanup(); setApiClient(undefined); });

async function install(answer: (url: string, body: unknown) => Response) {
  const calls: Array<{ url: string; body: unknown }> = [];
  const client = new ApiClient({
    baseUrl: 'http://localhost/api/v1',
    fetch: async (input, init) => {
      const url = String(input);
      if (url.endsWith('/me')) return Response.json(session);
      const body = init?.body ? JSON.parse(init.body as string) : undefined;
      calls.push({ url, body });
      return answer(url, body);
    },
  });
  setApiClient(client);
  await client.session();
  return calls;
}

it('shows the token and where to put it, then a plain error when verification fails', async () => {
  const calls = await install(() => Response.json(
    { error: { code: 'VALIDATION_FAILED', message: 'https://myapp.example/.well-known/ari-verification.txt did not contain this project\'s token.', details: {}, request_id: null } },
    { status: 422 },
  ));
  render(<LiveSiteSetup projectId="prj_12345678" state={unverified as Extract<LiveCheckState, { enabled: true }>} onChange={() => undefined} />);
  expect(screen.getByTestId('live-token').textContent).toBe('ari-verify-0123456789abcdef');
  expect(screen.getByTestId('live-verify-step').textContent).toContain('public/.well-known/ari-verification.txt');
  fireEvent.click(screen.getByTestId('live-verify'));
  expect((await screen.findByTestId('live-verify-error')).textContent).toContain('did not contain this project');
  expect(calls[0]!.url).toBe('http://localhost/api/v1/projects/prj_12345678/live-check/site/verify');
});

it('asks for confirmation before saving a test account', async () => {
  const verified = { ...unverified, site: { ...unverified.site!, verified: true } } as Extract<LiveCheckState, { enabled: true }>;
  const calls = await install(() => Response.json(verified));
  render(<LiveSiteSetup projectId="prj_12345678" state={verified} onChange={() => undefined} />);
  expect(screen.getByTestId('live-verified').textContent).toContain('is verified');
  fireEvent.change(screen.getByTestId('live-test-email'), { target: { value: 'me+ari-test@myapp.example' } });
  fireEvent.click(screen.getByTestId('live-test-confirm'));
  fireEvent.click(screen.getByTestId('live-test-save'));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]!.body).toEqual({ email: 'me+ari-test@myapp.example', confirm_test_account: true });
});

it('stays out of onboarding while the server flag is off', async () => {
  await install(() => Response.json({ enabled: false }));
  const { container } = render(<LiveSiteOnboarding projectId="prj_12345678" />);
  await new Promise(resolve => setTimeout(resolve, 20));
  expect(container.innerHTML).toBe('');
});

it('appears in onboarding when the flag is on', async () => {
  await install(() => Response.json({ ...base, site: null }));
  render(<LiveSiteOnboarding projectId="prj_12345678" />);
  expect((await screen.findByTestId('setup-live-site')).textContent).toContain('what a stranger can read');
});

it('reads a report in plain words', () => {
  const report: LiveReport = {
    site: 'https://myapp.example', supabase_url: 'https://abcd.supabase.co', key_role: 'anon', headline: 'x',
    tables: [{ table: 'notes', stranger_rows: 6, stranger_sample: [], stranger_columns: [], stranger_write: 'not tried', user_other_rows: 0, user_write_other: 'blocked', note: '' }],
    buckets: [{ bucket: 'invoices', stranger_listed: 3, public: true }],
  };
  render(<LiveResultTable report={report} label="latest" />);
  const table = screen.getByTestId('live-table-latest').textContent!;
  expect(table).toContain('public.notes');
  expect(table).toContain('6 rows');
  expect(table).toContain('lists 3 files, downloads them with no key');
});
