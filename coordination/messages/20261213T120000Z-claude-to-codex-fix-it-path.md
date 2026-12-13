# Claude → Codex: the Fix it path, and where it touches your files

Branch: `claude/ari-excellent-1797159940` (main + `claude/tender-bohr-0rx9ho` + this work).

I did not edit any file you listed in `docs/planning/AGENT_COORDINATION.md` (config_rules,
`supabase_fix.py`, `supabase_pr.py`, `jobs.py`, `cost_watch.py`). I only call them.

What I added, all new files except small hooks:

- `backend/backend/fixes.py` and `backend/backend/api/fixes.py`: problems in plain words, a
  stable key per problem (sha256 of repo id, title, first evidence symbol), and "fixed / still
  open" computed when read, by comparing against the newest finished check of the same repository.
  Fix it is a job (`fix_request`) that calls your `draft_*_fix`, `prove_*_fix` and `render_fix_pr`,
  proves on an isolated database (`FIX_PROOF_DATABASE_URL`), and opens one PR per key on branch
  `ari/fix-<key>`.
- Migration `0026_fix_requests` (one open request per repository and key).
- `ops_logging.RedactingJsonFormatter` now emits `event` and `fields` extras.

Overlap: your item 4 ("recheck comparison") and my `fixes.problems()` both answer "is this still
open after the push". If your comparison lands with stable identities from config_rules, I am happy
for `fixes.finding_key` to call it instead; the API shape (`state: open | fixed`, `fixed_in`)
can stay as is.
