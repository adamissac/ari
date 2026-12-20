const NEXT: Record<string, string> = {
  hypothesis: 'Probe has not confirmed this yet.',
  validated: 'A person can approve a candidate fix. Nothing is changed until then.',
  diagnosed: 'A remediation plan is recorded. A person still has to approve a candidate fix.',
  patch_proposed: 'Review the candidate patch. It has not been independently accepted.',
  verified: 'Independent tests accepted the candidate. It has not been merged or deployed.',
  patch_rejected: 'Verify did not accept the patch.',
  unresolved: 'The check did not produce an accepted fix.',
  hardened: 'A hardening note was recorded after verification.',
  accepted_risk: 'An owner recorded a decision to leave this unfixed.',
  closed: 'This finding is closed.',
  refuted: 'The check did not confirm the issue.',
  inconclusive: 'The check was inconclusive.',
  needs_recheck: 'A later change may have made this result stale.',
};

export interface StoryInput {
  title: string;
  status: string;
  severityRationale: string | null;
  validationOutcome: 'confirmed' | 'refuted' | 'inconclusive' | null;
  patchRationale: string | null;
  verification: 'accepted' | 'rejected' | null;
}

export function findingStory(input: StoryInput): { label: string; text: string }[] {
  const how = input.validationOutcome === 'confirmed'
    ? 'An approved test reproduced the issue.'
    : input.validationOutcome === 'refuted'
      ? 'An approved test did not reproduce the issue.'
      : input.validationOutcome === 'inconclusive'
        ? 'An approved test was inconclusive.'
        : 'No validation result was recorded.';
  const worked = input.verification === 'accepted'
    ? 'Independent tests accepted the candidate fix.'
    : input.verification === 'rejected'
      ? 'Independent tests rejected the candidate fix.'
      : 'Independent verification has not recorded a verdict.';
  return [
    { label: 'The problem', text: input.title },
    { label: 'Why it matters', text: input.severityRationale ?? 'No impact statement was recorded.' },
    { label: 'How we know', text: how },
    { label: 'What we changed', text: input.patchRationale ?? 'No candidate patch was recorded.' },
    { label: 'Did it work?', text: worked },
    { label: 'What happens next?', text: NEXT[input.status] ?? 'No next step is recorded for this status.' },
  ];
}

/** GitHub repo for source links: the assessment's own repository (contracts 0.11), else one
 * project repo, else the assessment scope's only target. Never a guess among several. */
export function repoFullNameForEvidence(
  repos: readonly { id: string; full_name: string }[],
  scopeTargets: readonly { repo_id: string }[] | null,
  assessmentRepoId: string | null = null,
): string | undefined {
  if (assessmentRepoId) {
    const own = repos.find(repo => repo.id === assessmentRepoId);
    if (own) return own.full_name;
  }
  if (repos.length === 1) return repos[0]?.full_name;
  if (!scopeTargets) return undefined;
  const ids = [...new Set(scopeTargets.map(target => target.repo_id).filter(id => id.length > 0))];
  if (ids.length !== 1) return undefined;
  return repos.find(repo => repo.id === ids[0])?.full_name;
}

/** A validation can reproduce a condition without showing that anyone took data. */
export function evidenceSummary(status: string, validation: string | null, problem: { what: string; why: string; kind?: string | null }) {
  if (status === 'refuted' || validation === 'refuted') {
    return { heading: 'Not reproduced', what: 'The check did not confirm this issue.', why: 'No exposure was established by this result.' };
  }
  if (validation === 'confirmed' && ['validated', 'diagnosed', 'patch_proposed', 'verified', 'patch_rejected', 'hardened', 'accepted_risk'].includes(status)) {
    return { heading: 'What the test confirmed', what: problem.what, why: problem.why };
  }
  const check = problem.kind === 'policy_allows_all' ? 'Check whether the write policy restricts changes to the row owner.'
    : problem.kind === 'public_bucket' ? 'Check whether the bucket should allow public reads.'
    : problem.kind === 'rls_disabled' ? 'Check row-level security and owner permissions.'
    : problem.kind === 'service_role_in_client' ? 'Check the browser bundle for privileged keys.'
    : 'Review the supporting records and validate the suspected behavior in isolation.';
  return {
    heading: 'Possible issue · not proven',
    what: 'Ari flagged a potential risk. This finding does not establish that anyone accessed data.',
    why: check,
  };
}
