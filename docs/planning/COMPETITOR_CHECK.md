# What vibe-coders already get for free, and where Ari is different

Written 2026-12-13 for Adam's question "is this useless?". Sources are listed at the end; several
are third-party blogs (some sell competing scanners), so treat their claims about other tools'
gaps with care. Ari's column is from running it on
[`examples/vibe-notes-supabase`](../../examples/vibe-notes-supabase/DEMO_REPORT.md).

## The table

✓ catches it · ~ partly or sometimes · ✗ no · ? not confirmed by a source I could find

| | Lovable security scan | Supabase Security Advisor | Bolt security audit | Cursor Bugbot / security review | Ari (this branch) |
|---|---|---|---|---|---|
| **Table with row-level security off** | ✓ quick scan at publish | ✓ lint 0013, ERROR | ✓ (built on the Advisor) | ~ an AI review may notice it in a PR | ✓ from the migrations in the repo |
| **Write policy that lets everyone in (`using (true)`)** | ✓ "access rules that let everyone through" | ✓ always-true check, INSERT/UPDATE/DELETE | ✓ (built on the Advisor) | ~ | ✓ |
| **Service-role key shipped to the browser** | ~ "keys and passwords" checks; blocks pasted private keys; deeper with the paid Wiz connector | ✗ looks at the database only | ✗ database only | ~ | ✓ by variable name or the key's role |
| **Public storage bucket** | ? | ~ only when the bucket also allows listing | ? | ? | ~ only when the bucket is created in a migration, not in the dashboard |
| **Change made in the dashboard, not in code** | ~ scans the connected project | ✓ reads the live database | ✓ | ✗ | ✗ today (daily live check built, off until customers can grant read access) |
| **Drafts a fix** | ✓ AI "try to fix" | ✗ links to docs | ✓ "Ask Bolt to fix" | ✓ suggestions / autofix | ✓ a migration file |
| **Proves the fix: strangers lose access, owners keep theirs** | ✗ | ✗ | ✗ | ✗ | ✓ on a throwaway database with two test users |
| **Fix arrives as a reviewed pull request** | ✗ edits in the builder | ✗ | ✗ edits in the builder | ✓ in a PR | ~ the PR is written and proven; opening it on GitHub is not wired yet |
| **Re-checks on every change** | ✓ quick scan each publish | ✗ when you open it, or the CLI | ✗ open it again after each change | ✓ every PR | ✓ every push, with a full re-check for migrations, rules and config |
| **Works whatever tool wrote the code** | ✗ Lovable only | ✓ any Supabase project | ✗ Bolt only | ✗ Cursor | ✓ any GitHub repo with Supabase migrations |
| **Price to the user** | included | free | included | paid add-on | not set |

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
- **No edge yet:**
  - the dashboard-made exposures;
  - public buckets created by clicking;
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
