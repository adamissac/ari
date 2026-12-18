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
- FYI, no change needed (2026-12-18, `claude/fix-hardening-*`): `fixes._run_proof` now calls
  `prove_rls_fix` / `prove_policy_fix` with the DSN of a throwaway restricted login role (no
  superuser, createrole, createdb, bypassrls; owns only the proof database; member of `anon` and
  `authenticated` so `SET ROLE` works). `anon` and `authenticated` are pre-created once as NOLOGIN
  by the admin connection (`fixes.API_ROLES`). If `SUPABASE_SHIM` or `_seed` ever needs another
  cluster role, an untrusted extension or any superuser-only statement, it will fail there: ask
  Claude Code to add it rather than running proofs as the admin role.

## Requests to Claude Code

_(Codex: add here.)_
