# Hosting the real platform: Railway backend + GitHub App

The frontend runs on Vercel (`ari-ai`, https://ari-ai-lake.vercel.app). The control plane
(API, worker, migrations) runs as one Railway service built from `backend/Dockerfile` with
start command `railway-start` (`deploy/railway/start.sh`), a Postgres service and a volume
at `/data` (artifacts, repository checkouts). Secrets are entered in the dashboards by a
person, never committed and never pasted into chat.

## 1. Create the GitHub App (github.com → Settings → Developer settings → GitHub Apps → New)

| Field | Value |
|---|---|
| Name | e.g. `Ari AI` (must be unique on GitHub) |
| Homepage URL | `https://ari-ai-lake.vercel.app` |
| Callback URL | `https://ari-ai-lake.vercel.app/api/v1/auth/github/callback` |
| Request user authorization (OAuth) during installation | on |
| Setup URL | `https://ari-ai-lake.vercel.app/projects` (redirect on update: on) |
| Webhook URL | `https://ari-ai-production-76d4.up.railway.app/api/v1/webhooks/github` |
| Webhook secret | a long random string (also goes into Railway, below) |
| Repository permissions | Contents: **Read and write**, Pull requests: **Read and write**, Metadata: **Read-only** |
| Subscribe to events | Push, Pull requests, Repository |

Write access is the explicit, separately-established authorization: the App declares
read+write so a recipe/fix PR can be opened, but every routine read (fetch, compare,
commit lookup, recipe inspection) mints a **read-only** installation token, and a write
token is minted **only inside the delivery/recipe paths** and only scoped to the single
repository (`backend.github.GitHubApp.installation_token(write=True, repository=...)`).
Nothing else can push code. `installation` and `installation_repositories` events are
delivered to the App automatically (no subscription); `Repository` events let Ari follow
renames/transfers and repo deletion. Tell customers the write scope plainly during onboarding — see
`docs/pilot/CUSTOMER_ONBOARDING.md`.

| Where can it be installed | Any account (so other people can use it) |

After creating it: note the **App ID** and **Client ID**, generate a **client secret**, and
generate a **private key** (downloads a `.pem`).

## 2. Railway variables (project → `ari-ai` service → Variables)

| Variable | Value |
|---|---|
| `GITHUB_APP_ID` | App ID |
| `GITHUB_APP_PRIVATE_KEY` | contents of the `.pem` (multi-line paste is fine) |
| `GITHUB_OAUTH_CLIENT_ID` | the App's Client ID |
| `GITHUB_OAUTH_CLIENT_SECRET` | the App's client secret |
| `GITHUB_WEBHOOK_SECRET` | the webhook secret from step 1 |
| `ANTHROPIC_API_KEY` | your key (set a monthly spend limit in the Anthropic console) |
| `MIGRATION_DATABASE_URL` | Optional migration-only database role; defaults to `DATABASE_URL` |

Already set (non-secret): `DATABASE_URL` (reference to Postgres), `APP_ENV=production`,
`ARTIFACT_STORE_URI=file:///data/artifacts`, `SECURITY_WORKDIR=/data/work`,
`API_BASE_URL` and `FRONTEND_ORIGIN` = the Vercel URL, `RAILWAY_RUN_UID=0` (volume access).

## 3. Vercel (project `ari-ai`)

- `BACKEND_ORIGIN=https://ari-ai-production-76d4.up.railway.app`, and remove
  `NEXT_PUBLIC_DEMO_ONLY` so `/projects` is the real console again.
- Settings → Deployment Protection: turn Vercel Authentication **off** if people outside
  your Vercel team should be able to sign in.

## What runs where

Attacks never run on Railway. The worker fetches the selected repository at the exact
commit with a short-lived, read-only installation token, and executes it only inside a
throwaway Vercel Sandbox microVM (see `security-agents` Vercel Sandbox driver).

### Per-commit automatic assessments

The Railway entrypoint defaults `GITHUB_AUTO_COMMIT_AUTHORS` to empty, which disables
per-commit full runs. If a repository's `automatic_assessments` switch is ON, pushes
fall back to the legacy impact-gated, coalesced monitoring policy: project
`monitoring_policy`, active repository scope and the monitoring budget apply, with at
most one open monitoring assessment per repository. Set it to `*` to opt in every
pusher and commit author, including commits whose email maps to no GitHub account, or
use a comma-separated list of GitHub logins to limit eligibility. An installed App,
connected repository, enabled monitoring and approved repository scope remain
prerequisites for automatic runs. Approving a scope wakes blocked commits.

For strictly manual operation, switch `automatic_assessments` OFF per repository
(or disable project monitoring). Manual Run remains available when the repository
switch is OFF.

Eligible pushed commits and manual starts share one project pool of 10 starts per
rolling hour and 50 per rolling day; the $50 global rolling-day spend cap
applies across all triggers and projects. Over-quota commits are skipped, not retried.
`WORKER_PROCESSES` (default 3, started on demand) runs one fewer commits at once (2); the rest
wait in the queue (see "Keeping the Railway bill small"). Jobs are
claimed with `SKIP LOCKED`. Signed webhooks are never rate limited: GitHub does not
retry a 429, and the durable queue absorbs bursts.
Opening the commit page is unnecessary; it polls the persisted run when visited.
Check worker logs for `assess_github_commit` and the commit's monitoring assessment
before claiming live execution: `/readyz` only checks configuration and storage.

Full automatic assessments use the project’s normal assessment budget, clamped to
operator limits (`LLM_MAX_TOKENS_PER_ASSESSMENT`, `LLM_MAX_USD_PER_ASSESSMENT`; production
sets 4M tokens / $10). The legacy
monitoring budget remains for the impact-policy path when this rollout is disabled.


### Automatic/manual repository mode and Haiku 5.5 (#380)

Each connected repository has a persisted `automatic_assessments` switch, default
OFF (opt-in since #385). ON enables push-triggered processing: with a nonempty
author allowlist, every eligible new commit queues a full run; with an empty
allowlist, pushes use the legacy monitoring policy above. OFF prevents unstarted automatic work and
exposes manual Run on selected commits; active runs and history remain intact. GET/PATCH
`/api/v1/repositories/{repo_id}` returns Repository; PATCH requires a project owner
and is audited. Migration 0009 adds the flag; schema 0.15.0 adds RepositoryUpdate
and regenerates JSON/TypeScript. Deploy the backend and frontend together.

Per-commit full runs require a nonempty `GITHUB_AUTO_COMMIT_AUTHORS` allowlist; both
the signed push sender and GitHub-attributed commit author must match it. With the
empty Railway default, enabled repositories use the legacy monitoring policy above.
Attribution alone is email-derived, not authorization. Automatic starts count all
project triggers toward 10 assessments per rolling hour and 50 per rolling day;
manual starts count only manual-trigger assessments against those limits. A $50/day
spend cap applies globally across all projects and triggers. Over-quota automatic
requests are recorded as skipped, not deferred. Full runs use the normal project
budget, clamped to operator caps.
Monitoring and approved sandbox scope remain prerequisites; repair approvals remain
required.

Production/staging gateway, Railway startup and frontend quick reads enforce
`claude-haiku-5-5` only, overriding stale production model choices. Errors are
reported instead of substituting another model. Historical recordings retain
the model that produced them. Live production run verification remains outstanding.

### Security agents against this repository

`build_recipe.json` makes the real backend the sandbox target: `deploy/sandbox_target.py`
starts PostgreSQL in the Vercel microVM, applies migrations and seeds two unrelated
fixture users, so Probe/Verify can call the real API as either user and Patch/Verify can
run `backend/tests/test_api_core.py`. The recipe's `sandbox` block lists the apt packages
and exact-pinned wheels installed while egress allows only PyPI and the HTTPS Ubuntu
mirrors, and the paths uploaded; Scout only surveys routes under those paths.

### Keeping the Railway bill small

Railway bills memory by the GB-month, and a resident process holds its memory all month,
busy or not. Measured locally (Linux, idle, 2026-11-18): the API is about 105 MB, a worker
about 90 MB and the worker pool about 80 MB; idle CPU is under 0.2% per process.

Measured on the production service (Railway usage API, 30 days to 2026-11-18, twelve
resident workers): backend memory was about 70% of usage, averaging about 4.4 GB. The
deploy logs after the change show why: a worker ends every assessment holding about
700 MB, and before it kept that until the next deploy. Disk was under 2% of usage.

- Workers start on demand. `hackatl-worker-pool` is the only worker-side process that
  stays up: each second it counts the jobs a worker could claim and starts workers until
  each has one, up to `WORKER_PROCESSES` (default 3). A worker it started exits after
  `WORKER_IDLE_EXIT_S` (60) with nothing to claim. A job waits about a second longer for
  a worker to boot. The pool also runs the periodic reconcile and beats a `pool:` row in
  `worker_heartbeats`, which is what `/readyz` counts as alive while no worker runs.
  `WORKER_ON_DEMAND=false` keeps `WORKER_PROCESSES` workers resident instead.
- `start.sh` sets `JOB_MAX_RUNNING_GLOBAL` to one below the worker count (2), so ordinary
  jobs never hold every worker. Emergency stop, rollback and expiry are claimed outside
  that cap and always find a free one. An explicit `JOB_MAX_RUNNING_GLOBAL` wins.
- `WORKER_MAX_RSS_MB` defaults to 250 in `start.sh` (0 = off, the default elsewhere).
  After every job a worker runs `gc` + `malloc_trim`. Still above the limit, it gives the
  memory back once the queue has nothing for it: a pool worker exits, a resident one
  re-executes itself (same pid, about 60 MB fresh). Back-to-back jobs reuse the warm
  process, because the next job grows the heap back to the same peak (an index of this
  repository peaks near 590 MB and leaves about 285 MB). Memory more than
  `WORKER_RSS_GROWTH_MB` (256) above what the first job left is treated as a leak and
  restarts the worker right after the job.
- Storage: set `RETENTION_DRY_RUN=false` once a storage report has been reviewed
  ([POSTGRES_STORAGE.md](POSTGRES_STORAGE.md)); until then nothing is deleted and the
  Postgres volume only grows. At the measured 8.7 GB that is about $1.30 a month.

### RL defense policy

The image ships CPU-only torch and the retrained protocol-v1 policy
(`rl-defense/results/protocol-v1-retrain/`); `start.sh` pins its path, topology and sha256.
`POST /api/v1/projects/{id}/defense-recommendations` enqueues `rl_recommend`.

## Test-only sign-in (off by default)

For automated real-browser tests of a deployed copy without a GitHub account. Set both, and
remove them to turn it off:

- `TEST_LOGIN_TOKEN_SHA256`: SHA-256 hex digest of a random token of at least 32 characters
  (`python -c "import secrets;print(secrets.token_urlsafe(32))"`, then `sha256sum`). The token
  itself is never stored on the server; the test runner sends it as `X-Ari-Test-Token` to
  `POST /api/v1/auth/test/login`.
- `TEST_LOGIN_REPOS`: comma-separated `owner/name` the test user may connect. The Ari GitHub
  App must be installed on them.

The user is always `ari_test_user`. Preflight logs a warning while this is on. See
`backend/backend/test_login.py` for the boundaries.
