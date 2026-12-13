# Pivot plan — Ari as the safety net for AI-built apps

Status: **proposed** by Adam on 2026-12-12, from the review "Ari: what it is and where it could go".
Nothing here is in force until Adam accepts it. On acceptance it becomes an ADR in `docs/decisions/`.

## The one job

Ari tests an app built with Lovable, Bolt, Cursor or Claude Code the way an attacker would.
It shows the owner what is exposed in plain words. It opens a pull request with the fix and
proves the fix before merge. It also warns before a cloud or AI bill runs away.

The buyer is a solo builder or a small team with no security engineer. The pitch drops
"AI engineering team", the three-pillar story and the reinforcement-learning defense.

## What we keep, what we park

| Keep (already built, already tested) | Park (code stays, out of the pitch and the roadmap) |
|---|---|
| GitHub App connect, push retest, per-repo opt-outs | Reinforcement-learning defense (`rl-defense/`) |
| Build recipes: FastAPI, Node `api/` routes, Firestore rules (ADR-0023) | Live Defense / Defense Lab pilot surfaces |
| Seven agents in a sandbox; Verify re-tests on a fresh checkout | Intent and expectation modelling as a headline feature |
| Fix delivery as a pull request, never auto-merge | The six-developer coordination machinery and status jobs |
| Approval gates, authorized scopes, $50/day spend cap on Ari's own model use | |
| CWE / CVSS / SARIF mapping in reports | |

## What is being removed (2026-12-12, on Adam's instruction)

Adam asked to remove the old features this phase does not need. They are deleted on branch
`claude/tender-bohr-0rx9ho` only; git history keeps every line, and nothing is merged or
deployed until Adam decides. **Database tables and Alembic migrations are not touched**:
dropping production tables is a data change for Adam, so the old tables simply go unused.

| Removed | Why it does not fit the safety net |
|---|---|
| Reinforcement-learning defense (`rl-defense/`, `shared/rl.py`, Defense Lab API and `/lab` page, RL facts in the pipeline) | Simulation-only research that never acted on a real system; the review already kept it out of the pitch. |
| Live Defense (`backend/live_defense/`, its four API routers, `shared/live_defense.py`, every `/live-defense` page, the `/live-defense-pilot` site) | Runtime protection for deployed services (first responder, controls, investigations). A solo builder on Lovable has no telemetry pipeline to feed it. |
| Runtime telemetry ingest (`/ingest/runtime`, ingest tokens, app registration, deploy mappings, `monitoring/` runtime scoring, proxy and collector) | Only Live Defense consumed it. |
| Incidents (`shared/incident.py`, NIST incident handling, `/incidents` page) | Built on runtime anomalies; no source left once telemetry is gone. |
| Simulated attack drill (`simulated_attack.py`, `/simulate` page) | A paper drill that fed fake counters into the runtime scorer. |
| The 11-step `/onboarding` wizard | Its steps after "scope" are Live Defense (app, deploy mapping, telemetry, test event). Connect → Setup → first review is the onboarding. |

**Kept:** GitHub App connect and push retests (`monitoring/` normalize, impact, policy, and
the project-level monitoring switch, which is one of the four gates for automatic runs),
code intelligence, the functional reviewer, the seven agents, Verify, fix delivery as PRs,
approvals, scopes, budgets, standards mapping, the Supabase checks, pricing, and the public
demo (to be rewritten with the landing page in Phase 4).

**Not removed, and why:** `specialists/` (trained models the agents consult during a run),
the team coordination files (`coordination/`, `team-prompts/`): changing how the team works
is not a product feature and is Adam's call.

**How the removal landed (branch only, not merged):**

- Commit `ab425783` (backend): about 1,080 files and 425k lines deleted, most of it
  `rl-defense/` results. Shared contracts went to 0.31.0 (123 generated types removed). The job
  queue lost its emergency claim lane and backpressure exemption: their only users were Live
  Defense control jobs. Preflight, settings, the backend image and the Railway start script no
  longer need or ship an RL checkpoint. The `rl.yml` and `live-defense-e2e.yml` workflows were
  removed.
- Frontend commit: the pages and components above, 64 transport client methods, nav entries,
  and the unit and e2e specs that covered them. The Monitoring page keeps the push feed,
  re-checks and both switches. Old links (`/lab`, `/live-defense-pilot`,
  `/projects/:id/{live-defense,incidents,simulate,onboarding}`) redirect instead of 404ing.
- Docs that record the RL and Live Defense work stay as history. Their links into deleted code
  now read "removed in the safety-net phase; see git history".
- Kept on purpose, now unused: the Live Defense tables (no migration drops them), their
  privacy purge and retention, the repository-revocation sweep of first-responder jobs, and the
  provider-ledger check in `jobs.claim`. They are harmless with no new rows. Removing them is a
  follow-up for after the tables are dropped.

## Where the target user is blocked today

These were checked in code on 2026-12-12 (commit `da2b33f`), not taken from docs.

1. **Ari cannot run the usual Lovable/Bolt app.** These apps are a Vite + React browser app
   talking to Supabase. They have no FastAPI app, no Vercel `api/` routes and no Firestore
   rules, so the build recipe ends in `recipe.unsupported` (`backend/recipes.py`). The agents
   still review the code, but no finding can be confirmed by an executed test. A new test
   (`test_a_vite_supabase_app_is_unsupported_with_a_stable_code`) pins this down.
2. **Ari has no Supabase checks at all.** `grep -ri supabase` finds nothing outside that
   test. The common failures in AI-built apps are row-level security switched off, the
   `service_role` key shipped in the browser bundle, and public storage buckets.
3. **No real user has finished onboarding alone.** Launch condition C6 in
   `docs/pilot/LAUNCH_DECISION.md` is still open, so the decision is still NO-GO.
4. **The pilot scope says Python only** (`docs/pilot/CUSTOMER_ONBOARDING.md`, Step 0). The
   target user is almost never on Python.
5. **Nothing watches the customer's own cloud or AI spend.** The spend cap in
   `backend/quota.py` covers only Ari's own model usage.

## Phases

Each phase has an exit test. A phase is done when its test has run, not when its code merges.

### Phase 0 — unblock onboarding and stop the noise (this week)

- [x] Setup explains an app Ari cannot run yet in plain words and offers **Check again**,
      instead of a bare "Unsupported" tag (commit `ea7f960`).
- [x] Sign-in no longer claims "read-only GitHub access"; it says sign-in reads only the
      profile, and repository access is chosen when the App is installed (commit `ea7f960`).
- [ ] Turn off the "Adam RL-defense keeper" scheduled task, which merges a no-op status PR
      every two hours (runs 73–105 since Dec 8). **Waiting on Adam's go-ahead.**
- [x] Upgrade Next.js 16.4.2 → 16.5.1 and ajv 8.17.1 → 8.20.0 (commit `8d64c4f4`). Production
      `npm audit` is now 0; `next build` no longer stops on the security warning; real-stack
      e2e onboarding + first-customer + journey 9/9.
- [ ] Confirm the Anthropic key and the GitHub App private key were rotated from their
      consoles (open since 2026-10-25, C12).
- [x] Onboarding Step 0 no longer says "Python-primary"; it tells the owner what Ari does
      for each kind of repository (`docs/pilot/CUSTOMER_ONBOARDING.md`).
- **Exit test:** one person outside the team signs in with GitHub on the hosted site,
  installs the App, connects a repo and sees a first review, with nobody helping. Record it
  as the C6 evidence.

### Phase 1 — "what's exposed" for Supabase apps (about two weeks)

Started 2026-12-12 (commit `3fb54285`): `security_agents/checks/supabase_static.py` runs on the
orchestrator's "no testable surface" path, so these apps now get suspected findings instead of
nothing. Tested on fixtures and through the real backend; not yet run on a real customer repo.
Before this, the seven agents were skipped entirely for such repos (`no HTTP entry points in
snapshot index`), so the owner got only the functional review.

- Static checks that need no running app, so they work on exactly the repos that are
  unsupported today:
  - tables created in `supabase/migrations/*.sql` without `enable row level security`;
  - policies that allow everyone (`using (true)`) on tables with user data;
  - the `service_role` key, or any secret-looking `VITE_*` / `NEXT_PUBLIC_*` variable,
    reachable from browser code;
  - storage buckets created as public.
- Each check is a deterministic tool with a fixture repo and tests, owned by Scout
  (`security-agents/`). Findings stay "flagged" until Phase 2 proves them.
- A one-page plain report: what is exposed, who could reach it, how bad it is.
- **Exit test:** run against three real public Lovable/Bolt-style repos we are allowed to
  test (our own or with written consent). Every finding is hand-checked; report false positives.

### Phase 2 — fix pull request with proof (about two weeks)

Started 2026-12-12 (commit `a4bb8a47`): `security_agents/checks/supabase_fix.py` drafts the RLS
migration and proves it on an empty Postgres with Supabase's roles (tested on embedded Postgres
with our own fixtures). Not done: running the proof inside the assessment sandbox (repository SQL
is untrusted and must never run on a worker host), the owner approval step, and delivery as a PR.

- For missing row-level security: Patch writes a migration that enables it and adds an
  owner-only policy. Verify applies the migrations to a throwaway Postgres in the sandbox
  and shows that the anonymous role can no longer read another user's rows, while the owner
  still can.
- The PR body says what was exposed, what changed and the test that proves it.
- **Exit test:** on a fixture app, the finding goes from flagged to confirmed to fixed, and the
  fix PR's tree matches the diff Verify tested (the same standard as C9).

### Is it useful? Competitor check and demo (2026-12-13)

[COMPETITOR_CHECK.md](COMPETITOR_CHECK.md): finding the classic Supabase holes is free elsewhere
(Supabase's Security Advisor, Lovable and Bolt scans), so it is not Ari's edge. The edge is a fix
proven to block strangers while owners keep access, delivered as a migration in a pull request,
on every push, whatever tool wrote the code. Demo on a Lovable-style app:
[DEMO_REPORT.md](../../examples/vibe-notes-supabase/DEMO_REPORT.md).

Later the same day: an outside-in check of the live site (owner-verified only) became the demo's
headline, and the competitor table gained a "just ask ChatGPT" column. What makes Ari hard to
copy, and which parts exist: [DEFENSIBILITY.md](DEFENSIBILITY.md).

### Ongoing checks (2026-12-12, on Adam's instruction)

Checks are meant to repeat: on connect, on every push (migrations, rules and config get a full
re-check without waiting), and daily against the live Supabase project (built, switched off
until customers can grant read access). What triggers a check, what was built and the
read-access design: [ONGOING_SCANNING.md](ONGOING_SCANNING.md).

### Phase 3 — runaway bill watch (after Phase 2)

- The owner connects read-only billing or usage access for one vendor first (choose from
  Vercel, Supabase or OpenAI/Anthropic, by what the first five users actually run).
- Ari alerts when daily spend breaks a cap the owner set, or jumps far above its usual level.
  Read-only: Ari never changes the customer's plan or keys.
- **Exit test:** a controlled usage spike on our own account raises one alert within the
  polling window, and no alert fires on a normal day.

### Phase 4 — launch to five users

- Landing page and pricing rewritten around the one job; Founder plan stays at $49.99.
- Five real users through onboarding, the first two with us watching but not helping.
- Re-sign the launch decision (GO or NO-GO) against these five, not the October rehearsal.

## Open decisions for Adam

1. Turn off, or slow to daily, the "Adam RL-defense keeper" scheduled task.
2. Supabase first, or Firebase too? Firestore rules support already exists (ADR-0023), so
   Firebase checks are cheaper but the market leans Supabase.
3. Which vendor the bill watch starts with.
4. Who on the team owns Phase 1 (Scout checks live in Alan's `security-agents/`).
5. Drop the unused Live Defense, RL and incident tables (a production data change, so yours).
6. `CLAUDE.md`, `AGENTS.md` and `team-prompts/` still route RL and Live Defense work to the
   specs. Retire the RL engineer role (`docs/prompts/06_RL_ENGINEER.md`) or keep it?
