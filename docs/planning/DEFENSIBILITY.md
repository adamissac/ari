# What makes Ari hard to copy

Written 2026-12-13 after Adam asked how Ari is more than "ask ChatGPT whether my stuff is
leaking". See [COMPETITOR_CHECK.md](COMPETITOR_CHECK.md) for the tool-by-tool table and
[the demo report](../../examples/vibe-notes-supabase/DEMO_REPORT.md) for the evidence.

The short version: a chat model is a better and better *reader*. Ari's value has to come from
things a reader cannot do: touching the live app, executing proofs, staying on the repo, and
seeing many apps. Each point below says what exists on branch `claude/tender-bohr-0rx9ho` today.

| # | Moat | Has today | Does not have yet |
|---|---|---|---|
| 1 | **Live and continuous, not one-time** | Re-check on every push; a full re-check whenever migrations, rules, env or deploy config change (`monitoring/monitoring/policy.py`). First full check starts when setup finishes. Outside-in live check of a deployed site (`security-agents/security_agents/checks/live_supabase.py`). | The live check is in onboarding and has its own page, behind the `live_check` flag (off by default) until the security review ([LIVE_CHECK_SECURITY_REVIEW.md](LIVE_CHECK_SECURITY_REVIEW.md)). It runs when the owner presses Run; it is not scheduled. The daily Supabase read-access check is built but off (`SUPABASE_WATCH_ENABLED`) until customers can grant read access. |
| 2 | **Proof, not advice** | Each database fix is run on a throwaway Postgres with two test users: strangers lose access, owners keep theirs (`supabase_fix.prove_*`). The live check reports row counts and redacted samples from the real API, before and after. Findings from reading code stay labelled "Suspected". | Proof for storage and for the service-role key (those need a person). No proof against the customer's *real* database copy; the throwaway one is built from their migrations. |
| 3 | **Fixes arrive as pull requests** | The PR is rendered with the migrations, before and after counts and a "Not included" list (`supabase_pr.render_fix_pr`). | Opening it on GitHub through the Ari App is not wired. |
| 4 | **Catches dashboard changes that never touch code** | The outside-in check sees the *effect* of a dashboard change on every table and bucket the site's JavaScript uses, because it asks the live project. The daily watch diffs RLS, policies and buckets (off by default). | Tables the site never names; a Supabase OAuth app to read settings directly; alerts when something changes. |
| 5 | **Patterns learned across many apps** | Nothing beyond the hand-written checks. | Needs real users. Over time: which "fixes" people ship that leave data open, which column names hold personal data, which builder templates ship which holes. This is the only point that gets stronger with scale and that a single chat session cannot have. |
| 6 | **Distribution through Lovable, Bolt, Supabase** | Nothing. Ari works on any GitHub repo with Supabase migrations, which is the pitch to a partner. | Any partnership or marketplace listing. Contacting them is Adam's call. |
| 7 | **A shareable "secured by Ari" proof report** | The demo report is the seed: headline, live table, proof table, PR, what is left. | A hosted, signed, dated report a founder can link from their site or send to a customer; a badge that goes stale when a re-check fails. |

## What to say, and what not to

- Say: *"ChatGPT tells you what might be wrong. Ari shows you what a stranger actually got from
  your live site, fixes it in a pull request with proof, and checks again on every push."*
- Do not say "we find holes". Supabase's free advisor and the builders' own scans find the
  classic two; a chat model finds them too if you paste the code.
- Points 1 to 3 are real today, in code and tests. Points 4 and 7 are half there. Points 5 and 6
  need customers and partners, not code.

## Limits of the live check (for the security review)

- Runs only on a site that serves the project's token at `/.well-known/ari-verification.txt`
  (`verify_ownership`); a `VerifiedSite` cannot be made any other way. HTTPS only; loopback
  only with an explicit test flag.
- Talks only to the site's origin and the Supabase URL in the site's own JavaScript; at most 20
  tables, 3 sample rows each; samples are redacted before they leave the function.
- Writes are no-ops on one row the same caller can already read. A database trigger (for
  example `updated_at`) can still fire; the docs say so.
- Wired into onboarding behind the `live_check` flag, with the verification step, the egress
  guard, the test-account rule and per-run encrypted passwords. Full boundary table and open
  questions for Alan: [LIVE_CHECK_SECURITY_REVIEW.md](LIVE_CHECK_SECURITY_REVIEW.md).
