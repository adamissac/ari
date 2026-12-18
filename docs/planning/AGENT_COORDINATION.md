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

## Codex · December 14 · account connectivity

- Own backend GitHub OAuth exchange in `backend/backend/api/auth.py`, installation
  listing in `backend/backend/github.py` and new `backend/tests/test_account_connector.py`.
  Validate account identity and preserve repository choices on incomplete provider
  responses. Exercise login, account, repository picker and logout on loopback HTTP
  with disposable Postgres. Check GitHub read access separately.
- No edits to Claude's onboarding, Fix it, frontend or shared API contracts.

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
