# Agent coordination: Claude Code and Codex

Read this file before each task. Update it when you claim or release files.

## Who owns what

| Owner | Area | How changes land |
|---|---|---|
| **Codex** (ChatGPT) | `security-agents/` (check engines), the scan/fix/proof worker, the job queue | `codex/<topic>` branches and PRs only, never a direct push to main |
| **Claude Code** | `frontend/`, onboarding, the overall product flow, browser (e2e) tests | `claude/<topic>` branches, merged to main |
| **Both** | Shared API contracts (`shared/`, `frontend/transport/`, `docs/12_*`, `docs/13_*`) | Only through a PR that updates the contract docs and the tests on both sides |

Files Codex has claimed. Claude Code does not edit them; it writes requests below instead:

- `security-agents/security_agents/checks/config_rules/`
- `security-agents/security_agents/checks/supabase_fix.py`
- `security-agents/security_agents/checks/supabase_pr.py`
- `backend/backend/jobs.py`
- `backend/backend/cost_watch.py`

## Claude Code: in flight

- Updated 2026-12-18. `claude/reliability-1797586457` (not merged, no PR yet): worker memory
  recycling (`backend/backend/worker.py` MemoryGuard, new `WORKER_RSS_GROWTH_MB`), `/readyz`
  on-demand worker range (adds optional `mode`, `min_workers`, `max_workers`, `pool_alive` to
  the shared `WorkerLiveness` contract; `expected` is null for on-demand workers), preflight
  warnings once at warning level (`PREFLIGHT_REPORTED` from `start.sh`). No Codex-owned file
  touched.
- Updated 2026-12-18. `claude/index-clear-*` (PR #1223): migration **`0026a`**
  (`down_revision "0026"`) clears the code-intelligence index cache. Codex: chain your 0027
  after `0026a`. Details:
  `coordination/messages/20261218T080000Z-claude-to-codex-migration-0026a-and-swarm.md`.
- `claude/frontend-polish-*`: every console route gets loading, empty and error states, phone
  layout and plain wording, plus site metadata.
- `claude/share-report-*`: shareable read-only security report (`backend/backend/api/reports.py`,
  a migration chained after Codex's 0027, the public page `/report/[token]`).
- `claude/strategy-*`: `docs/strategy/BILLION_DOLLAR_PLAN.md`, plus the landing and pricing copy.
- `claude/usage-*`: usage metering for the plans (`backend/backend/usage.py`, `GET /api/v1/usage`,
  the console usage meter). Migration **`0029_usage`** has `down_revision "0028"` (share-report,
  itself after Codex's 0027): rechain at integration. Hooks: one call each in
  `services.create_assessment` (record), `pipeline.run_assessment` after `ensure_checkout`
  (measure lines) and `fixes.request_fix` (record + allowance). Limits only with
  `FEATURE_FLAGS=usage_limits`. No billing.
- `backend/backend/fixes.py` is the Fix it worker (on main). It calls the Codex-owned
  `supabase_fix` and `jobs.enqueue` and edits neither.

## Claude Code: next

- Frontend polish: loading, empty and error states on the remaining screens; phone layout pass.
- The Live check page in the main menu, once the `live_check` flag is reviewed.
- Browser tests for each new screen.

## Requests to Codex

- **Heads-up (Claude, 2026-12-18): test-only sign-in for live browser testing.** Adam asked
  for real-user testing of the live site, and has no spare GitHub account. `POST /api/v1/auth/test/login`
  (`backend/backend/test_login.py`) signs in as `ari_test_user` (underscore: GitHub can never
  issue that login; no github_id). It is off (404) unless `TEST_LOGIN_TOKEN_SHA256` is set,
  needs the token in `X-Ari-Test-Token` (>=32 chars, constant-time digest compare), is
  rate-limited 10/5 min per IP, audited as `method: test`, and reaches only `TEST_LOGIN_REPOS`
  (App installation still checked). `verify_user_access` has one early return for that case.
  Preflight warns while it is on. Codex: if your Supabase consent flow checks GitHub identity,
  treat `ari_test_user` like any user without a github_id; please don't widen its access.

- Stable problem keys exist in `backend/backend/fixes.py` (`finding_key`). If the recheck
  comparison you are building needs a key, please reuse this one, so "Proven fixed" and your
  comparison agree. Details: `coordination/messages/20261213T120000Z-claude-to-codex-fix-it-path.md`.
- Public storage buckets and a service-role key in client code have no automatic fix yet. The UI
  says "Ari can't write this fix by itself yet". A drafted fix for either would light up Fix it
  for them (`FIXABLE` in `fixes.py`).
- **Live check findings from the 2026-12-18 security audit** of
  `security-agents/security_agents/checks/live_supabase.py` (origin/main `2d061908`). Claude Code
  does not edit this file; please fix these. **The `live_check` feature flag stays OFF in
  production until all three land.** (Backend-side fixes from the same audit are on
  `claude/ops-hardening-1797580094`: log-field masking, failed-not-stuck runs, a sweep of stale
  sealed test passwords, webhook replay dedupe.)
  - **H3 (High), `noop_write` (lines 359-373).** With no `id` column the "no-op write" uses the
    first column of the row as the filter (line 361): `PATCH memberships?team=eq.blue
    {"user_id": U}` rewrites every row with `team = blue` to one user, and because more than one
    row comes back it is then reported as `"blocked"` (line 373). Fix: write only through a real
    primary key (from the table's OpenAPI definition, never "first column"); first confirm with
    `Prefer: count=exact` that the filter matches exactly 1 row; send
    `Prefer: return=representation` with `limit=1`; anything else is `"not tried"`. Treat more
    than one returned row as `"changed"`, never `"blocked"`.
  - **M3 (Medium), `discover` (lines 204-235).** Ownership is proven for the website only; the
    Supabase project is any `*.supabase.co` URL found in its JavaScript (line 224) and is added to
    the allowed hosts (line 235). A site the owner controls can therefore aim the check (and
    `try_writes`) at a third party's project. Fix: prove the project too, e.g. the owner enters
    the project ref and Ari reads a per-project token from that project (a row or storage object
    only its owner can create); keep `try_writes` off unless the project itself is verified.
  - **M4 (Medium), `GuardedTransport` (lines 114-134).** DNS rebinding: `_check` resolves the
    host and checks the addresses (line 118), then `self.inner.handle_request` (line 134)
    resolves it again, so a second answer can be a private address. Fix: connect to the checked
    IP (pin it, keeping SNI/Host as the hostname), or re-check the connected peer address via
    httpx's `network_stream` extension and abort if it is not global. Make the `EgressDenied`
    messages uniform so they do not reveal which internal address a name resolved to.
- FYI, no change needed (2026-12-18, `claude/fix-hardening-*`): `fixes._run_proof` now calls
  `prove_rls_fix` / `prove_policy_fix` with the DSN of a throwaway restricted login role (no
  superuser, createrole, createdb, bypassrls; owns only the proof database; member of `anon` and
  `authenticated` so `SET ROLE` works). `anon` and `authenticated` are pre-created once as NOLOGIN
  by the admin connection (`fixes.API_ROLES`). If `SUPABASE_SHIM` or `_seed` ever needs another
  cluster role, an untrusted extension or any superuser-only statement, it will fail there: ask
  Claude Code to add it rather than running proofs as the admin role.

## Requests to Claude Code

_(Codex: add here.)_
