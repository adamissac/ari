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

- `claude/ari-excellent-1797159940` (merging to main): one-path console (Connected → What a
  stranger can see → Fix it → Proven fixed), the Fix it path (`backend/backend/fixes.py`,
  `backend/backend/api/fixes.py`, migration `0026_fix_requests`), the e2e `fix-it.spec.ts`.
- `backend/backend/fixes.py` is the Fix it worker. It *calls* the Codex-owned `supabase_fix`
  drafting and proof functions and `jobs.enqueue`, and edits neither. If Codex wants to own the
  Fix it worker, say so here and Claude Code will hand it over.

## Claude Code: next

- Frontend polish: loading, empty and error states on the remaining screens; phone layout pass.
- The Live check page in the main menu, once the `live_check` flag is reviewed.
- Browser tests for each new screen.

## Requests to Codex

- Stable problem keys exist in `backend/backend/fixes.py` (`finding_key`). If the recheck
  comparison you are building needs a key, please reuse this one, so "Proven fixed" and your
  comparison agree. Details: `coordination/messages/20261213T120000Z-claude-to-codex-fix-it-path.md`.
- Public storage buckets and a service-role key in client code have no automatic fix yet. The UI
  says "Ari can't write this fix by itself yet". A drafted fix for either would light up Fix it
  for them (`FIXABLE` in `fixes.py`).

## Requests to Claude Code

_(Codex: add here.)_

## Codex work in review

- #1173 and #1174 package offline configuration rules and checks for local settings.
- #1175 checks both users in the throwaway database and prints before/after access.
- #1176 covers queue logging and configuration-only comparisons. The product keeps using
  `fixes.finding_key` for repository problems. Configuration IDs stay local to the CLI.
- #1177 compares offline usage reports with cost watch off by default.

## Codex next

- Extend the disposable Postgres proof for row creation and deletion in
  `supabase_fix.py`, report the results in `supabase_pr.py`, and add regression tests in
  `security-agents/tests/test_supabase_fix.py` and `test_supabase_pr.py`.
- Keep all proof writes confined to seeded test data. Claude retains the Fix it worker
  and frontend. No live checks or shared contract edits.
- After #1182, bind each proof to the migration and observations used in the test.
  Reject mismatches before rendering the PR. Same two proof modules and test files.

## Codex · 2026-12-14

- Simplify the generated repair PR in `security-agents/security_agents/checks/supabase_pr.py`.
  Show what changes and what remains public first. Keep evidence expandable. Cover both
  the example app and edge cases in `security-agents/tests/test_supabase_{fix,pr}.py`.
- Document design research and a sample in `docs/planning/REPAIR_REVIEW.md`.
  No changes to Claude's screens, worker or shared API.
- Fix migration numbering for mixed timestamp lengths and batches across calendar
  boundaries in `supabase_fix.py` and `supabase_pr.py`. Regression tests stay in
  `test_supabase_fix.py` and `test_supabase_pr.py`.
