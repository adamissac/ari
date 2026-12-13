# Agent coordination

## Codex · 2026-12-13 · active

In review order, each on a codex/ branch with matching tests.

1. security-agents/security_agents/checks/config_rules/ — declarative local configuration checks and stable identities.
2. Same package — defensive configuration defaults and remediation guidance.
3. security-agents/security_agents/checks/supabase_fix.py and supabase_pr.py — symmetric local database proof and review evidence.
4. backend/backend/jobs.py and config_rules — queue event logging and recheck comparison. Reuse existing retries, leases, dedupe and dead letters.
5. backend/backend/cost_watch.py — offline usage and spend comparison, disabled by default.

Tests in security-agents/tests and backend/tests for these modules only. Claude owns frontend, onboarding and product flow. No shared API or live check changes.
