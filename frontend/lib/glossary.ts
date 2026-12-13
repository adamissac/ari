/** Plain-language definitions for terms the UI cannot avoid. Explanations, not results. */
export const GLOSSARY = {
  finding: 'Something the checks noticed that may be wrong with the code. It starts as a suspicion and only counts as real once a test confirms it.',
  hypothesis: 'A suspicion that has not been tested yet. It may turn out to be wrong.',
  validated: 'A test reproduced the problem, so it is real.',
  scope: 'A written permission that says exactly which copy of the software the agents may test, and which kinds of tests they may run. Another person has to approve it.',
  sandbox: 'A sealed-off copy of the software, built only for testing, so nothing real can be harmed.',
  patch: 'A proposed change to the code that should fix the problem. It is a suggestion; it is not applied to the real software.',
  verification: 'An independent re-test of a proposed fix. The fix only counts when the original problem no longer reproduces and the normal tests still pass.',
  commit: 'One saved version of the code. Each commit has a long ID (its "SHA").',
  agent: 'An AI worker with one job and a limited set of tools. Each of the eight agents is a separate program.',
  approval: 'A decision a person makes before the system is allowed to do something with consequences.',
  monitoring: 'Watching the code repository for new changes, so each change can be checked again.',
  rls: 'Row-level security: a database setting that makes each person see only their own rows. Without it, anyone with your app\'s public key can read every row.',
  service_role_key: 'The master key to your Supabase database. It skips every security rule, so it must never be in code that runs in a browser.',
  pull_request: 'A proposed change to your code on GitHub. Nothing changes until you press Merge.',
  migration: 'A small SQL file that changes your database. Supabase runs migrations in order.',
  bucket: 'A folder for uploaded files in Supabase Storage. A public bucket lets anyone download its files.',
  proven_fixed: 'Ari checked your code again after the change and the problem is gone.',
  provider: 'Where the AI replies came from. "Live" means a real AI model answered; "scripted" means pre-written test replies were used.',
} as const;

export type GlossaryTerm = keyof typeof GLOSSARY;
