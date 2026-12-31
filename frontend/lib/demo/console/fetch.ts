import type { Fetch } from '@hackatl/frontend-transport';
import fixtures from './fixtures.json';
import { demoReportRoute } from './report';
import { simulate } from './sim';

type FixtureResponse = {
  status: number;
  content_type: string | null;
  headers?: Record<string, string>;
  body: unknown;
};

const capturedAt = Date.parse(fixtures.captured_at);
const responses = fixtures.responses as Record<string, FixtureResponse>;
const NOT_FOUND = {
  error: {
    code: 'NOT_FOUND',
    message: 'Not part of the demo account',
    details: {},
    request_id: null,
  },
};
const READ_ONLY = {
  error: {
    code: 'FORBIDDEN',
    message: 'This is the demo account: actions are turned off.',
    details: {},
    request_id: null,
  },
};

function shiftIsoDates(value: unknown, delta: number): unknown {
  if (Array.isArray(value)) return value.map(item => shiftIsoDates(item, delta));
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([key, child]) => [key, shiftIsoDates(child, delta)]));
  }
  if (typeof value !== 'string') return value;
  return value.replace(/\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\b/g, timestamp => {
    const time = Date.parse(timestamp);
    return Number.isNaN(time) ? timestamp : new Date(time + delta).toISOString();
  });
}

function canonicalQuery(search: string): string {
  return [...new URLSearchParams(search).entries()]
    .sort(([aKey, aValue], [bKey, bValue]) => aKey.localeCompare(bKey) || aValue.localeCompare(bValue))
    .map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(value)}`)
    .join('&');
}

function fixtureKey(pathname: string, search: string): string | undefined {
  const path = pathname.replace(/^\/api\/v1(?=\/|$)/, '').replace(/\/$/, '') || '/';
  const query = canonicalQuery(search);
  const exact = `GET ${path}${query ? `?${query}` : ''}`;
  if (responses[exact]) return exact;
  if (/\/assessments\/[^/]+\/events$/.test(path)) {
    const eventKey = Object.keys(responses).find(key => key.startsWith(`GET ${path}?`));
    if (eventKey) return eventKey;
  }
  return undefined;
}

type DemoFinding = { id: string; title: string; status: string; repo_id?: string; commit_sha?: string; assessment_id?: string; severity?: { level: string } | null };
const FIXED = new Set(['fixed', 'verified', 'closed']);

/** The demo account has no problems endpoint recorded: read the same story from its findings. */
function demoProblems(path: string, search: string, fixture: (key: string) => unknown): unknown {
  const one = /^\/findings\/([^/]+)\/problem$/.exec(path);
  if (one) {
    const detail = fixture(`GET /findings/${one[1]}`) as { finding?: DemoFinding } | undefined;
    if (!detail?.finding) return undefined;
    return toProblem(detail.finding, '');
  }
  const match = /^\/projects\/([^/]+)\/problems$/.exec(path);
  if (!match) return undefined;
  const repo = new URLSearchParams(search).get('repo_id');
  const page = (fixture(`GET /projects/${match[1]}/findings${repo ? `?repo_id=${repo}` : ''}`)
    ?? fixture(`GET /projects/${match[1]}/findings`)) as { items?: DemoFinding[] } | undefined;
  const items = (page?.items ?? []).map(f => toProblem(f, repo ?? ''));
  return { items, open: items.filter(p => p.state === 'open').length, fixed: items.filter(p => p.state === 'fixed').length };
}

function toProblem(f: DemoFinding, repo: string) {
  return {
    key: f.id, finding_id: f.id, repo_id: f.repo_id ?? repo, title: f.title, kind: null,
    severity: f.severity?.level ?? null, what: f.title,
    why: 'Sample data from the demo account. Open it to see the evidence and the fix.',
    state: FIXED.has(f.status) ? 'fixed' : 'open',
    fixed_in: FIXED.has(f.status) && f.commit_sha && f.assessment_id ? { assessment_id: f.assessment_id, commit_sha: f.commit_sha } : null,
    fixable: false, fix: null,
  };
}

async function sha256(text: string): Promise<string> {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(bytes)].map(byte => byte.toString(16).padStart(2, '0')).join('');
}

export const demoFetch: Fetch = async (input, init) => {
  const request = input instanceof Request ? input : undefined;
  const url = new URL(request?.url ?? String(input), globalThis.location?.origin ?? 'http://localhost');
  const method = (init?.method ?? request?.method ?? 'GET').toUpperCase();
  const path = url.pathname.replace(/^\/api\/v1(?=\/|$)/, '').replace(/\/$/, '') || '/';

  if (method === 'POST' && path === '/auth/logout') return new Response(null, { status: 204 });
  const delta = Date.now() - capturedAt;
  const fixture = (key: string) => {
    const recorded = responses[key];
    return recorded ? shiftIsoDates(recorded.body, delta) : undefined;
  };
  let body: unknown = null;
  if (method !== 'GET') {
    const text = init?.body !== undefined && init.body !== null ? String(init.body) : request ? await request.clone().text() : '';
    try { body = text ? JSON.parse(text) as unknown : null; } catch { body = null; }
  }
  const shared = demoReportRoute(method, path, fixture);
  if (shared) return shared;
  const simulated = simulate(method, path, url.searchParams, body, fixture, init?.signal ?? request?.signal);
  if (simulated) return simulated;

  const problems = demoProblems(path, url.search, fixture);
  if (problems) return new Response(JSON.stringify(problems), { status: 200, headers: { 'content-type': 'application/json' } });

  if (method !== 'GET') {
    return new Response(JSON.stringify(READ_ONLY), {
      status: 403,
      headers: { 'content-type': 'application/json' },
    });
  }

  const key = fixtureKey(url.pathname, url.search);
  const recorded = key ? responses[key] : undefined;
  if (!recorded) {
    return new Response(JSON.stringify(NOT_FOUND), {
      status: 404,
      headers: { 'content-type': 'application/json' },
    });
  }

  const shifted = shiftIsoDates(recorded.body, delta);
  const headers = new Headers(recorded.headers);
  if (recorded.content_type) headers.set('content-type', recorded.content_type);

  if (key?.startsWith('GET /artifacts/') && recorded.status === 200 && typeof shifted === 'string') {
    headers.set('x-artifact-sha256', await sha256(shifted));
  }

  const payload = typeof shifted === 'string'
    ? shifted
    : shifted === null ? null : JSON.stringify(shifted);
  return new Response(payload, { status: recorded.status, headers });
};
