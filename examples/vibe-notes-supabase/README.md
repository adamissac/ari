# vibe-notes-supabase

A notes app laid out like a Lovable export (Vite + React + Supabase), built to show what Ari does
for an AI-built app. It is never deployed and holds no real keys (`.env.example` is empty).

Planted holes (each marked `PLANTED HOLE` in the source):

1. `public.notes` never had row-level security turned on.
2. `public.profiles` has an update policy whose condition is `true`.
3. The `invoices` storage bucket is public.
4. `src/lib/admin.ts` reads the service-role key through a `VITE_` variable, which ships it to
   the browser.

Run the demo and rewrite [DEMO_REPORT.md](DEMO_REPORT.md):

```sh
VIBE_DEMO_REPORT=examples/vibe-notes-supabase/DEMO_REPORT.md uv run pytest backend/tests/test_vibe_demo.py
```
