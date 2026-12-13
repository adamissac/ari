# Demo: Ari on a typical AI-built Supabase app

**App:** `examples/vibe-notes-supabase`, a notes app laid out like a Lovable export (Vite + React +
Supabase), with four holes planted on purpose. **Run:** the real Ari API, worker and Postgres,
from connecting the repository to the fix pull request, in 1 s. No AI model
was called for this app; every result below comes from deterministic checks and executed SQL.
Regenerate with `VIBE_DEMO_REPORT=examples/vibe-notes-supabase/DEMO_REPORT.md uv run pytest
backend/tests/test_vibe_demo.py`.

## 1. What Ari found (4 of 4 planted holes)

| Finding | Where |
|---|---|
| A policy lets any user change rows in public.profiles | `supabase/migrations/20250301120000_a1b2c3d4-notes.sql` line 21 |
| Row-level security is off for public.notes | `supabase/migrations/20250301120000_a1b2c3d4-notes.sql` line 3 |
| Storage bucket 'invoices' looks public | `supabase/migrations/20250302090000_e5f6a7b8-storage.sql` line 3 |
| The Supabase service-role key is exposed to the browser as VITE_SUPABASE_SERVICE_ROLE_KEY | `src/lib/admin.ts` line 7 |

All four are labelled **Suspected**: found by reading the code, not yet tried against a live
database.

## 2. The fix, proven on a throwaway database

Ari applied the app's own migrations to an empty Postgres with Supabase's roles, added two test
users with one row each, and tried the same actions before and after its fix.

| Table | Stranger reads rows | Stranger changes rows | User changes another user's row | Owner can still change their own |
|---|---|---|---|---|
| `public.notes` | 2 → 0 | 2 → 0 | 1 → 0 | yes |
| `public.profiles` | 2 → 2 | 2 → 0 | 1 → 0 | yes |

Strangers lose access; owners keep theirs. Public profile reads, which the app asked for, still
work.

## 3. The pull request Ari would open

**Ari: lock down public.notes, public.profiles** (branch `ari/lock-down-notes-profiles`)

`supabase/migrations/20250302090001_ari_enable_rls_notes.sql`

```sql
-- Added by Ari: public.notes had row-level security off, so anyone with the
-- project's public anon key could read and change every row.
-- Each signed-in user can now reach only rows whose user_id is their own id.
alter table public.notes enable row level security;

create policy "notes: owners read" on public.notes
  for select to authenticated using ((select auth.uid()) = user_id);
create policy "notes: owners insert" on public.notes
  for insert to authenticated with check ((select auth.uid()) = user_id);
create policy "notes: owners update" on public.notes
  for update to authenticated using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy "notes: owners delete" on public.notes
  for delete to authenticated using ((select auth.uid()) = user_id);
```

`supabase/migrations/20250302090002_ari_owner_policies_profiles.sql`

```sql
-- Added by Ari: these policies on public.profiles allowed the change for every row,
-- so any user could edit anyone's data. Each now applies only to rows whose id
-- is the signed-in user's id.
drop policy "Users can update profiles" on public.profiles;
create policy "Users can update profiles" on public.profiles
  for update to authenticated using ((select auth.uid()) = id) with check ((select auth.uid()) = id);
```

The pull request was **rendered, not opened**: the demo has no GitHub repository, and opening a
real one needs the Ari GitHub App installed on it. Wiring these fixes into Ari's GitHub delivery
is the next step.

## 4. After the merge

A re-check of the app with both migrations applied finds no open table or open policy. Left for
a person, with the reason:

- **Service-role key in the browser** (`src/lib/admin.ts`): rotate the key in Supabase now and
  move the admin query to an Edge Function. No migration can fix a leaked key.
- **Public `invoices` bucket**: make it private and serve files through signed URLs. Ari does not
  change this itself, because it breaks any public file link the app already shares.

Still open after the fix: the public invoices bucket, the service-role key in the browser.
