# Reviewing an Ari repair

A founder deciding whether to merge needs to know who keeps access, what stays
public and which app screens might break. The [demo](../../examples/vibe-notes-supabase/DEMO_REPORT.md)
shows why. Both migrations pass their tests, yet anyone can still read profiles.
An edit restriction alone cannot make those profiles private.

## Design decisions

- [GitHub's code scanning guidance](https://docs.github.com/en/code-security/code-scanning/managing-code-scanning-alerts/resolving-code-scanning-alerts)
  asks reviewers to confirm a fix actually resolves the issue before merging. Show the
  specific permission that changed. Keep a read warning visible when a write fix passes.
- [GOV.UK's details guidance](https://design-system.service.gov.uk/components/details/)
  reserves disclosure for information only some readers need. Keep skipped fixes,
  remaining access and the review decision visible. Move counts, paths and checksums
  into one [GitHub disclosure](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/organizing-information-with-collapsed-sections).
- [GOV.UK's warning guidance](https://design-system.service.gov.uk/components/warning-text/)
  reserves warnings for important consequences. Call out remaining public data in
  words. Avoid a green site-wide verdict based on a local test.

## How to validate with founders

Show the report below on a phone with the test details closed. Ask whether a visitor
can read profiles, whether one account can edit another's notes, and what needs review
before merging. Record the first answer and whether they had to expand the evidence.
If someone infers that the live app has changed, revise the summary before adding more UI.
This is a proposed usability test. The evidence below comes from Postgres, not a user study.

## Example from the notes app

Generated from the demo migrations, with a fresh local database for each fix.

## What changes

Ari tested each change separately on a temporary database with two accounts. Your live database is unchanged.

- `public.notes` — Both users could read, create, edit and delete only their own rows.
- `public.profiles` — Only owners could edit their rows. **Still public.** Visitors could still read rows without signing in.

**Before merging**

- Confirm that visitors should see the public rows, including any personal fields.
- Check shared lists and admin screens that need access to other users' rows.

<details>
<summary>See before-and-after tests and migration checksums</summary>

Counts show rows affected before → after. Each write was rolled back. Each account owned one test row.

### `public.notes`

Visitor reads fell from 2 to 0 rows.

| Who and whose rows | Create | Edit | Delete |
|---|---|---|---|
| Visitor | 2 → 0 | 2 → 0 | 2 → 0 |
| Alice, own | 1 → 1 | 1 → 1 | 1 → 1 |
| Alice, Bob's | 1 → 0 | 1 → 0 | 1 → 0 |
| Bob, own | 1 → 1 | 1 → 1 | 1 → 1 |
| Bob, Alice's | 1 → 0 | 1 → 0 | 1 → 0 |

- Rows visible to Alice by owner — Alice, Bob → Alice
- Rows visible to Bob by owner — Alice, Bob → Bob

Migration `supabase/migrations/20250302090001_ari_enable_rls_notes.sql`

SQL checksum (SHA-256) `5a9464e700c95512dbccb7997f9282b2986816e909b52b13307bc40ad83b61ac`

### `public.profiles`

Visitor reads stayed at 2 rows.

| Who and whose rows | Create | Edit | Delete |
|---|---|---|---|
| Visitor | 0 → 0 | 2 → 0 | 0 → 0 |
| Alice, own | 0 → 0 | 1 → 1 | 0 → 0 |
| Alice, Bob's | 0 → 0 | 1 → 0 | 0 → 0 |
| Bob, own | 0 → 0 | 1 → 1 | 0 → 0 |
| Bob, Alice's | 0 → 0 | 1 → 0 | 0 → 0 |

- Rows visible to Alice by owner — Alice, Bob → Alice, Bob
- Rows visible to Bob by owner — Alice, Bob → Alice, Bob

Migration `supabase/migrations/20250302090002_ari_owner_policies_profiles.sql`

SQL checksum (SHA-256) `e74302d3d3b2c46b33d2d637579190cac3c1654a60cb9be6eec913a029c08ede`

Checked against commit `13171f9ee0dc82a66257c1e9e23d7f61f61ad8b4`. If the SQL changes, run the proof again.

</details>
