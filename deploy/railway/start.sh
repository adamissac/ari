#!/bin/sh
# Railway runs the API and the worker in one service so they share one volume
# (the artifact store and repository checkouts are local paths). Migrate first,
# then run both; if either exits, exit too so Railway restarts the container.
set -eu

# Empty = legacy impact-gated monitoring policy; set * or a comma-separated list of GitHub logins for per-commit full runs.
export GITHUB_AUTO_COMMIT_AUTHORS="${GITHUB_AUTO_COMMIT_AUTHORS-}"

# Product model policy: Haiku 5.5 only, including every agent and fast path.
export ANTHROPIC_MODEL=claude-haiku-5-5
export ANTHROPIC_MODEL_FAST=claude-haiku-5-5
export AGENT_MODEL_OVERRIDES=""
export LLM_SERVER_FALLBACKS=false

# Fail fast on a misconfigured deploy (missing secrets, dev-only settings in
# production) before touching the database; the worker re-checks migrations itself.
hackatl-preflight --config --worker
# Reported once, here: the API, the pool and every worker re-run these checks but stay quiet
# about warnings (errors still stop them). backend/preflight.py REPORTED_ENV.
export PREFLIGHT_REPORTED=1

hackatl-migrate

# Up to three workers by default. Jobs may hold all but one of them, so two commits run at
# once and the rest wait their turn. Raise WORKER_PROCESSES to run more at once.
# Jobs are claimed with SKIP LOCKED, so they never run the same job twice.
# Memory is what the host bills for, so no worker sits idle: the pool starts one when a job
# is waiting and it exits after WORKER_IDLE_EXIT_S (60) without work. WORKER_ON_DEMAND=false
# keeps WORKER_PROCESSES workers running instead.
# A worker left above WORKER_MAX_RSS_MB by a job gives that memory back once the queue has
# nothing for it (a pool worker exits, a resident one restarts in place); back-to-back jobs
# reuse the warm process. One whose memory keeps growing past WORKER_RSS_GROWTH_MB restarts
# right after its job (backend/worker.py MemoryGuard).
export WORKER_MAX_RSS_MB="${WORKER_MAX_RSS_MB-250}"
worker_count="${WORKER_PROCESSES:-3}"
if [ "$worker_count" -gt 1 ]; then
  export JOB_MAX_RUNNING_GLOBAL="${JOB_MAX_RUNNING_GLOBAL-$((worker_count - 1))}"
fi
pids=""
if [ "${WORKER_ON_DEMAND:-true}" = "true" ]; then
  hackatl-worker-pool --max "$worker_count" &
  pids=" $!"
else
  i=0
  while [ "$i" -lt "$worker_count" ]; do
    hackatl-worker &
    pids="$pids $!"
    i=$((i + 1))
  done
fi
workers="$pids"
hackatl-api &
api=$!
pids="$pids $api"

# GitHub never retries a failed webhook: ask it to redeliver what this service missed while
# it was down (a deploy swaps containers). Harmless when nothing was missed.
python -m backend.redeliver &

# Storage maintenance: hourly storage report + bounded retention. Runs as a sidecar, not
# in pids: a maintenance bug must never restart the service or block a drain. Ships in
# dry-run mode — set RETENTION_DRY_RUN=false once a report has been reviewed.
if [ "${MAINTENANCE_ENABLED:-true}" = "true" ]; then
  python -m backend.maintenance loop &
fi

# A deploy sends TERM: workers finish the job in hand and exit (Railway keeps this container
# for RAILWAY_DEPLOYMENT_DRAINING_SECONDS), so in-flight assessments are not cut off. The API
# keeps accepting webhooks into the queue until they are done, then stops.
draining=""
trap 'draining=1; kill -TERM $workers 2>/dev/null || true' TERM INT

alive() {
  for p in $pids; do kill -0 "$p" 2>/dev/null || return 1; done
}
while [ -z "$draining" ] && alive; do
  sleep 2
done

if [ -n "$draining" ]; then
  for p in $workers; do wait "$p" || true; done
  kill -TERM "$api" 2>/dev/null || true
  wait "$api" || true
  exit 0
fi
echo "a process exited; stopping the service so Railway restarts it" >&2
kill $pids 2>/dev/null || true
wait || true
exit 1
