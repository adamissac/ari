# Ongoing scanning: what starts a check, and what changed

Status: built on `claude/tender-bohr-0rx9ho`, not merged or deployed. Owner ask (2026-12-12):
make Ari's checks ongoing, not one-time, because AI-built apps change with every prompt.

## What started a check before this change

Read from the code, not the specs:

| Trigger | Where | Before |
|---|---|---|
| Repo connected (GitHub App install) | `pipeline.process_github_delivery` → `recipes.enqueue_for_installation` | Prepares the build recipe only. **No check ran.** |
| Setup, question 8 | `setup/page.tsx` → `POST /projects/{id}/assessments` | Only if the owner pressed **Start first assessment**; Finish setup started nothing. |
| Manual start | Commits page, `start-assessment.tsx` | The owner presses a button. |
| Push / PR | webhook → `monitoring.policy.decide` → `create_assessment(trigger=monitoring)` | Only with project monitoring on **and** the repo's automatic switch on **and** an approved scope. Both switches were off by default; Setup's watch question defaulted to No. All changed files were treated alike; a second push inside the 600 s window waited. |
| Per-commit mode | `auto_commits.schedule` | Operator-only (`GITHUB_AUTO_COMMIT_AUTHORS`). |
| Schedule | — | **Nothing.** No check ran on a timer. |

Supabase static checks (`security_agents/checks/supabase_static.py`) run inside an assessment only
when the app has no HTTP surface the agents can test (the usual Lovable/Vite + Supabase app).

## What is built

1. **On connect, a full check.** Setup's watch question now defaults to Yes (recommended), and
   **Finish setup** starts the first full check when testing is approved and no check has
   run, unless the owner already pressed Start in that visit. The done screen links to the run,
   or says it did not start and where to start it. A start that fails never blocks finishing.
   Starting still needs the owner's approved sandbox scope: nothing runs unauthorized.
2. **On every push, a focused re-check that does not skip the risky files.**
   `monitoring/policy.py` has a fixed `SENSITIVE_GLOBS` list: database migrations and `*.sql`,
   `supabase/config.toml`, `supabase/functions/**`, Firebase rules, `.env*`, `vercel.json`,
   `netlify.toml`, `middleware.*`, `next.config.*`. A push that touches one is never recorded as
   "docs only", does not wait out the coalescing window, and runs as a **full** re-check whose
   reason names the files (or queues as one behind a running check, which then starts it). The
   audit event `monitoring.event_processed` lists them. Other pushes behave as before.
3. **Daily, a read-only look at the live Supabase project: built, switched off.**
   `backend/supabase_watch.py`, table `supabase_watches` (migration 0024), job
   `supabase_watch`, queued from the hourly maintenance loop once per project per day.
   It compares today's read with the last one and writes an audit event
   `supabase_watch.exposure` for each new exposure: a bucket made public, a table with
   row-level security turned off, a new security-advisor warning. The first check reports
   what is already exposed. A failed read keeps the last good one. Off unless
   `SUPABASE_WATCH_ENABLED=true`, and even then it fetches nothing, because
   `read_credential()` returns None: **customers cannot grant read access yet.**

## The read-access design (not built)

- **Grant.** A Supabase OAuth app ("Ari") the customer authorizes from Settings → Supabase.
  Request read-only scopes only (project and storage read, database advisors read; no SQL
  execution, no secrets, no write). Store the refresh token encrypted in the secret store
  keyed by project, never in Postgres rows or logs. `read_credential()` exchanges it for a
  short-lived access token. Revoking in Ari or in Supabase stops the watch at the next run.
- **Reads.** `ManagementApiReader` issues two GETs:
  `/v1/projects/{ref}/storage/buckets` and `/v1/projects/{ref}/advisors/security`. Both
  paths and the scope names must be checked against Supabase's current API reference
  before enabling; they were written from memory, without network access to the docs.
- **Showing it.** Today the result lives in audit events and the `supabase_watches` row. The
  customer-facing step is a "Live project" card on Monitoring with the last check, its status
  (`never_checked`, `no_read_access`, `read_failed`, `checked`) and each new exposure, plus the
  drafted fix where one exists (an RLS migration for a table, a bucket made private).
- **Never confirmed by a read.** An exposure from the live read is an observation; it is shown
  as such, not as a verified finding.

## Open decisions (for Adam)

1. Register the Supabase OAuth app (an outside account; a person must do it) and choose the
   scopes. Until then the daily watch stays off.
2. Whether a daily exposure should also notify (email/Slack). Nothing contacts anyone today.
3. Whether every new connect should start a check without Setup (for example, on install).
   Kept behind Setup because a check needs the owner's approved scope and fix-delivery choice.
4. Cost: every sensitive push now runs a full re-check inside the project's monitoring budget
   (default $3 per run, quota-limited). Watch it once real pushes flow.
