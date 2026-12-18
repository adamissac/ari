# Ari: the plan to a billion-dollar company

Written 2026-12-18 for Adam. Honest by design: every number below is an **estimate** with its
assumptions shown, every capability is marked **Today** (in `main`, with tests), **Branch**
(built, not merged) or **Planned** (not built). There are no customers, revenue, quotes or
partnerships yet, and this document does not pretend otherwise.

Evidence it draws on: [PIVOT_AI_BUILT_APPS.md](../planning/PIVOT_AI_BUILT_APPS.md),
[COMPETITOR_CHECK.md](../planning/COMPETITOR_CHECK.md),
[DEFENSIBILITY.md](../planning/DEFENSIBILITY.md),
[the demo report](../../examples/vibe-notes-supabase/DEMO_REPORT.md).

## 1. The problem, and who has it

AI app builders (Lovable, Bolt, v0, Cursor, Claude Code) let a person with no security
background ship a real app with real users in an afternoon. The backend is very often Supabase,
and the defaults the AI writes leave the door open: row-level security off, policies that let
everyone in (`using (true)`), public storage buckets, the service-role key bundled into the
browser. The owner cannot tell, because the app works. The first person to notice is usually a
stranger reading the data.

**Who:** solo founders and two-to-ten person teams shipping an AI-built app to real users, with
no security engineer. Second ring: agencies and freelancers who build these apps for clients and
carry the blame when one leaks.

**What they want:** not a scanner report. They want to know, in plain words, *what can a
stranger see*, and a fix they can merge without breaking the app.

## 2. Market size (estimates, not data)

Bottom-up, because top-down "AppSec is $X billion" numbers say nothing about this buyer.

| Assumption | Low | Mid | High |
|---|---|---|---|
| People shipping a public AI-built app with a real backend, worldwide, end of 2027 | 1M | 3M | 6M |
| Share who will pay for a safety net once they have users | 5% | 8% | 12% |
| Paying accounts | 50k | 240k | 720k |
| Blended price per account per month (see §6) | $60 | $85 | $110 |
| **Annual revenue pool for the wedge** | **$36M** | **$245M** | **$950M** |

Expansion ring (planned, §4): the same buyers plus small software companies whose code is
mostly AI-written, buying auth, payments, secrets, cost and compliance checks. If it doubles
the price per account and adds a third more accounts, the mid case is roughly **$650M a year**.

**What "billion dollar" means here:** at a 10x revenue multiple, a $1B company needs about
**$100M ARR**. At $85 a month blended that is about **98,000 paying accounts**
(100,000,000 / (85 × 12) ≈ 98,000), about 40% of the mid-case wedge. Hard, not fantasy.
Every input above is a guess to be replaced by measured conversion from §7.

## 3. Why now

- AI builders turned "can't code" into "shipped to production" in under two years; the number of
  apps with real user data and no reviewer is growing faster than security tooling for them.
- The holes are repetitive and mechanical (the same four Supabase mistakes), so checks and fixes
  can be deterministic, cheap and proven, not opinions.
- Chat models now *read* code well, which makes reading a commodity. Value moves to what a chat
  model cannot do: touch the live app, run proofs, open the PR, watch every push.

## 4. Wedge, then expansion

**Wedge: Supabase leaks in AI-built apps.**

| Step | Status |
|---|---|
| Connect a GitHub repo; full check on connect, re-check on every push, full re-check when migrations, rules or config change | Today |
| Plain-words findings: RLS off, always-true policies, public buckets, service-role key in the browser | Today |
| **Fix it**: draft the migration, prove it on a throwaway database with two test users (strangers lose access, owners keep theirs), open one pull request | Today (needs a separate proof database and the GitHub App's PR permission in production) |
| **Proven fixed** after the next push's check no longer finds it | Today |
| Outside-in live check of an owner-verified site: what a stranger actually reads, with counts | Today, behind the `live_check` flag (off) pending security review |
| Daily read of the live Supabase project for dashboard-made changes | Built, off until customers can grant read access |
| Cost watch for runaway cloud and AI bills | Branch (`codex/cost-watch`), not merged |
| Fixes for public buckets and a leaked service key | Planned (today Ari explains them in plain words) |

**Expansion: the production safety net for AI-built software** (all Planned), in this order,
each chosen because the buyer already has the problem and the same "stranger's view, proven
fix, one PR" loop applies:

1. **Firebase / Firestore rules** (checks exist in `security-agents/` for the older pipeline;
   need the same Fix it path).
2. **Auth**: missing ownership checks on API routes, open admin pages, weak session settings.
3. **Payments**: Stripe webhooks without signature checks, prices set by the client.
4. **Secrets**: keys in the bundle or the repo, with rotation steps.
5. **Cost runaways**: from the cost-watch branch to alerts and caps.
6. **Compliance evidence**: the proof records turned into a dated report a founder can send to a
   customer or an auditor (SOC 2 readiness questions, data-exposure history).

## 5. Moat (and what is real today)

1. **Proof on a throwaway database.** Nobody else in the competitor table proves a fix keeps
   owners working *and* locks strangers out. Today.
2. **Fixes as pull requests, every push.** Lives in the developer's workflow, works whatever tool
   wrote the code. Today.
3. **The live answer.** "A stranger read 3 users' emails" beats "RLS might be off". Today behind a
   flag; the single most persuasive thing Ari shows.
4. **Data from every check.** Which builder templates ship which holes, which "fixes" leave data
   open, which column names hold personal data. Planned; needs users. The only moat that compounds.
5. **Distribution through builders and Supabase.** A builder integration or marketplace listing
   would put Ari at the moment of publish. Planned; contacting them is Adam's call.

Honest limit: finding the classic two holes is **not** a moat. Supabase's free Security Advisor
and the builders' own scans do it. Lead with the proof and the live answer, never with "we find
holes".

## 6. Business model and pricing

Subscription per workspace, keeping the owner's current price points (proposals; nothing can be
bought yet). The unit the buyer understands is **apps watched** (connected repositories). Every
plan checks every push and proves every fix with no limit: those checks are deterministic and
cheap. **Deep checks** (the seven-agent sandbox assessment, which spends model time) are metered.

| Plan | Price | Includes | Who | Why this price |
|---|---|---|---|---|
| Founder | $49.99/mo | 1 app, 7 deep checks | One app with first users | Less than one hour of a security contractor; about what the builder subscription it protects costs |
| Growth (recommended) | $129.99/mo | 5 apps ($26.00 each), 20 deep checks | A team shipping weekly, or a few apps | Where most revenue should land |
| Scale | $359.99/mo | 20 apps ($18.00 each), 60 deep checks | Agencies and multi-app teams | Per-app price falls as they add client apps |
| Enterprise | Custom | Custom | Companies needing reports, two-person approvals, written scope | SARIF, standards mapping, audit trail already exist |

**Open decision for Adam:** a free first check ("see what a stranger can see", no Fix it) as the
top of the funnel. It costs little (deterministic checks, no model call on the Supabase path) and
the live answer is the best sales pitch Ari has. Recommended, not decided.

Blended $85/mo assumes 70% Founder, 25% Growth, 5% Scale by count (0.70 × 49.99 + 0.25 × 129.99 + 0.05 × 359.99 ≈ $85.49), before any Enterprise deals.

## 7. Go to market: the first 100 paying users

Where they are: Lovable, Bolt and Supabase Discords and forums; r/lovable, r/Supabase,
r/SideProject, Indie Hackers; X/Bluesky build-in-public threads; Product Hunt launches of
AI-built apps; freelancers on Upwork/Contra who build Lovable apps for clients.

1. **Free stranger's-view check** on any owner-verified site, with a shareable result (planned).
2. **Content from real, anonymised patterns** ("the 4 holes AI builders ship"), each ending in
   "Check my app". No naming of anyone's app without consent.
3. **Founder-led onboarding** of the first 20 users by hand; every failure becomes a fix.
4. **Agency program**: one workspace, many client repos, a proof report per client (planned).
5. **Partnerships** (builders, Supabase marketplace): only after the numbers in §8 hold; Adam's call.

## 8. Metrics that prove it is working

| Metric | Why | Target by day 90 |
|---|---|---|
| Time to first finding (connect → first plain-words result) | Activation | Under 5 minutes, median |
| Fix it → PR opened rate | Does the core loop work on real repos | Over 70% of fixable findings |
| **Weekly fixes merged** | The north star: real exposure closed | Growing week over week |
| **Proven-fixed rate** (merged fixes confirmed by the next check) | Proof is the product | Over 95% |
| Free check → paid | Willingness to pay | Measure first; assume 5% |
| Logo churn at 60 days | Is ongoing watching valued | Under 5% a month |

## 9. Risks and kill criteria

| Risk | Mitigation |
|---|---|
| Builders and Supabase make the defaults safe | Good for users; Ari moves up to auth, payments, cost and proof reports. Watch their changelogs monthly. |
| "Good enough" free scans | Lead with proof and the live answer, which free scans do not offer. |
| A fix breaks a customer's app | Proof before PR, never auto-merge, plain "not included" list in every PR. |
| Live check misused against someone else's site | Ownership token, egress guard, security review before the flag goes on. |
| Small team, wide surface | Ship the wedge only until §8 holds. |

**Kill or pivot if**, after 90 days of real users: fewer than 30% of connected repos with a
fixable finding merge an Ari PR; or free-to-paid stays under 1% across 500 checks; or the
proven-fixed rate is under 80%.

## 10. 30 / 60 / 90 days

**Days 1–30: make the loop real in production.** Provision the separate proof database and the
GitHub App PR permission; finish the live-check security review and turn the flag on; merge the
cost watch after review; instrument the five metrics in §8; onboard 10 hand-held users.

**Days 31–60: the free check and the first revenue.** Ship the free stranger's-view check with a
shareable result; add fixes for public buckets and the service-role key (rotation steps); turn on
billing for the plans above (Adam approves the provider and spend); target 25 paying accounts.

**Days 61–90: prove it scales past us.** Agency workspace and per-client proof report; Firestore
Fix it path; first content from anonymised check data; decide on partnership outreach with the §8
numbers in hand. Target 100 paying accounts, or apply the kill criteria honestly.
