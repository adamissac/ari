# What vibe-coders already get for free, and where Ari is different

Written 2026-12-13 for Adam's question "is this useless?", and extended the same day with a "just ask ChatGPT" column. Sources are listed at the end; several
are third-party blogs (some sell competing scanners), so treat their claims about other tools'
gaps with care. Ari's column is from running it on
[`examples/vibe-notes-supabase`](../../examples/vibe-notes-supabase/DEMO_REPORT.md).

## The table

✓ catches it · ~ partly or sometimes · ✗ no · ? not confirmed by a source I could find

| | Lovable security scan | Supabase Security Advisor | Bolt security audit | Cursor Bugbot / security review | Just ask ChatGPT / Claude (paste the code) | Ari (this branch) |
|---|---|---|---|---|---|---|
| **Table with row-level security off** | ✓ quick scan at publish | ✓ lint 0013, ERROR | ✓ (built on the Advisor) | ~ an AI review may notice it in a PR | ✓ if you paste the migration | ✓ from the migrations in the repo |
| **Write policy that lets everyone in (`using (true)`)** | ✓ "access rules that let everyone through" | ✓ always-true check, INSERT/UPDATE/DELETE | ✓ (built on the Advisor) | ~ | ✓ if you paste it | ✓ |
| **Service-role key shipped to the browser** | ~ "keys and passwords" checks; blocks pasted private keys; deeper with the paid Wiz connector | ✗ looks at the database only | ✗ database only | ~ | ✓ if you paste the file that reads it | ✓ by variable name or the key's role |
| **Public storage bucket** | ? | ~ only when the bucket also allows listing | ? | ? | ~ only if it was made in SQL you paste | ~ in code: only when made in a migration; live: ✓ lists and downloads |
| **Personal data in a table that is public on purpose** (`select using (true)` on `profiles`, which holds emails) | ? | ✗ SELECT policies are excluded from the always-true check | ✗ | ? | ~ may spot it if you paste both the table and the policy, and ask | ✓ live check reads the rows and names the columns |
| **What is actually exposed on the live site, with counts** | ✗ | ✗ lints settings, never reads your data as a stranger | ✗ | ✗ | ✗ cannot call your project; it guesses from code | ✓ outside-in check, owner-verified sites only (built and in the demo; not yet in the product) |
| **Change made in the dashboard, not in code** | ~ scans the connected project | ✓ reads the live database | ✓ | ✗ | ✗ never sees the dashboard | ~ the live check sees the effect for every table the site's JavaScript uses; the daily read-access check is built but off |
| **Drafts a fix** | ✓ AI "try to fix" | ✗ links to docs | ✓ "Ask Bolt to fix" | ✓ suggestions / autofix | ✓ | ✓ a migration file |
| **Proves the fix: strangers lose access, owners keep theirs** | ✗ | ✗ | ✗ | ✗ | ✗ says it works; runs nothing | ✓ on a throwaway database with two test users, then again on the live site |
| **Fix arrives as a reviewed pull request** | ✗ edits in the builder | ✗ | ✗ edits in the builder | ✓ in a PR | ✗ you copy it in (Claude Code or Codex can open one if you ask) | ~ the PR is written and proven; opening it on GitHub is not wired yet |
| **Re-checks on every change** | ✓ quick scan each publish | ✗ when you open it, or the CLI | ✗ open it again after each change | ✓ every PR | ✗ only when you remember to ask | ✓ every push, with a full re-check for migrations, rules and config |
| **Works whatever tool wrote the code** | ✗ Lovable only | ✓ any Supabase project | ✗ Bolt only | ✗ Cursor | ✓ | ✓ any GitHub repo with Supabase migrations |
| **Price to the user** | included | free | included | paid add-on | the chat plan you may already pay for | not set |

## Why not just ask ChatGPT?

Honestly: for **reading the code**, a good chat model does about as well as Ari's static checks.
Paste the migrations and it will tell you RLS is off, the update policy is `using (true)`, and
the `VITE_` service-role key ships to the browser. It will write a plausible fix. If Ari's pitch
were "we read your code and find holes", a $20 chat plan would replace it.

What a chat model cannot do, however good it gets, because it is about *access and execution*,
not intelligence:

1. **It never sees your live project.** It sees what you paste, not what is deployed. Migrations
   can be unapplied, policies changed in the dashboard, a bucket made public by a click. Ari's
   outside-in check asks the live site, as a stranger, and reports what came back: "3 users'
   emails", with redacted samples. In the demo, the emails leak through a `select using (true)`
   policy that looks deliberate in code; only the live answer shows it is a leak.
2. **It cannot prove its fix.** It says "this works". Ari runs the fix on a throwaway database
   with two test users and shows the before and after counts, then runs the live check again.
   An over-tight fix breaks the app; an over-loose one (the common `using (true)` "fix") leaves
   the data open. Only executing it tells you which.
3. **It does not watch.** You have to remember to ask, and paste the right files. Ari re-checks
   on every push and fully on every migration or config change.
4. **It does not know which file matters.** You paste what you think is relevant. Ari walks the
   whole repo and the shipped JavaScript.

So the line to use is: *ChatGPT tells you what might be wrong. Ari shows you what a stranger
actually got, fixes it in a pull request with proof, and checks again on every push.*

## Verdict

- **Finding the two classic holes is not an edge.** Row-level security off and always-true write
  policies are caught for free by Supabase's Security Advisor. Lovable and Bolt surface the same
  checks inside their builders. The Advisor also sees changes made in the dashboard, which Ari
  does not until the daily live check is switched on. Pitching Ari as "finds what's exposed"
  competes with a free tool and loses.
- **Ari's real edge is narrow and specific: a fix you can merge without fear.** No other tool
  shows that its fix blocks strangers *and* still lets each owner read and change their own
  rows. The Advisor gives docs and Lovable or Bolt edit the database through an AI chat. Ari
  delivers a migration in a pull request, with the before and after counts in the description.
  This matters because the usual way people "fix" the RLS warning is a `using (true)` policy,
  which keeps the app working and leaves the data open. Over-tight fixes break the app the
  other way.
- **Second edge: one checker across tools, on every push.** People who build with Cursor or
  Claude Code against Supabase get no builder scan at all. Ari also catches the service-role key
  in the browser, which database-only advisors cannot see.
- **Third edge (new): the live answer.** The outside-in check reports what a stranger actually
  read from the deployed site, with counts. Nobody in the table does this for vibe-coders, and
  it is the one result a chat model cannot produce. It is built and runs in the demo; it is not
  yet in the product (needs the verification step in onboarding and an egress review).
- **No edge yet:**
  - dashboard-made exposures on tables the site's JavaScript never names;
  - opening the PR on GitHub, which is still to be wired;
  - anything beyond Supabase.

**So:** not useless, but the pitch has to change from "we find holes" to "we fix them safely,
with proof, in your repo, every push". The best first users are teams on Cursor or Claude Code
with Supabase, not Lovable users who already get a scan at publish.

## Sources

- Lovable docs: [Security](https://docs.lovable.dev/features/security),
  [Security center](https://docs.lovable.dev/features/security-center);
  [Lovable blog: secure vibe coding](https://lovable.dev/blog/secure-vibe-coding)
- [DEV: Lovable's security scan passed, 5 ways your data can still be exposed](https://dev.to/life_admin_pilot/lovables-security-scan-passed-here-are-5-ways-your-supabase-data-can-still-be-exposed-2ii1)
- Supabase: [Advisors docs](https://supabase.com/docs/guides/observability/advisors),
  [splinter lint 0013](https://supabase.github.io/splinter/0013_rls_disabled_in_public),
  [Storage access control](https://supabase.com/docs/guides/storage/security/access-control)
- [GuardLayer: Supabase Security Advisor, every warning explained](https://www.guardlayer.io/blog/supabase-security-advisor)
- [Bolt for Teams announcement (security audit)](https://bolt.new/blog/build-together-with-enhanced-team-features);
  [Bolt + Supabase security patterns](https://vibeappscanner.com/bolt-supabase-security)
- Cursor: [Bugbot docs](https://cursor.com/docs/bugbot),
  [Security agents](https://cursor.com/blog/security-agents)
