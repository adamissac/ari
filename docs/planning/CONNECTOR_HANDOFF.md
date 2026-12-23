# Connector handoff for the Ari pilot

[Founder requirements and research](https://github.com/adamissac/ari/blob/3adfb574606b3735fd3db573761671a61971135b/docs/planning/CONNECTOR_RESEARCH.md) · [Pilot checklist](https://github.com/adamissac/ari/issues/1301)

## What the first implementation covers

From Live check, choose Check Supabase access → Manage Supabase connection → Continue to Supabase. Choose exactly one project on Supabase. Owners can optionally pin a project ID before consent. A GitHub connection alone covers repository code. The Supabase watch reads storage bucket metadata and security advisors. It does not query customer rows or prove a leak. Monitoring permission never grants permission to change production data.

Test with disposable projects before launch. Confirm Supabase actually presents a per-project chooser without a hint, returns one project reference with the expected read scopes, and preserves the binding through refresh. Reject organization-wide access. Verify cancellation, a failed check, disconnect and provider revocation separately. Local fixtures cannot establish provider behavior. Keep access and refresh tokens out of logs, models, issue comments and screenshots.

## Next implementation order

1. Give the console one Connections entry with provider, resource, environment, last successful check and any newer failure. Link directly to the owner page. Let users skip a database. Avoid editing Claude’s auth or transport paths. Coordinate with #1302 and #1303 before integrating the dashboard.
2. Firebase — register Google OAuth, verify read-only permissions, let the owner choose a project, resolve deployed rules and test synthetic identities in the emulator. Keep deployed metadata distinct from emulator evidence.
3. Railway — request only selected service metadata. Hosting consent cannot authorize database queries. Never fetch environment variables for credentials. Evaluate private, customer-controlled read-only metadata collection for PostgreSQL and Neon separately.
4. Show what was checked, what was proven, what shipped, and the next action. No green result while loading or after a failed refresh. Require owner opt-in and passing tests for automated code delivery. Never call a draft fixed. Confirm changes after deployment. Audit model inputs for each connector before enabling it.

## Connections API (2026-12-23, Claude)

Checked on 2026-12-23: no Firebase, Railway or Neon connector code and no Connections screen existed on any recent remote branch, although an earlier session reported them as built. They are built on `claude/nice-goldberg-h2r4p9`, together with #1302, #1303, #1313 and #1315.

Contract: `shared/shared/connections.py`. All routes are under `/api/v1`. Every write is owner-only with CSRF.

| Route | Returns |
|---|---|
| `GET /projects/{id}/connections` | `ConnectionList`, always all five providers |
| `POST /projects/{id}/connections/{provider}/start` | `ConnectionStart`; the browser goes to `authorize_url` |
| `GET /connections/{provider}/callback` | 303 to `{web}/projects/{id}/connections?provider=…&result=choose\|connected\|cancelled\|failed` |
| `GET /projects/{id}/connections/{provider}/resources` | `ConnectionResourceList`, while `choosing` |
| `POST /projects/{id}/connections/{provider}/select` | `Connection`, after the provider confirms the resource |
| `POST /projects/{id}/connections/{provider}/check` | 202 `Connection` with `check_state: running` |
| `DELETE /projects/{id}/connections/{provider}` | 204; deletes the stored credential |

GitHub appears in the list but is managed on the existing connect and settings pages. Supabase keeps its existing consent and callback; the generic routes wrap it.
