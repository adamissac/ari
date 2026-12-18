import type { ApprovalSubject } from '@hackatl/frontend-transport';
import { SCOPE_SANDBOX_EXPLANATION } from '@/lib/scope';

/** What each kind of approval lets Ari do, and what it never does, in plain words. */
export const APPROVAL_SUBJECT_LABEL: Record<ApprovalSubject, string> = {
  scope: 'Permission to test a throwaway copy',
  remediation: 'Write a fix',
  pr: 'Open a pull request with a tested fix',
};

export const APPROVAL_BUTTON: Record<ApprovalSubject, string> = {
  scope: 'Approve',
  remediation: 'Approve fix',
  pr: 'Approve pull request',
};

export const APPROVAL_EFFECT: Record<ApprovalSubject, { will: string; wont: string }> = {
  scope: {
    will: `Lets Ari build a throwaway copy of your app and run the listed tests on it until the permission expires. ${SCOPE_SANDBOX_EXPLANATION}`,
    wont: 'Touch your live site, or run any test that is not listed.',
  },
  remediation: {
    will: 'Lets Ari write a fix on a separate copy of your code and re-run the tests to prove it works.',
    wont: 'Merge, push, deploy, or change your repository.',
  },
  pr: {
    will: 'Lets Ari open a pull request with the tested fix, for you to review.',
    wont: 'Merge the pull request or deploy.',
  },
};
