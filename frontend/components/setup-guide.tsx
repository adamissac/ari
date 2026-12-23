'use client';

import Link from 'next/link';
import { useId, useState } from 'react';
import { Wordmark } from '@/components/brand';
import { Button } from '@/components/ui';
import styles from './setup-guide.module.css';

const steps = [
  {
    title: 'Sign in with GitHub',
    detail: 'Use the account that manages your app’s code. You’ll choose which repository Ari can access in a separate step.',
    where: 'On the sign-in page',
    action: 'Continue with GitHub',
  },
  {
    title: 'Choose one repository',
    detail: 'A repository is where GitHub stores your app’s code. When you install Ari, select just the app you want checked.',
    where: 'In GitHub’s installation settings',
    action: 'Only select repositories',
  },
  {
    title: 'Confirm access in Ari',
    detail: 'Choose your GitHub account, then your app. Check the repository name and decide whether Ari should review future changes.',
    where: 'If the repository is missing',
    action: 'Refresh from GitHub',
  },
  {
    title: 'Start your first check',
    detail: 'Approve testing on a private copy. Open Overview to follow the review. Want hands-off fixes? In Settings, choose Auto-commit for eligible tested changes.',
    where: 'In the last setup step',
    action: 'Start the first check now',
  },
];

export function SetupGuide({ start = 0, landing = false }: { start?: number; landing?: boolean }) {
  const [dialog, setDialog] = useState<HTMLDialogElement | null>(null);
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(start);
  const titleId = useId();
  const step = steps[index]!;
  const last = index === steps.length - 1;

  function show(next: number) {
    setIndex(next);
    if (dialog) {
      dialog.scrollTo(0, 0);
      dialog.querySelector('details')?.removeAttribute('open');
    }
  }

  return <>
    <button type="button" className={styles.launch} disabled={!dialog} aria-haspopup="dialog" onClick={() => {
      show(start);
      dialog?.showModal();
      setOpen(true);
    }}>{landing ? 'Try the walkthrough' : 'Setup help'}</button>
    <dialog ref={setDialog} onClose={() => setOpen(false)} className={`panel rounded-xl border border-line bg-panel text-ink ${styles.dialog}`} aria-labelledby={titleId} data-lenis-prevent="">
      <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-2">
        <div className="flex items-center gap-3">
          {open && <Wordmark />}
          <span className="border-l border-line pl-3 text-sm text-muted">Setup preview</span>
        </div>
        <Button variant="ghost" className="size-11" aria-label="Close walkthrough" onClick={() => dialog?.close()}>
          <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true"><path d="M4 4l12 12M16 4 4 16" /></svg>
        </Button>
      </div>
      <div className="p-5 sm:p-6">
        <div aria-live="polite" aria-atomic="true">
          <div className="flex flex-wrap items-center justify-between gap-1 text-xs text-muted">
            <span>Step {index + 1} of {steps.length}</span><span>No access granted here</span>
          </div>
          <div className="mt-2 mb-6 flex gap-1" role="progressbar" aria-label="Setup preview" aria-valuemin={1} aria-valuemax={steps.length} aria-valuenow={index + 1}>
            {steps.map((s, i) => <span key={s.title} className={`h-1 flex-1 rounded-full ${i < index ? 'bg-ok' : i === index ? 'bg-brand' : 'bg-line'}`} />)}
          </div>
          <h2 id={titleId} className="text-xl font-semibold tracking-tight sm:text-2xl">{step.title}</h2>
          <p className="mt-2 text-sm leading-relaxed text-muted">{step.detail}</p>
          <div className="my-5 rounded-lg border border-line bg-bg px-4 py-3">
            <span className="block text-xs text-muted">{step.where}</span>
            <strong className="mt-1 block text-sm font-medium">{step.action}</strong>
          </div>
        </div>
        <details key={index}>
          <summary className="cursor-pointer py-2 text-sm font-medium text-brand">What happens to my code?</summary>
          <p className="mt-1 text-sm leading-relaxed text-muted">Private repos stay private on GitHub. Ari reads selected code and stores review results. AI providers may receive relevant snippets. The GitHub App can write branches and open pull requests. You can limit or revoke access in GitHub under Installed GitHub Apps.</p>
        </details>
        <div className="mt-4 flex items-center justify-between gap-2 border-t border-line pt-4">
          <Button className="min-h-11" disabled={!index} onClick={() => show(index - 1)}>Back</Button>
          {last && landing
            ? <Link className="btn inline-flex min-h-11 items-center rounded-lg bg-brand px-3 text-sm font-medium text-on-brand hover:bg-brand-deep" href="/connect" onClick={() => dialog?.close()}>Connect GitHub</Link>
            : <Button variant="primary" className="min-h-11 min-w-24" onClick={() => last ? dialog?.close() : show(index + 1)}>{last ? 'Got it' : 'Next'}</Button>}
        </div>
      </div>
    </dialog>
  </>;
}
