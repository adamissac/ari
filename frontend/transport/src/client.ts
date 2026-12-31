import { decode, ProtocolError } from './contracts.js';
import type * as C from './contracts.js';

export type Fetch = typeof globalThis.fetch;
export interface Page<T> { items: T[]; next_cursor: string | null }
export interface RequestOptions { signal?: AbortSignal }
/** A create/decide call: `idempotencyKey` makes a retry of the same user action replay instead of duplicating. */
export interface MutationOptions extends RequestOptions { idempotencyKey?: string }
export class ApiError extends Error {
  override name = 'ApiError';
  constructor(readonly status: number, readonly error: C.ErrorBody) { super(error.message); }
}
export interface ClientOptions { baseUrl: string; fetch?: Fetch }
const segment = (id: string): string => {
  if (!/^[A-Za-z0-9_-]+$/.test(id)) throw new ProtocolError('Invalid resource identifier');
  return encodeURIComponent(id);
};

export class ApiClient {
  readonly baseUrl: string;
  readonly fetch: Fetch;
  private csrf: string | undefined;
  constructor(options: ClientOptions) {
    const url = new URL(options.baseUrl);
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
      throw new ProtocolError('Expected an HTTP API URL without credentials, query or fragment');
    }
    this.baseUrl = url.href.replace(/\/$/, '');
    this.fetch = options.fetch ?? globalThis.fetch.bind(globalThis);
  }
  clearSession(): void { this.csrf = undefined; }
  private async request(path: string, schema: Parameters<typeof decode>[0] | null | typeof RAW, options: RequestOptions = {}, body?: unknown, key?: string, envelope?: 'assessment', page = false, method: 'POST' | 'PATCH' = 'POST'): Promise<unknown> {
    const headers = new Headers({ Accept: 'application/json' });
    if (body !== undefined) {
      if (!this.csrf && path !== '/auth/dev/login' && path !== '/auth/logout') throw new ProtocolError('Load the authenticated session before a mutation');
      headers.set('Content-Type', 'application/json');
      if (this.csrf) headers.set('X-CSRF-Token', this.csrf);
    }
    if (key !== undefined) {
      if (!key.trim()) throw new ProtocolError('An idempotency key is required');
      headers.set('Idempotency-Key', key);
    }
    const response = await this.fetch(this.baseUrl + path, {
      method: body === undefined ? 'GET' : method, credentials: 'include', headers,
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      ...(options.signal ? { signal: options.signal } : {}),
    });
    if (response.status === 401) this.clearSession();
    if (schema === null && response.ok) {
      if (response.status !== 204) throw new ProtocolError('Expected an empty response');
      await response.body?.cancel();
      return undefined;
    }
    const value = await readJson(response);
    if (!response.ok) throw new ApiError(response.status, decode<C.ErrorResponse>('ErrorResponse', value).error);
    if (schema === null) throw new ProtocolError('Expected an empty response');
    if (schema === RAW) return value;
    if (page) {
      if (!value || typeof value !== 'object' || Array.isArray(value)) throw new ProtocolError('Invalid list response');
      const record = value as Record<string, unknown>;
      if (!Array.isArray(record.items) || !(record.next_cursor === null || typeof record.next_cursor === 'string') || Object.keys(record).some(k => k !== 'items' && k !== 'next_cursor')) throw new ProtocolError('Invalid list response');
      return { items: record.items.map(item => decode(schema as Parameters<typeof decode>[0], item)), next_cursor: record.next_cursor };
    }
    if (envelope) {
      if (!value || typeof value !== 'object' || !(envelope in value)) throw new ProtocolError('Invalid assessment acceptance envelope');
      return decode(schema as Parameters<typeof decode>[0], (value as Record<string, unknown>)[envelope]);
    }
    return decode(schema as Parameters<typeof decode>[0], value);
  }
  async session(options?: RequestOptions): Promise<C.MeResponse> {
    this.clearSession();
    const me = await this.request('/me', 'MeResponse', options) as C.MeResponse;
    this.csrf = me.csrf_token;
    return me;
  }
  // Development-only backend endpoint, deliberately never called automatically.
  async devLogin(body: C.DevLoginRequest, options?: RequestOptions): Promise<C.MeResponse> {
    this.clearSession();
    const me = await this.request('/auth/dev/login', 'MeResponse', options, body) as C.MeResponse;
    this.csrf = me.csrf_token;
    return me;
  }
  /**
   * Sign out. Never strands the user: with no CSRF token (an earlier 401 cleared it) it
   * reloads the session first; a stale token (another tab signed in again) is refreshed
   * and the sign-out retried once. An expired session is cleared by the server as-is.
   */
  async logout(options?: RequestOptions): Promise<void> {
    if (!this.csrf) await this.session(options).catch((error: unknown) => {
      if (!(error instanceof ApiError && error.status === 401)) throw error;
    });
    try {
      await this.request('/auth/logout', null, options, {});
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 403 && error.error.code === 'CSRF_FAILED')) throw error;
      await this.session(options).catch((e: unknown) => {
        if (!(e instanceof ApiError && e.status === 401)) throw e;
      });
      await this.request('/auth/logout', null, options, {});
    }
    this.clearSession();
  }
  private list<T>(path: string, schema: Parameters<typeof decode>[0], options?: RequestOptions): Promise<Page<T>> {
    return this.request(path, schema, options, undefined, undefined, undefined, true) as Promise<Page<T>>;
  }
  projects(options?: RequestOptions): Promise<Page<C.Project>> {
    return this.list('/projects', 'Project', options);
  }
  repositories(projectId: string, options?: RequestOptions): Promise<Page<C.Repository>> {
    return this.list(`/projects/${segment(projectId)}/repositories`, 'Repository', options);
  }
  scopes(projectId: string, options?: RequestOptions): Promise<Page<C.AuthorizedScope>> {
    return this.list(`/projects/${segment(projectId)}/scopes`, 'AuthorizedScope', options);
  }
  /**
   * Newest first, 50 per page. Pass the previous page's `next_cursor` as `cursor` for the next (older) page.
   * `repoId` filters on the server, so one repository's history is never hidden behind another's first page.
   */
  assessments(projectId: string, options?: RequestOptions & { cursor?: string; repoId?: string }): Promise<Page<C.Assessment>> {
    const query = [
      ...(options?.repoId === undefined ? [] : [`repo_id=${segment(options.repoId)}`]),
      ...(options?.cursor === undefined ? [] : [`cursor=${segment(options.cursor)}`]),
    ];
    const path = `/projects/${segment(projectId)}/assessments${query.length ? `?${query.join('&')}` : ''}`;
    return this.list(path, 'Assessment', options?.signal ? { signal: options.signal } : undefined);
  }
  agentRuns(assessmentId: string, options?: RequestOptions): Promise<Page<C.AgentRun>> {
    return this.list(`/assessments/${segment(assessmentId)}/runs`, 'AgentRun', options);
  }
  /** All findings, or only one repository's when `repoId` is given (filtered on the server). */
  /** `dedupe`: an unproven suspicion repeated across commits comes back only from the newest review that raised it. */
  findings(projectId: string, options?: RequestOptions & { repoId?: string; dedupe?: boolean }): Promise<Page<C.Finding>> {
    const params = [...(options?.repoId === undefined ? [] : [`repo_id=${segment(options.repoId)}`]), ...(options?.dedupe ? ['dedupe=true'] : [])];
    const query = params.length ? `?${params.join('&')}` : '';
    return this.list(`/projects/${segment(projectId)}/findings${query}`, 'Finding', options?.signal ? { signal: options.signal } : undefined);
  }
  /** All of the project's approvals, or one repository's (linked on the server by assessment or scope target). */
  approvals(projectId: string, options?: RequestOptions & { repoId?: string }): Promise<Page<C.Approval>> {
    const query = options?.repoId === undefined ? '' : `?repo_id=${segment(options.repoId)}`;
    return this.list(`/projects/${segment(projectId)}/approvals${query}`, 'Approval', options?.signal ? { signal: options.signal } : undefined);
  }
  async auditEvents(projectId: string, options?: RequestOptions & { cursor?: string; limit?: number }): Promise<{
    items: Array<Pick<C.AuditEvent, 'action' | 'subject_id' | 'at' | 'details'>>;
    next_cursor: string | null;
  }> {
    const limit = options?.limit ?? 500;
    if (!Number.isInteger(limit) || limit < 1 || limit > 500 || (options?.cursor !== undefined && !/^\d+$/.test(options.cursor))) {
      throw new ProtocolError('Invalid audit event pagination');
    }
    const params = new URLSearchParams({ project_id: segment(projectId), limit: String(limit) });
    if (options?.cursor !== undefined) params.set('cursor', options.cursor);
    const record = object(await this.request(`/audit?${params}`, RAW, options), 'audit event list');
    if (!Array.isArray(record.items)
      || !(record.next_cursor === null || (typeof record.next_cursor === 'string' && /^\d+$/.test(record.next_cursor)))) {
      throw new ProtocolError('Invalid audit event list');
    }
    const items = record.items.map(raw => {
      const event = object(raw, 'audit event');
      if (typeof event.action !== 'string' || typeof event.subject_id !== 'string' || typeof event.at !== 'string'
        || !event.details || typeof event.details !== 'object' || Array.isArray(event.details)) {
        throw new ProtocolError('Invalid audit event list');
      }
      return {
        action: event.action,
        subject_id: event.subject_id,
        at: event.at,
        details: event.details as Record<string, unknown>,
      };
    });
    return { items, next_cursor: record.next_cursor as string | null };
  }
  /** What fix delivery does right now, as the server decides it (authorizer still an owner, deployment gate). */
  async deliveryAuthority(projectId: string, options?: RequestOptions): Promise<DeliveryAuthority> {
    const r = object(await this.request(`/projects/${segment(projectId)}/delivery-authority`, RAW, options), 'delivery authority');
    const modes = ['manual', 'pull_request', 'auto'];
    if (!modes.includes(r.configured_mode as string) || !modes.includes(r.effective_mode as string)
      || !['manual', 'inactive', 'active', 'revoked'].includes(r.state as string)
      || !(r.authorized_by === null || typeof r.authorized_by === 'string') || typeof r.direct_commits_allowed !== 'boolean') {
      throw new ProtocolError('Invalid delivery authority');
    }
    return r as unknown as DeliveryAuthority;
  }
  /** Outside-in check of the owner's verified live site. `enabled: false` while the server flag is off. */
  async liveCheck(projectId: string, options?: RequestOptions): Promise<LiveCheckState> {
    return liveState(await this.request(`/projects/${segment(projectId)}/live-check`, RAW, options));
  }
  async setLiveSite(projectId: string, siteUrl: string, options?: RequestOptions): Promise<LiveCheckState> {
    return liveState(await this.request(`/projects/${segment(projectId)}/live-check/site`, RAW, options, { site_url: siteUrl }));
  }
  async verifyLiveSite(projectId: string, options?: RequestOptions): Promise<LiveCheckState> {
    return liveState(await this.request(`/projects/${segment(projectId)}/live-check/site/verify`, RAW, options, {}));
  }
  /** `email: null` removes the test account. The server only accepts emails with "ari-test" before the @. */
  async setLiveTestAccount(projectId: string, body: { email: string | null; confirm_test_account: boolean }, options?: RequestOptions): Promise<LiveCheckState> {
    return liveState(await this.request(`/projects/${segment(projectId)}/live-check/test-account`, RAW, options, body));
  }
  /** The password is used for this run only; the server stores it encrypted and wipes it when the check starts. */
  async startLiveCheck(projectId: string, body: { test_password: string | null; try_writes: boolean }, options?: RequestOptions): Promise<{ id: string; state: string }> {
    const r = object(await this.request(`/projects/${segment(projectId)}/live-check/runs`, RAW, options, body), 'live check');
    if (typeof r.id !== 'string') throw new ProtocolError('Invalid live check');
    return r as { id: string; state: string };
  }
  /** Problems in plain words, one per stable key, with open/fixed and the latest fix request. */
  async problems(projectId: string, options?: RequestOptions & { repoId?: string }): Promise<ProblemList> {
    const query = options?.repoId === undefined ? '' : `?repo_id=${segment(options.repoId)}`;
    const r = object(await this.request(`/projects/${segment(projectId)}/problems${query}`, RAW, options), 'problems');
    if (!Array.isArray(r.items) || typeof r.open !== 'number' || typeof r.fixed !== 'number') throw new ProtocolError('Invalid problems');
    return { items: r.items.map(problem), open: r.open, fixed: r.fixed };
  }
  async problem(findingId: string, options?: RequestOptions): Promise<Problem> {
    return problem(await this.request(`/findings/${segment(findingId)}/problem`, RAW, options));
  }
  /** "Fix it": write, prove and open one pull request. Asking again returns the same request. */
  async requestFix(findingId: string, options?: RequestOptions): Promise<FixRequest> {
    return fixRequest(await this.request(`/findings/${segment(findingId)}/fix`, RAW, options, {}));
  }
  /** Owner only: the project's shareable report links. Tokens are never listed. */
  async reportLinks(projectId: string, options?: RequestOptions): Promise<ReportLink[]> {
    const r = object(await this.request(`/projects/${segment(projectId)}/report-links`, RAW, options), 'report links');
    if (!Array.isArray(r.items)) throw new ProtocolError('Invalid report links');
    return r.items.map(reportLink);
  }
  /** Owner only: a new link. `token` appears in this answer only; the server keeps its hash. */
  async createReportLink(projectId: string, body: { expires_in_days?: number } = {}, options?: RequestOptions): Promise<ReportLinkCreated> {
    const r = await this.request(`/projects/${segment(projectId)}/report-links`, RAW, options, body);
    const link = reportLink(r);
    const token = (r as Record<string, unknown>).token;
    if (typeof token !== 'string' || !/^[A-Za-z0-9_-]{32,200}$/.test(token)) throw new ProtocolError('Invalid report link token');
    return { ...link, token };
  }
  async revokeReportLink(linkId: string, options?: RequestOptions): Promise<ReportLink> {
    return reportLink(await this.request(`/report-links/${segment(linkId)}/revoke`, RAW, options, {}));
  }
  /** Public, no session: the shared report. Any field beyond the allowlist is rejected, never rendered. */
  async publicReport(token: string, options?: RequestOptions): Promise<PublicReport> {
    return publicReport(await this.request(`/reports/${segment(token)}`, RAW, options));
  }
  project(id: string, options?: RequestOptions): Promise<C.Project> {
    return this.request(`/projects/${segment(id)}`, 'Project', options) as Promise<C.Project>;
  }
  createProject(body: C.ProjectCreate, options?: MutationOptions): Promise<C.Project> {
    return this.request('/projects', 'Project', options, body, options?.idempotencyKey) as Promise<C.Project>;
  }
  connectRepository(projectId: string, body: C.RepositoryConnect, options?: RequestOptions): Promise<C.Repository> {
    return this.request(`/projects/${segment(projectId)}/repositories`, 'Repository', options, body) as Promise<C.Repository>;
  }
  /** Take over a repository another Ari project has live; the server requires live GitHub admin access. */
  claimRepository(projectId: string, body: C.RepositoryConnect, options?: RequestOptions): Promise<C.Repository> {
    return this.request(`/projects/${segment(projectId)}/repositories/claim`, 'Repository', options, body) as Promise<C.Repository>;
  }
  repository(repoId: string, options?: RequestOptions): Promise<C.Repository> {
    return this.request(`/repositories/${segment(repoId)}`, 'Repository', options) as Promise<C.Repository>;
  }
  updateRepository(repoId: string, body: C.RepositoryUpdate, options?: RequestOptions): Promise<C.Repository> {
    return this.request(`/repositories/${segment(repoId)}`, 'Repository', options, body, undefined, undefined, false, 'PATCH') as Promise<C.Repository>;
  }
  /** Setup walkthrough progress saved on the server for this repository. */
  repositorySetup(repoId: string, options?: RequestOptions): Promise<C.RepositorySetup> {
    return this.request(`/repositories/${segment(repoId)}/setup`, 'RepositorySetup', options) as Promise<C.RepositorySetup>;
  }
  saveRepositorySetup(repoId: string, body: C.RepositorySetupUpdate, options?: RequestOptions): Promise<C.RepositorySetup> {
    return this.request(`/repositories/${segment(repoId)}/setup`, 'RepositorySetup', options, body, undefined, undefined, false, 'PATCH') as Promise<C.RepositorySetup>;
  }
  /** Owner kill-switch: parks the repository server-side; the GitHub App grant stays until uninstalled. */
  disconnectRepository(repoId: string, options?: RequestOptions): Promise<{ id: string; disconnected: boolean }> {
    return this.request(`/repositories/${segment(repoId)}/disconnect`, RAW, options, {}) as Promise<{ id: string; disconnected: boolean }>;
  }
  /** Re-enables a disconnected repository after GitHub re-confirms the owner's access. Automatic reviews stay off. */
  reconnectRepository(repoId: string, options?: RequestOptions): Promise<{ id: string; disconnected: boolean }> {
    return this.request(`/repositories/${segment(repoId)}/reconnect`, RAW, options, {}) as Promise<{ id: string; disconnected: boolean }>;
  }
  /** Owner re-run of a failed or invalid build-recipe proposal; joins a run that is already pending. */
  retryBuildRecipe(repoId: string, options?: RequestOptions): Promise<C.RecipeRetryAccepted> {
    return this.request(`/repositories/${segment(repoId)}/recipe/retry`, 'RecipeRetryAccepted', options, {}) as Promise<C.RecipeRetryAccepted>;
  }
  createSnapshot(repoId: string, body: C.SnapshotCreate, key: string, options?: RequestOptions): Promise<C.Snapshot> {
    return this.request(`/repositories/${segment(repoId)}/snapshots`, 'Snapshot', options, body, key) as Promise<C.Snapshot>;
  }
  /** Newest first. `status: 'ready'` lists the snapshots intelligence reads can use. */
  snapshots(repoId: string, query: SnapshotQuery = {}, options?: RequestOptions): Promise<Page<C.Snapshot>> {
    const params = new URLSearchParams();
    if (query.status) params.set('status', query.status);
    if (query.limit !== undefined) params.set('limit', String(query.limit));
    if (query.cursor) params.set('cursor', query.cursor);
    const qs = params.toString();
    return this.list(`/repositories/${segment(repoId)}/snapshots${qs ? `?${qs}` : ''}`, 'Snapshot', options);
  }
  snapshot(id: string, options?: RequestOptions): Promise<C.Snapshot> {
    return this.request(`/snapshots/${segment(id)}`, 'Snapshot', options) as Promise<C.Snapshot>;
  }
  createScope(projectId: string, body: C.ScopeCreate, options?: MutationOptions): Promise<C.AuthorizedScope> {
    return this.request(`/projects/${segment(projectId)}/scopes`, 'AuthorizedScope', options, body, options?.idempotencyKey) as Promise<C.AuthorizedScope>;
  }
  approveScope(id: string, options?: RequestOptions): Promise<C.AuthorizedScope> {
    return this.request(`/scopes/${segment(id)}/approve`, 'AuthorizedScope', options, {}) as Promise<C.AuthorizedScope>;
  }
  startAssessment(projectId: string, body: C.AssessmentCreate, key: string, options?: RequestOptions): Promise<C.Assessment> {
    if (typeof key !== 'string' || !key.trim()) throw new ProtocolError('An idempotency key is required');
    return this.request(`/projects/${segment(projectId)}/assessments`, 'Assessment', options, body, key, 'assessment') as Promise<C.Assessment>;
  }
  reviewActivity(id: string, options?: RequestOptions): Promise<C.ReviewActivity> {
    return this.request(`/assessments/${segment(id)}/activity`, 'ReviewActivity', options) as Promise<C.ReviewActivity>;
  }
  assessment(id: string, options?: RequestOptions): Promise<C.AssessmentDetail> {
    return this.request(`/assessments/${segment(id)}`, 'AssessmentDetail', options) as Promise<C.AssessmentDetail>;
  }
  decideApproval(id: string, body: C.ApprovalDecision, options?: MutationOptions): Promise<C.Approval> {
    return this.request(`/approvals/${segment(id)}/decision`, 'Approval', options, body, options?.idempotencyKey) as Promise<C.Approval>;
  }
  revokeScope(id: string, options?: RequestOptions): Promise<C.AuthorizedScope> {
    return this.request(`/scopes/${segment(id)}/revoke`, 'AuthorizedScope', options, {}) as Promise<C.AuthorizedScope>;
  }
  eventsLog(assessmentId: string, after = 0, options?: RequestOptions): Promise<Page<C.StreamEvent>> {
    if (!Number.isSafeInteger(after) || after < 0) throw new ProtocolError('Invalid event cursor');
    return this.list(`/assessments/${segment(assessmentId)}/events/log?after=${after}`, 'StreamEvent', options);
  }
  async cancelAssessment(id: string, options?: RequestOptions): Promise<CancelResult> {
    const value = await this.request(`/assessments/${segment(id)}/cancel`, RAW, options, {});
    const record = object(value, 'cancel response');
    if (record.assessment_id !== id || typeof record.cancelled !== 'boolean' || record.cancel_requested !== true) {
      throw new ProtocolError('Invalid cancel response');
    }
    return { assessment_id: id, cancelled: record.cancelled, cancel_requested: true };
  }
  async finding(id: string, options?: RequestOptions): Promise<FindingDetail> {
    const record = object(await this.request(`/findings/${segment(id)}`, RAW, options), 'finding response');
    if (!Array.isArray(record.records) || Object.keys(record).some(k => k !== 'finding' && k !== 'records')) {
      throw new ProtocolError('Invalid finding response');
    }
    const finding = decode<C.Finding>('Finding', record.finding);
    const records = record.records.map(item => {
      const entry = object(item, 'finding record');
      const type = entry.type;
      if (typeof type !== 'string' || !(type in RECORD_SCHEMAS)) throw new ProtocolError('Unknown finding record type');
      const name = RECORD_SCHEMAS[type as FindingRecord['type']];
      return { type, record: decode(name, entry.record) } as FindingRecord;
    });
    return { finding, records };
  }
  /** Report assembled by the backend only from persisted records (shared AssessmentReport). */
  report(assessmentId: string, options?: RequestOptions): Promise<C.AssessmentReport> {
    return this.request(`/assessments/${segment(assessmentId)}/report`, 'AssessmentReport', options) as Promise<C.AssessmentReport>;
  }
  patches(findingId: string, options?: RequestOptions): Promise<Page<C.PatchView>> {
    return this.list(`/findings/${segment(findingId)}/patches`, 'PatchView', options);
  }
  acceptRisk(findingId: string, body: C.AcceptRisk, options?: RequestOptions): Promise<C.Finding> {
    return this.request(`/findings/${segment(findingId)}/accept-risk`, 'Finding', options, body) as Promise<C.Finding>;
  }
  pendingApprovals(projectId: string, options?: RequestOptions): Promise<Page<C.Approval>> {
    return this.list(`/projects/${segment(projectId)}/approvals?status=pending`, 'Approval', options);
  }
  /** Newest first. Pass the returned `next_cursor` as `cursor` for older events. */
  monitoringEvents(projectId: string, options: RequestOptions & MonitoringQuery = {}): Promise<Page<C.MonitoringEvent>> {
    const query = options;
    const params = new URLSearchParams();
    if (query.limit !== undefined) {
      if (!Number.isSafeInteger(query.limit) || query.limit < 1 || query.limit > 200) throw new ProtocolError('Invalid page size');
      params.set('limit', String(query.limit));
    }
    if (query.cursor) params.set('cursor', query.cursor);
    const qs = params.toString();
    return this.list(`/projects/${segment(projectId)}/events${qs ? `?${qs}` : ''}`, 'MonitoringEvent', options);
  }
  reassessments(projectId: string, options?: RequestOptions): Promise<Page<C.ReassessmentRequest>> {
    return this.list(`/projects/${segment(projectId)}/reassessments`, 'ReassessmentRequest', options);
  }
  /** Repositories the user can connect through the GitHub App, and the App's install link. */
  async githubRepositories(options?: RequestOptions): Promise<AccessibleRepositories> {
    const { items, install_url, live_checked } = await this.request('/github/repositories', 'AccessibleRepositoryList', options) as C.AccessibleRepositoryList;
    return { items, install_url, live_checked };
  }
  /** Whether a new push/PR on this repository would really be reviewed, with every reason it would not. */
  automationStatus(repoId: string, options?: RequestOptions): Promise<C.AutomationStatus> {
    return this.request(`/repositories/${segment(repoId)}/automation-status`, 'AutomationStatus', options) as Promise<C.AutomationStatus>;
  }
  /** Recent commits on a connected repository's default branch, read live from GitHub. */
  async repositoryCommits(repoId: string, options?: RequestOptions): Promise<RepositoryCommits> {
    const record = object(await this.request(`/repositories/${segment(repoId)}/commits`, RAW, options), 'commit list');
    if (!Array.isArray(record.items) || typeof record.available !== 'boolean' || !(record.reason === null || typeof record.reason === 'string') || record.next_cursor !== null) {
      throw new ProtocolError('Invalid commit list');
    }
    const items = record.items.map(raw => {
      const c = object(raw, 'commit');
      if (typeof c.sha !== 'string' || !/^[0-9a-f]{40}$/.test(c.sha) || typeof c.message !== 'string' || typeof c.author !== 'string'
        || !(c.committed_at === null || typeof c.committed_at === 'string')
        || !(c.html_url === null || (typeof c.html_url === 'string' && /^https:\/\//.test(c.html_url)))) {
        throw new ProtocolError('Invalid commit list');
      }
      return { sha: c.sha, message: c.message, author: c.author, committed_at: c.committed_at as string | null, html_url: c.html_url as string | null };
    });
    return { items, available: record.available, reason: record.reason as string | null };
  }
  /** A background job's state; `result` is returned as-is for the caller to validate. */
  async job(id: string, options?: RequestOptions): Promise<JobState> {
    const r = object(await this.request(`/jobs/${segment(id)}`, RAW, options), 'job');
    if (typeof r.id !== 'string' || typeof r.kind !== 'string' || typeof r.status !== 'string') throw new ProtocolError('Invalid job');
    const err = r.last_error === null || r.last_error === undefined ? null : object(r.last_error, 'job error');
    return { id: r.id, kind: r.kind, status: r.status, result: r.result ?? null, error: err && typeof err.message === 'string' ? err.message : null };
  }
  expectations(snapshotId: string, query: ExpectationQuery = {}, options?: RequestOptions): Promise<Page<C.BehavioralExpectation>> {
    const params = new URLSearchParams();
    if (query.subject !== undefined) params.set('subject', query.subject);
    if (query.limit !== undefined) {
      if (!Number.isSafeInteger(query.limit) || query.limit < 1 || query.limit > 500) throw new ProtocolError('Invalid page size');
      params.set('limit', String(query.limit));
    }
    if (query.cursor !== undefined) {
      if (!/^\d+$/.test(query.cursor)) throw new ProtocolError('Invalid expectation cursor');
      params.set('offset', query.cursor);
    }
    const qs = params.toString();
    return this.list(`/snapshots/${segment(snapshotId)}/expectations${qs ? `?${qs}` : ''}`, 'BehavioralExpectation', options);
  }
  /** Authenticated human intent decision; `expected_revision` gives optimistic concurrency (409 on a stale view). */
  decideExpectation(snapshotId: string, expectationId: string, body: C.ExpectationDecisionRequest, options?: RequestOptions): Promise<C.ExpectationDecision> {
    return this.request(`/snapshots/${segment(snapshotId)}/expectations/${segment(expectationId)}`, 'ExpectationDecision', options, body, undefined, undefined, false, 'PATCH') as Promise<C.ExpectationDecision>;
  }
  expectationDecisions(snapshotId: string, expectationId: string, options?: RequestOptions): Promise<Page<C.ExpectationDecision>> {
    return this.list(`/snapshots/${segment(snapshotId)}/expectations/${segment(expectationId)}/decisions`, 'ExpectationDecision', options);
  }
  /** Owner-only. Settings are replaced as a whole object, never merged field-by-field. */
  updateProject(id: string, body: C.ProjectUpdate, options?: RequestOptions): Promise<C.Project> {
    return this.request(`/projects/${segment(id)}`, 'Project', options, body, undefined, undefined, false, 'PATCH') as Promise<C.Project>;
  }
  /** Bounded text artifact (diffs, logs). The SHA-256 header is verified against the bytes. */
  async artifactText(id: string, options: RequestOptions & { maxBytes?: number } = {}): Promise<ArtifactText> {
    const response = await this.fetch(`${this.baseUrl}/artifacts/${segment(id)}`, {
      method: 'GET', credentials: 'include', headers: { Accept: '*/*' },
      ...(options.signal ? { signal: options.signal } : {}),
    });
    if (response.status === 401) this.clearSession();
    if (!response.ok) throw new ApiError(response.status, decode<C.ErrorResponse>('ErrorResponse', await readJson(response)).error);
    const bytes = await readBytes(response, options.maxBytes ?? 2 * 1024 * 1024);
    const declared = response.headers.get('x-artifact-sha256')?.toLowerCase() ?? null;
    const actual = await sha256Hex(bytes);
    if (declared !== null && declared !== actual) throw new ProtocolError('Artifact hash mismatch');
    let text: string;
    try { text = new TextDecoder('utf-8', { fatal: true }).decode(bytes); }
    catch { throw new ProtocolError('Artifact is not UTF-8 text'); }
    return { id, text, sha256: actual, hashVerified: declared !== null, mediaType: response.headers.get('content-type') ?? 'application/octet-stream' };
  }
}

export interface ExpectationQuery { subject?: string; limit?: number; cursor?: string }
export interface MonitoringQuery { limit?: number; cursor?: string }
export interface SnapshotQuery { status?: C.SnapshotStatus; limit?: number; cursor?: string }
export interface CancelResult { assessment_id: string; cancelled: boolean; cancel_requested: true }
/** A repository the signed-in user can connect through the GitHub App (captured at sign-in). */
/** A repository the signed-in user can connect through the GitHub App (shared contract). */
export type AccessibleRepository = C.AccessibleRepository;
export interface JobState { id: string; kind: string; status: string; result: unknown; error: string | null }
export type AccessibleRepositories = Omit<C.AccessibleRepositoryList, 'next_cursor'>;
export interface RepositoryCommit { sha: string; message: string; author: string; committed_at: string | null; html_url: string | null }
export interface RepositoryCommits { items: RepositoryCommit[]; available: boolean; reason: string | null }
export interface ArtifactText { id: string; text: string; sha256: string; hashVerified: boolean; mediaType: string }
export type FindingRecord =
  | { type: 'hypothesis'; record: C.Hypothesis }
  | { type: 'validation_result'; record: C.ValidationResult }
  | { type: 'attack_path'; record: C.AttackPath }
  | { type: 'root_cause'; record: C.RootCause }
  | { type: 'remediation_plan'; record: C.RemediationPlan }
  | { type: 'hardening'; record: C.HardeningRecommendation };
export interface FindingDetail { finding: C.Finding; records: FindingRecord[] }
export interface LiveTableResult {
  table: string; stranger_rows: number | null; stranger_sample: Array<Record<string, string>>; stranger_columns: string[];
  stranger_write: string; user_other_rows: number | null; user_write_other: string; note: string;
}
export interface LiveBucketResult { bucket: string; stranger_listed: number | null; public: boolean | null }
export interface LiveReport { site: string; supabase_url: string; key_role: string; headline: string; tables: LiveTableResult[]; buckets: LiveBucketResult[] }
export interface LiveCheckRun {
  id: string; state: 'queued' | 'running' | 'completed' | 'failed'; origin: string; try_writes: boolean;
  with_test_account: boolean; report: LiveReport | null; error: string | null; created_at: string; finished_at: string | null;
}
export interface LiveSite { site_url: string; origin: string; token: string | null; verified: boolean; verified_at: string | null; test_email: string | null }
export interface LiveFixLink { subject: string; finding_id: string; title: string }
export type LiveCheckState =
  | { enabled: false }
  | { enabled: true; verify_path: string; site: LiveSite | null; checks: LiveCheckRun[]; fixes: LiveFixLink[]; can_store_test_password: boolean };
export type FixState = 'queued' | 'drafting' | 'proving' | 'opening_pr' | 'pr_opened' | 'drafted' | 'proven' | 'failed';
export interface FixRequest {
  id: string; state: FixState; message: string | null;
  proof: { proven: boolean; before: Record<string, unknown>; after: Record<string, unknown>; problems: string[] } | null;
  files: Record<string, string> | null; branch: string | null; pr_url: string | null; created_at: string; updated_at: string;
}
export interface Problem {
  key: string; finding_id: string; repo_id: string; title: string; kind: string | null; severity: string | null;
  what: string; why: string; state: 'open' | 'fixed'; fixed_in: { assessment_id: string; commit_sha: string } | null;
  fixable: boolean; fix: FixRequest | null;
}
export interface ProblemList { items: Problem[]; open: number; fixed: number }
export type ReportLinkState = 'active' | 'revoked' | 'expired';
export interface ReportLink { id: string; state: ReportLinkState; created_at: string; expires_at: string; revoked_at: string | null }
export interface ReportLinkCreated extends ReportLink { token: string }
export interface PublicReportProblem { title: string; why: string; state: 'open' | 'fixed' }
export interface PublicReport {
  project_name: string; repositories: string[]; last_checked_at: string | null;
  open: number; fixed: number; problems: PublicReportProblem[];
}
const isIso = (v: unknown): v is string => typeof v === 'string' && !Number.isNaN(Date.parse(v));
function reportLink(value: unknown): ReportLink {
  const r = object(value, 'report link');
  if (typeof r.id !== 'string' || !['active', 'revoked', 'expired'].includes(r.state as string)
    || !isIso(r.created_at) || !isIso(r.expires_at) || !(r.revoked_at === null || isIso(r.revoked_at))) {
    throw new ProtocolError('Invalid report link');
  }
  return { id: r.id, state: r.state as ReportLinkState, created_at: r.created_at, expires_at: r.expires_at, revoked_at: r.revoked_at };
}
const REPORT_KEYS = ['project_name', 'repositories', 'last_checked_at', 'open', 'fixed', 'problems'];
const count = (v: unknown): v is number => typeof v === 'number' && Number.isInteger(v) && v >= 0;
/** Exactly the public allowlist: an extra key (evidence, a path, an id) fails the whole report. */
export function publicReport(value: unknown): PublicReport {
  const r = object(value, 'report');
  const keys = Object.keys(r);
  if (keys.length !== REPORT_KEYS.length || !REPORT_KEYS.every(k => k in r)) throw new ProtocolError('Invalid report');
  if (typeof r.project_name !== 'string' || !Array.isArray(r.repositories) || !r.repositories.every(n => typeof n === 'string')
    || !(r.last_checked_at === null || isIso(r.last_checked_at)) || !count(r.open) || !count(r.fixed) || !Array.isArray(r.problems)) {
    throw new ProtocolError('Invalid report');
  }
  const problems = r.problems.map(p => {
    const item = object(p, 'report problem');
    if (Object.keys(item).length !== 3 || typeof item.title !== 'string' || typeof item.why !== 'string'
      || (item.state !== 'open' && item.state !== 'fixed')) throw new ProtocolError('Invalid report problem');
    return { title: item.title, why: item.why, state: item.state } as PublicReportProblem;
  });
  if (problems.filter(p => p.state === 'open').length !== r.open || problems.filter(p => p.state === 'fixed').length !== r.fixed) {
    throw new ProtocolError('Report counts do not match its problems');
  }
  return { project_name: r.project_name, repositories: r.repositories as string[], last_checked_at: r.last_checked_at, open: r.open, fixed: r.fixed, problems };
}
function fixRequest(value: unknown): FixRequest {
  const r = object(value, 'fix request');
  if (typeof r.id !== 'string' || typeof r.state !== 'string') throw new ProtocolError('Invalid fix request');
  return r as unknown as FixRequest;
}
function problem(value: unknown): Problem {
  const r = object(value, 'problem');
  if (typeof r.key !== 'string' || typeof r.finding_id !== 'string' || typeof r.what !== 'string'
    || (r.state !== 'open' && r.state !== 'fixed') || typeof r.fixable !== 'boolean') throw new ProtocolError('Invalid problem');
  return { ...(r as unknown as Problem), fix: r.fix === null || r.fix === undefined ? null : fixRequest(r.fix) };
}
// Mirrors backend host._RECORD_TYPES; an unknown type is rejected rather than rendered unvalidated.
const RECORD_SCHEMAS = {
  hypothesis: 'Hypothesis', validation_result: 'ValidationResult', attack_path: 'AttackPath',
  root_cause: 'RootCause', remediation_plan: 'RemediationPlan', hardening: 'HardeningRecommendation',
} as const satisfies Record<FindingRecord['type'], Parameters<typeof decode>[0]>;
function liveState(value: unknown): LiveCheckState {
  const r = object(value, 'live check state');
  if (r.enabled === false) return { enabled: false };
  if (r.enabled !== true || !Array.isArray(r.checks) || !Array.isArray(r.fixes) || typeof r.can_store_test_password !== 'boolean'
    || !(r.site === null || (typeof r.site === 'object' && typeof (r.site as Record<string, unknown>).origin === 'string'))) {
    throw new ProtocolError('Invalid live check state');
  }
  return r as unknown as LiveCheckState;
}
// Sentinel: return the bounded JSON body for an endpoint whose envelope is not a shared DTO.
const RAW = '__raw__' as const;
function object(value: unknown, what: string): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new ProtocolError(`Invalid ${what}`);
  return value as Record<string, unknown>;
}

async function readBytes(response: Response, maxBytes: number): Promise<Uint8Array> {
  const reader = response.body?.getReader();
  if (!reader) return new Uint8Array();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maxBytes) throw new ProtocolError('Artifact exceeds size limit');
      chunks.push(value);
    }
  } catch (error) {
    await reader.cancel().catch(() => undefined);
    throw error;
  } finally { reader.releaseLock(); }
  const out = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) { out.set(chunk, offset); offset += chunk.byteLength; }
  return out;
}

async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest('SHA-256', bytes as BufferSource);
  return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
}

// Bounded reads prevent an error page or malicious stream from exhausting memory.
export async function readJson(response: Response, maxBytes = 8 * 1024 * 1024): Promise<unknown> {
  if (!response.headers.get('content-type')?.toLowerCase().includes('application/json')) {
    await response.body?.cancel();
    throw new ProtocolError('Expected a JSON response');
  }
  const reader = response.body?.getReader();
  if (!reader) throw new ProtocolError('Missing response body');
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let size = 0;
  let text = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maxBytes) throw new ProtocolError('JSON response exceeds size limit');
      text += decoder.decode(value, { stream: true });
    }
    text += decoder.decode();
    return JSON.parse(text) as unknown;
  } catch (error) {
    await reader.cancel().catch(() => undefined);
    if (error instanceof ProtocolError || (error instanceof Error && error.name === 'AbortError')) throw error;
    throw new ProtocolError('Invalid JSON response');
  } finally { reader.releaseLock(); }
}

/** ``state``: ``inactive`` = no owner authorization recorded; ``revoked`` = the authorizer is no longer an owner. */
export interface DeliveryAuthority {
  configured_mode: C.DeliveryMode;
  effective_mode: C.DeliveryMode;
  state: 'manual' | 'inactive' | 'active' | 'revoked';
  authorized_by: string | null;
  direct_commits_allowed: boolean;
}
