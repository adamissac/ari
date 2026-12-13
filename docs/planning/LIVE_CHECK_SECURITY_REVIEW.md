# Live check: security-boundary note for review

For Alan's review under [15_SECURITY_BOUNDARIES](../15_SECURITY_BOUNDARIES.md). Written
2026-12-13 on branch `claude/tender-bohr-0rx9ho`. The feature is **off by default**
(`FEATURE_FLAGS=live_check`) and must stay off in production until this review is done.

## What it does

The live check asks an owner's **deployed** site what a stranger can read. It loads the site,
takes the Supabase URL and public (anon) key from the JavaScript the site ships, and calls
Supabase's REST and storage endpoints as a stranger. If the owner registered a test account,
it also signs in as that account and asks for other users' rows. It reports row counts and
redacted samples.

Code:

- `security-agents/security_agents/checks/live_supabase.py`: discovery, probing, redaction,
  egress guard, test-account rule.
- `backend/backend/live_check.py`: product rules, worker job `live_check`.
- `backend/backend/api/live_check.py`: routes.
- `frontend/components/live-check.tsx`, `frontend/app/(console)/projects/[projectId]/live/page.tsx`.

## Boundaries, and where each is enforced (in code, not prompts)

No model is involved anywhere in this path.

| Boundary | Enforced by | Tested in |
|---|---|---|
| Only sites the owner proved are theirs: the exact token at `/.well-known/ari-verification.txt` | `verify_ownership`. A `VerifiedSite` can only be made there (private mint object). `discover` and `probe` refuse anything else. | `test_live_supabase.py::test_unverified_site_is_refused…`, `test_short_token_and_hand_made_site_are_refused` |
| Ownership is checked again at the start of every run | `live_check.run_check` calls `verify_ownership` before anything else | `test_live_check.py::test_from_verification_to_a_live_report` (token removed, then run) and e2e |
| Only owners set the site, verify, set the test account or run | `require_project(..., MemberRole.owner)` on every mutating route. Non-owners also don't see the token. | `test_live_check.py::test_only_owners_change_it` |
| Egress: only the verified site's host, then the one Supabase host found in its JavaScript | `GuardedTransport` allowlist. `discover` adds only a `*.supabase.co` URL, or loopback in tests. | `test_guard_only_reaches_the_allowed_hosts`, `test_discovery_opens_the_guard_to_the_project_host_only` |
| No internal targets (SSRF) | `GuardedTransport` resolves the host and refuses unless every address is global. Private, link-local (169.254.169.254), loopback and reserved addresses are refused. | `test_guard_refuses_internal_addresses` |
| https only | `_check_origin`, `normalize_site`, `GuardedTransport`. Plain http only to loopback, only when `LIVE_CHECK_ALLOW_LOOPBACK=true` **and** `APP_ENV` is development or test. | `test_only_https_and_flagged_loopback`, `test_loopback_is_never_allowed_outside_dev_and_test` |
| Bounded | 200 requests per run, 2 MB per response, 20 tables, 3 sample rows, no redirects followed, 10 s timeout, 6 runs per project per hour, 20 verify attempts per project per hour, one attempt per job (never retried) | `test_guard_caps_requests_and_response_size`, `test_run_limit` |
| Never signs in as a real user | `is_test_account`: the email's local part must contain `ari-test`. Checked on registration and again in `sign_in`. The project must sign us in as exactly that email. The owner must tick a confirmation. | `test_only_ari_test_accounts`, `test_a_real_user_account_is_never_signed_in_to`, backend and e2e |
| Test password not kept | Given per run. Fernet-encrypted with `CONTROL_SECRET_KEY` on the run row, never put in a job payload, wiped when the worker claims the run. Refused when no key is configured. | `test_from_verification_to_a_live_report`, `test_a_test_password_needs_an_encryption_key` |
| Writes off by default | `try_writes=False` unless the owner ticks it for that run. When on, it is a no-op: one visible row, one column set to its current value, filtered by key. | `test_writes_can_be_switched_off`, `test_noop_write_sends_the_value_the_row_already_has` |
| Data minimisation | Samples are redacted before they leave `probe` (emails `m•••@e•••`, uuids to 8 characters, strings to 2). Reports are deleted with the project by the privacy purge. | `test_stranger_reads_are_counted_and_redacted` |
| Audit | Every route action and every completed run is an audit event | `test_from_verification_to_a_live_report` |

## Known gaps and residual risks: please rule on these

1. **DNS rebinding.** The guard resolves the host and checks the addresses, then httpx resolves
   again to connect. A hostile DNS server could answer differently the second time. To close
   this, the connection should be pinned to the checked IP (a custom transport that connects
   to the IP and sends SNI and Host). Until then, the worker should run with network-level
   egress that blocks private ranges and the metadata service.
2. **Verification runs in the API process.** `POST …/site/verify` fetches one file
   synchronously from the API (guarded, 8 s timeout, rate limited). Moving it to the worker
   would keep all outbound traffic in one place.
3. **The token is not secret.** It is public once deployed, and that is by design: it proves
   control of the site, not identity. Anyone who controls a site can verify it for their own
   Ari project. That is fine, because the check only reads what the site already gives every
   visitor.
4. **Reading other users' rows on a live production app.** With a test account, Ari reads up to
   3 rows belonging to real users, redacted at once, to show the leak. The owner asked for
   this, but the terms of service should say so.
5. **No-op writes can fire triggers** (for example `updated_at`). This is opt-in and said in
   the UI. A stricter option would be a "read-only" mode that is never offered for production.
6. **The `ari-test` rule is a naming rule.** It stops mistakes, not an owner determined to
   register a real user's account. The owner's confirmation is audited.
7. **Supabase only.** Firebase and other backends are not discovered. A site whose JavaScript
   holds no Supabase URL ends with a plain "nothing to check" message.

## What a reviewer can run

```sh
cd security-agents && PYTHONPATH=.:../shared:../standards:../code-intelligence:../examples/payments-lite/target \
  ../.venv/bin/python -m pytest -q tests/test_live_supabase.py
uv run pytest -q backend/tests/test_live_check.py backend/tests/test_vibe_demo.py
cd frontend && ../.venv/bin/python tests/e2e/stack.py tests/e2e/live-check.spec.ts
```
