import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ApiClient, ApiError, type PublicReport } from '@hackatl/frontend-transport';
import { afterEach, describe, expect, it, vi } from 'vitest';
import fixtures from '@/lib/demo/console/fixtures.json';
import { demoFetch } from '@/lib/demo/console/fetch';
import { resetDemoSimulation } from '@/lib/demo/console/state';
import { isProjectOwner, reportHeadline, reportUrl, reportVerdict } from '@/lib/report-share';

const mocks = vi.hoisted(() => ({
  token: 'T'.repeat(43),
  reportLinks: vi.fn(), createReportLink: vi.fn(), revokeReportLink: vi.fn(), publicReport: vi.fn(),
}));
vi.mock('@/lib/api', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/api')>(),
  api: () => ({ reportLinks: mocks.reportLinks, createReportLink: mocks.createReportLink, revokeReportLink: mocks.revokeReportLink, publicReport: mocks.publicReport }),
}));
vi.mock('next/navigation', () => ({ useParams: () => ({ token: mocks.token }) }));

import { ShareReport } from '@/components/share-report';
import SharedReportPage from '@/app/report/[token]/page';

afterEach(() => { cleanup(); vi.clearAllMocks(); resetDemoSimulation(); });

const notFound = () => new ApiError(404, { code: 'NOT_FOUND', message: 'report not found', details: {}, request_id: null });
const report: PublicReport = {
  project_name: 'vibe-notes', repositories: ['demo/vibe-notes'], last_checked_at: new Date().toISOString(), open: 1, fixed: 1,
  problems: [
    { title: 'Files in the avatars storage bucket can be downloaded by anyone.', why: 'A public bucket serves every file.', state: 'open' },
    { title: 'Anyone can read and change every row in public.notes.', why: 'Row-level security was off.', state: 'fixed' },
  ],
};
const active = { id: 'rpl_1', state: 'active' as const, created_at: '2026-12-18T00:00:00Z', expires_at: '2027-01-17T00:00:00Z', revoked_at: null };

describe('report wording', () => {
  it('says the numbers plainly', () => {
    expect(reportHeadline({ open: 0, fixed: 3 })).toBe('Checked by Ari: 0 open problems, 3 proven fixed.');
    expect(reportHeadline({ open: 1, fixed: 0 })).toBe('Checked by Ari: 1 open problem, 0 proven fixed.');
    expect(reportVerdict({ open: 0, fixed: 0, last_checked_at: null })).toMatch(/not finished a check/);
    expect(reportVerdict({ open: 0, fixed: 2, last_checked_at: 'x' })).toMatch(/fresh check proved it/);
    expect(reportVerdict({ open: 2, fixed: 0, last_checked_at: 'x' })).toMatch(/2 things a stranger could still reach/);
    expect(reportUrl('https://ari.example/', 'ab_C-1')).toBe('https://ari.example/report/ab_C-1');
  });
  it('treats only org owners as owners', () => {
    const me = { memberships: [{ organization: { id: 'org_a' }, role: 'owner' }, { organization: { id: 'org_b' }, role: 'member' }] } as never;
    expect(isProjectOwner(me, { org_id: 'org_a' })).toBe(true);
    expect(isProjectOwner(me, { org_id: 'org_b' })).toBe(false);
    expect(isProjectOwner(me, { org_id: 'org_c' })).toBe(false);
  });
});

describe('ShareReport', () => {
  it('makes a link, shows it once with Copy, and turns it off', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    mocks.reportLinks.mockResolvedValueOnce([]).mockResolvedValueOnce([active]).mockResolvedValue([{ ...active, state: 'revoked', revoked_at: '2026-12-18T01:00:00Z' }]);
    mocks.createReportLink.mockResolvedValue({ ...active, token: mocks.token });
    mocks.revokeReportLink.mockResolvedValue({ ...active, state: 'revoked' });
    render(<ShareReport projectId="prj_1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Make a share link' }));
    const url = await screen.findByTestId('share-url');
    expect((url as HTMLInputElement).value).toBe(`${window.location.origin}/report/${mocks.token}`);
    expect(screen.getByText(/cannot show it again/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/report/${mocks.token}`));
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeTruthy();
    fireEvent.click(await screen.findByRole('button', { name: 'Turn off' }));
    await waitFor(() => expect(mocks.revokeReportLink).toHaveBeenCalledWith('rpl_1'));
    await waitFor(() => expect(screen.queryByTestId('share-made')).toBeNull());
    expect((await screen.findByTestId('share-link')).getAttribute('data-state')).toBe('revoked');
    expect(screen.queryByRole('button', { name: 'Turn off' })).toBeNull();
  });
  it('says when a link could not be made', async () => {
    mocks.reportLinks.mockResolvedValue([]);
    mocks.createReportLink.mockRejectedValue(new ApiError(429, { code: 'RATE_LIMITED', message: 'rate limit exceeded', details: {}, request_id: null }));
    render(<ShareReport projectId="prj_1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Make a share link' }));
    expect(await screen.findByText(/The link was not made/)).toBeTruthy();
  });
});

describe('/report/[token]', () => {
  it('loads, then shows the counts and plain problems', async () => {
    let resolve: (r: PublicReport) => void = () => undefined;
    mocks.publicReport.mockReturnValue(new Promise(r => { resolve = r; }));
    render(<SharedReportPage />);
    expect(screen.getByText(/Loading the security report/)).toBeTruthy();
    resolve(report);
    expect((await screen.findByTestId('report-headline')).textContent).toBe('Checked by Ari: 1 open problem, 1 proven fixed.');
    expect(mocks.publicReport).toHaveBeenCalledWith(mocks.token, expect.anything());
    expect(screen.getByTestId('report-project').textContent).toBe('vibe-notes');
    expect(screen.getAllByTestId('report-problem')).toHaveLength(2);
    expect(screen.getByText('Proven fixed', { selector: 'h2' })).toBeTruthy();
    expect(screen.getByTestId('report-cta').getAttribute('href')).toBe('/');
  });
  it('shows an empty report honestly', async () => {
    mocks.publicReport.mockResolvedValue({ ...report, open: 0, fixed: 0, problems: [] });
    render(<SharedReportPage />);
    expect((await screen.findByTestId('report-empty')).textContent).toMatch(/No problems found/);
  });
  it('shows one "does not work" state for a revoked, expired or unknown link', async () => {
    mocks.publicReport.mockRejectedValue(notFound());
    render(<SharedReportPage />);
    expect((await screen.findByTestId('report-gone')).textContent).toMatch(/turned it off, or it expired/);
    expect(screen.getByTestId('report-cta')).toBeTruthy();
  });
  it('shows other failures as errors with a retry', async () => {
    mocks.publicReport.mockRejectedValue(new TypeError('fetch failed'));
    render(<SharedReportPage />);
    expect(await screen.findByText(/Backend unreachable/)).toBeTruthy();
    expect(screen.queryByTestId('report-gone')).toBeNull();
  });
});

describe('demo account report', () => {
  it('makes a sample link and renders a sample report through the real transport', async () => {
    const demo = new ApiClient({ baseUrl: 'http://demo.test/api/v1', fetch: demoFetch });
    await demo.session();
    const link = await demo.createReportLink(fixtures.project_id);
    expect(link.token).toMatch(/^demo-sample-report-/);
    const shared = await demo.publicReport(link.token);
    expect(shared.project_name).toMatch(/^Lumen Pay/);
    expect(shared.repositories).toEqual(['lumen-pay/payments-api']);
    expect(shared.open + shared.fixed).toBe(shared.problems.length);
    expect(shared.fixed).toBeGreaterThan(0);
    expect((await demo.reportLinks(fixtures.project_id)).map(l => l.state)).toEqual(['active']);
    await demo.revokeReportLink(link.id);
    await expect(demo.publicReport(link.token)).rejects.toMatchObject({ status: 404 });
    await expect(demo.publicReport('X'.repeat(43))).rejects.toMatchObject({ status: 404 });
  });
});
