# 13 — Backend API design

Status: **specified**. Directory: `backend/`. Base path `/api/v1`.
Models from [12](12_DATA_MODELS_AND_CONTRACTS.md). The OpenAPI document generated
by FastAPI is the source for frontend client generation.

## Conventions

- JSON only; `snake_case` fields; IDs per [12](12_DATA_MODELS_AND_CONTRACTS.md).
- Auth: session cookie (HttpOnly, Secure, SameSite=Lax) after GitHub OAuth;
  CSRF token header `X-CSRF-Token` on state-changing requests.
- Pagination: cursor-based `?limit=50&cursor=…` → `{items, next_cursor}`.
- Errors: `{"error": {"code": "SCOPE_DENIED", "message": "…", "details": {…}, "request_id": "…"}}`
  with HTTP status 400/401/403/404/409/422/429/500.
- Idempotency: `Idempotency-Key` header on POSTs that start work. Assessment
  creation binds the cached request to the project URL and payload, serializes
  overlapping same-user/key starts in PostgreSQL, and returns the same assessment
  and job IDs. Reusing a key for a different project/payload returns 409. Failed
  transactions do not reserve a key.
- Every state-changing endpoint writes an `AuditEvent`.
- Authorization: every resource is resolved through `org_id` membership; no
  endpoint takes `org_id` from the client without checking membership.

## Endpoints

### Auth & session
| Method | Path | Purpose |
|---|---|---|
| GET | `/auth/github/login` | Start OAuth |
| GET | `/auth/github/callback` | Complete OAuth, set session |
| POST | `/auth/logout` | End session |
| GET | `/me` | Current user + memberships |

### Projects & repositories
| Method | Path | Purpose |
|---|---|---|
| GET/POST | `/projects` | List / create |
| GET/PATCH | `/projects/{project_id}` | Read / update settings |
| GET/POST | `/projects/{project_id}/repositories` | List / connect (GitHub App installation) |
| POST | `/repositories/{repo_id}/snapshots` | Request indexing at `commit_sha` |
| GET | `/repositories/{repo_id}/snapshots?status=&limit=&cursor=` | List, newest first (`status=ready` for usable indexes) |
| GET | `/snapshots/{snapshot_id}` | Status and stats |
| GET | `/github/repositories` | Repos the caller can reach through App installations |
| GET | `/repositories/{repo_id}/commits` | Recent commits, read live via the installation token |
| GET | `/github/commit?repo=owner/name&sha=` | One commit + per-file diff via the requester's installation (used by live analysis) |

### Intelligence (read)
| Method | Path | Purpose |
|---|---|---|
| GET | `/snapshots/{id}/entry-points` | Attack surface |
| GET | `/snapshots/{id}/symbols?query=` | Search |
| GET | `/snapshots/{id}/expectations` | List |
| PATCH | `/expectations/{exp_id}` | Confirm / edit / reject (writes `human_input` evidence) |

### Scope & approvals
| Method | Path | Purpose |
|---|---|---|
| GET/POST | `/projects/{id}/scopes` | List / request scope |
| POST | `/scopes/{scope_id}/approve` | Approve (approver ≠ requester rule) |
| POST | `/scopes/{scope_id}/revoke` | Revoke; running assessments stop |
| GET | `/projects/{id}/approvals?status=pending` | Inbox |
| POST | `/approvals/{apv_id}/decision` | Approve/decline remediation or PR |

### Assessments
| Method | Path | Purpose |
|---|---|---|
| POST | `/projects/{id}/assessments` | Start `{snapshot_id or commit_sha, scope_id, budget?}` |
| GET | `/assessments/{asm_id}` | State, usage, summary |
| GET | `/assessments/{asm_id}/events` | **SSE** progress stream |
| GET | `/assessments/{asm_id}/events/log?after=&limit=` | Durable JSON event log, oldest first; `next_cursor` = last `seq` when more exist (pass as `after`), `null` at the end |
| POST | `/assessments/{asm_id}/cancel` | Cancel |
| GET | `/assessments/{asm_id}/runs` | AgentRuns (no raw prompts by default) |
| GET | `/assessments/{asm_id}/report` | Final report JSON (Markdown export later) |
| GET | `/assessments/{asm_id}/rules-of-engagement` | RoE issued at SCOPE_CHECK (NIST SP 800-115 App. B alignment); digest re-checked; 404 when none |

### Findings & remediation
| Method | Path | Purpose |
|---|---|---|
| GET | `/projects/{id}/findings?status=&kind=&repo_id=&dedupe=` | List. `dedupe=true` returns an unproven suspicion only from the newest review that raised it (same kind and CWE + first cited file, else same title); proven, fixed and closed findings are never collapsed |
| GET | `/findings/{fnd_id}` | Detail incl. evidence chain |
| GET | `/findings/{fnd_id}/patches` | PatchCandidates + VerificationResults |
| GET | `/artifacts/{artifact_id}` | Download diff/log (authz-checked, redacted) |
| POST | `/patches/{pat_id}/pull-request` | Open PR (requires approved `pr` approval) |
| POST | `/findings/{fnd_id}/accept-risk` | Mark accepted risk with reason |

### Monitoring & RL
| Method | Path | Purpose |
|---|---|---|
| POST | `/webhooks/github` | GitHub App webhook (signature-verified, no session) |
| POST | `/ingest/runtime/{project_id}` | Runtime events (ingest token) |
| GET | `/projects/{id}/events?limit=&cursor=` | Monitoring feed, newest first; `next_cursor` when older events exist |
| GET | `/projects/{id}/defense-recommendations?limit=&cursor=` | RL recommendations (labeled), newest first; `next_cursor` when older exist |
| POST | `/projects/{id}/applications` | Register a sandbox or owned-test staging app (owner; shadow mode; optional `rl_gated_pilot`) |
| GET | `/projects/{id}/applications` | Connected staging apps (no secrets) |
| POST | `/applications/{id}/enable-rl-gated-pilot` | Server-enforced shadow-only; 409 if leftover controls remain |
| GET | `/projects/{id}/rl-readiness` | Backend RL-gated assessment (A–J). `ready` is not a frontend flag |
| POST | `/applications/{id}/ingest-tokens` | Mint an ingest token bound to that app (shown once) |
| GET | `/projects/{id}/ingest-tokens` | Ingest-token metadata (owner; secret never returned) |
| GET | `/projects/{id}/defense-health` | Recorded worker/ingest timestamps; `status` always `unknown` |
| GET | `/projects/{id}/defense-graph` | Recorded apps and ingest routes; missing checks stay unknown |
| POST | `/defense-recommendations/{id}/reviews` | Analyst accept/reject/needs-investigation (does not execute) |
| GET | `/defense-recommendations/{id}/reviews` | Review history for one stored recommendation |
| GET | `/lab/simulation` | Defense Lab simulation status: scenarios, policy kinds, pinned checkpoint; `available=false` with a reason when the engine or checkpoint is missing |
| POST | `/lab/simulation/episodes` | Run one simulated `DefenseSimEnv` episode (`scenario`, `policy`, `episode_seed`); returns every step's observation, mask, Q-values, action and reward. Simulation only, stateless, 120/hour per user; 503 when unavailable |
| GET | `/projects/{id}/defense-reviews` | Review history for the project |

### Ops
| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | Liveness (`git_sha`, `schema_version`) |
| GET | `/readyz` | Readiness: db/queue/worker-heartbeats + per-capability assessment readiness (`capabilities_ready`, 503 on `not_ready`/`degraded`) |
| GET | `/diagnostics` | `/readyz` + verified GitHub App call, sandbox SDK/daemon detail, migration head vs `alembic_version`, queue counts, worker rows |
| GET | `/audit?project_id=&limit=&cursor=` | Audit log (owners), newest first; `next_cursor` = last `seq` when older exist; chain verification covers the whole org |

## SSE event shape
```
event: assessment.progress
data: {"assessment_id":"asm_…","state":"VALIDATION","step":"probe","finding_id":"fnd_…",
       "message":"Validating hypothesis 2/5","at":"…"}
```
Event types: `assessment.state_changed`, `assessment.progress`, `finding.updated`,
`approval.requested`, `assessment.completed`, `assessment.failed`.

## Rate limits (MVP)
Per user: authenticated mutations are limited to 60 req/min; GET and HEAD reads use
a separate limit of 600 req/min. Manual and automatic starts share one project pool
of 10 assessments per rolling hour and 50 per rolling day; every start counts every
recent assessment, whatever its trigger. The global daily spend cap is
$50 across all projects and triggers. Manual starts blocked by a quota return 429
`RATE_LIMITED` with a reset time. Automatic starts blocked by a quota are recorded
as skipped and are not queued or retried. Webhooks are limited to 100/min per
installation. API and webhook limiters are in-process (no Redis) for MVP.

## Not in the API by design
- No endpoint executes arbitrary commands or accepts code to run.
- No endpoint adds a scope target that is not a sandbox build (MVP).
- No endpoint merges or deploys.
- No endpoint applies, isolates, rate-limits, or blocks a customer system. Analyst `accept` of a recommendation is a recorded opinion.

### Assessment worker activity

`GET /api/v1/assessments/{assessment_id}/activity` requires the same viewer access as assessment detail and returns `ReviewActivity`. The phase is the last saved pipeline step. A worker holding an unexpired lease (`leased`) does not prove step completion. An expired lease (`stale`) may be recovered. A missing job or inconsistent state is `unconfirmed`. Queued, waiting, approval, cancellation, timeout, recovery and terminal outcomes are separate. Clients must treat failed refreshes as unknown. No worker identifiers or job payloads are exposed.

Overview counts all recorded review attempts but only distinct SHAs with a completed assessment as checked commits. Counts cover the loaded page. Automatic review readiness describes configuration for eligible changes, independent of permission to read a commit on demand.

### Repository evidence and manual candidates

The problems list and individual problem response add evidence and authorization fields per item. `evidence_state` is `confirmed`, `unproven`, `refuted` or `closed`. `can_request` is the current viewer's permission for the individual candidate action. An older server without these fields cannot authorize the button. The server rechecks the decision on POST and during processing.
Both responses include `draft_only`. True means the server has no proof database configured. False permits a test attempt but does not guarantee a passing proof or delivery. This flag never grants permission. Older responses omit it.

On list items, `incomplete_review` indicates an incomplete latest review. `previous_observation` identifies evidence carried over from an earlier assessment. A failed AI reviewer can leave independent static hypotheses available for sandbox testing. Missing results in an incomplete review never establish resolution or authorize a request against an older observation.

The list groups by repository, title and first evidence symbol. The newest eligible disposition wins, including a refutation. Manual reviews are commit-specific. Monitored reviews must link to the matching repository, SHA and default branch, excluding pull requests. An incomplete latest review does not clear older findings. The legacy `open` count includes suspicions. Legacy `fixed` means absence in a later review, never proof of remediation or deployment. The Activity and Problems tabs group loaded finding records by evidence tab and title after API deduplication. A repeat is a record, not necessarily another commit.

For supported security findings a project owner can request an isolated candidate test. An untested hypothesis may initiate this test. A refutation, inconclusive result, or a validated status without confirmation cannot. The original sandbox scope and approval must remain valid. Recommendation-only, disconnect, or lost owner authority block the request. Without an isolated proof database a draft may be available but no PR is opened. A PR requires reproduction, passing candidate tests, a connected installation and a matching default tip. This explicit action never commits directly. Automated assessment delivery separately uses the effective mode from the delivery-authority endpoint.

For a supported candidate, the problems list and individual problem include an optional nullable `request_blocker` from the same authorization check used at submission. Values are `recommendations_only`, `owner_required`, `scope_inactive` (includes disconnected or missing approval), `sandbox_required`, `approver_changed`, or `remediation_unapproved`. A missing or null reason never grants permission. Require explicit `can_request` and recheck on the server.

For the dashboard view (`GET /projects/{project_id}/findings?dedupe=true`), status is an evidence summary. A refuting test wins over an open label. Validation, diagnosis and proposal or rejection count as confirmed only with a matching confirmed validation. Other uncertain open results display as inconclusive. The newest validation is ordered by creation time then ID. The raw list and audit history retain the recorded lifecycle.
### Supabase consent from the same-origin connection page

An owner posts to `/api/v1/projects/{project_id}/supabase` with a `project_ref` containing either an explicit 20-character project ref or the literal `choose-on-supabase`. The latter is a pending selection marker, never an active grant. The authorization URL omits the project hint in this mode. The callback accepts only a single validated project in the token response and verifies that project through the Management API. Explicit pins and refreshes must match the bound project. Never accept a callback query parameter as the project identity. The response and disconnect protocol are unchanged.

### Owner project connections

GET `/api/v1/projects/{project_id}/connections` returns a private owner page served through the same-origin proxy. POST on that page plus `/{provider}` uses session CSRF and an action (start, select, check, disconnect). Each update after start requires the currently displayed generation. The callback is GET `/api/v1/connections/{provider}/callback`. The API binds one-time state to the initiating owner, browser session and provider. Recheck access with the provider before binding a selected ID. A stale generation cannot restore a removed grant.

Use migration 0028. Set FRONTEND_ORIGIN to the public HTTPS console origin. Register the exact callback on that origin for each enabled provider. CONNECTOR_CLIENT_IDS and CONNECTOR_CLIENT_SECRETS are separate JSON maps keyed by firebase, railway or neon. Use sealed deployment variables for secrets and a dedicated Fernet CONNECTOR_GRANT_KEY. Do not commit or paste credentials into issues. Missing configuration disables the corresponding button. Firebase requires Google OAuth with firebase.readonly, Railway requires project:viewer, Neon requires urn:neoncloud:projects:read. Enable providers individually after testing consent on a disposable account.

Only project names and IDs are shown, capped to one response page. The application does not request database passwords, retrieve service variables or send these results to models. Bearer access expires after at most one hour in Ari. There is no background refresh. Encrypted expired records remain until disconnect, replacement or project deletion. Disconnect deletes local state, and the provider grant can be revoked separately. This verifies management API access only. Database security and current exposure cannot be inferred from a successful connection.
