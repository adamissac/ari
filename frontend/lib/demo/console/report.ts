import fixtures from './fixtures.json';
import { DEMO_REPORT_STORAGE_KEY } from './state';

/**
 * The demo account's "Share report": links live in this tab's sessionStorage and the public
 * report is built from the recorded sample findings, so a visitor sees a sample report without
 * any backend. Tokens are fixed, obviously-sample strings; nothing is secret here.
 */

type Fixture = (key: string) => unknown;
interface DemoLink { id: string; token: string; created_at: string; expires_at: string; revoked_at: string | null }

const TOKEN_PREFIX = 'demo-sample-report-lumen-pay-';
const DAY = 86_400_000;
const FIXED = new Set(['fixed', 'verified', 'closed']);

function load(): DemoLink[] {
  try {
    const raw = globalThis.sessionStorage?.getItem(DEMO_REPORT_STORAGE_KEY);
    const value = raw ? JSON.parse(raw) as unknown : [];
    return Array.isArray(value) ? value as DemoLink[] : [];
  } catch {
    return [];
  }
}
function save(links: DemoLink[]): void {
  try { globalThis.sessionStorage?.setItem(DEMO_REPORT_STORAGE_KEY, JSON.stringify(links)); } catch { /* private mode: in-memory only */ }
}
const view = (link: DemoLink) => ({
  id: link.id, created_at: link.created_at, expires_at: link.expires_at, revoked_at: link.revoked_at,
  state: link.revoked_at ? 'revoked' : Date.parse(link.expires_at) <= Date.now() ? 'expired' : 'active',
});
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const NOT_FOUND = { error: { code: 'NOT_FOUND', message: 'report not found', details: {}, request_id: null } };

/** The sample report for the demo project, in the same allowlisted shape the backend returns. */
export function demoReport(fixture: Fixture): unknown {
  const project = fixtures.project_id;
  const name = (fixture(`GET /projects/${project}`) as { name?: string } | undefined)?.name ?? 'Demo project';
  const repos = ((fixture(`GET /projects/${project}/repositories`) as { items?: { full_name: string }[] } | undefined)?.items ?? []).map(r => r.full_name);
  const runs = (fixture(`GET /projects/${project}/assessments`) as { items?: { state: string; updated_at: string }[] } | undefined)?.items ?? [];
  const last = runs.filter(a => a.state === 'COMPLETED').map(a => a.updated_at).sort().at(-1) ?? null;
  const findings = (fixture(`GET /projects/${project}/findings`) as { items?: { title: string; status: string }[] } | undefined)?.items ?? [];
  // One entry per problem: the recordings hold a finding and its later, verified copy.
  const byTitle = new Map<string, 'open' | 'fixed'>();
  for (const f of findings) {
    const state = FIXED.has(f.status) ? 'fixed' : 'open';
    if (byTitle.get(f.title) !== 'fixed') byTitle.set(f.title, state);
  }
  const problems = [...byTitle].map(([title, state]) => ({
    title,
    why: 'Sample data from the demo account. In a real report this says, in plain words, why it matters.',
    state,
  }));
  return {
    project_name: name,
    repositories: repos,
    last_checked_at: last,
    open: problems.filter(p => p.state === 'open').length,
    fixed: problems.filter(p => p.state === 'fixed').length,
    problems,
  };
}

/** Handle the report-link routes, or return undefined for anything else. */
export function demoReportRoute(method: string, path: string, fixture: Fixture): Response | undefined {
  const report = /^\/reports\/([^/]+)$/.exec(path);
  if (report && method === 'GET') {
    const token = decodeURIComponent(report[1]!);
    const link = load().find(l => l.token === token);
    return link && view(link).state === 'active' ? reply(demoReport(fixture)) : reply(NOT_FOUND, 404);
  }
  const list = /^\/projects\/([^/]+)\/report-links$/.exec(path);
  if (list && list[1] === fixtures.project_id) {
    if (method === 'GET') return reply({ items: load().map(view).reverse() });
    if (method === 'POST') {
      const links = load();
      const now = Date.now();
      const n = String(links.length + 1).padStart(6, '0');
      const link: DemoLink = { id: `rpl_demo${n}`, token: `${TOKEN_PREFIX}${n}`, created_at: new Date(now).toISOString(), expires_at: new Date(now + 30 * DAY).toISOString(), revoked_at: null };
      save([...links, link]);
      return reply({ ...view(link), token: link.token }, 201);
    }
  }
  const revoke = /^\/report-links\/([^/]+)\/revoke$/.exec(path);
  if (revoke && method === 'POST') {
    const links = load();
    const link = links.find(l => l.id === revoke[1]);
    if (!link) return reply({ error: { ...NOT_FOUND.error, message: 'report link not found' } }, 404);
    link.revoked_at ??= new Date().toISOString();
    save(links);
    return reply(view(link));
  }
  return undefined;
}
