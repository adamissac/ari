'use client';

import Link from 'next/link';
import { useState } from 'react';
import styles from './setup-guide.module.css';

const steps = [
  {
    title: 'Sign in with GitHub',
    detail: 'Choose the GitHub account that administers your repository. Signing in identifies you. Installing the GitHub App is a separate permission.',
    action: 'Continue with GitHub',
  },
  {
    title: 'Choose one repository',
    detail: 'Install the Ari GitHub App on your account or organization. Choose “Only select repositories” and pick your app. Ask an organization owner if approval is required.',
    action: 'Only select repositories',
  },
  {
    title: 'Confirm access in Ari',
    detail: 'Choose the organization, then your repository. Missing it? Use “Refresh from GitHub” and check that you have admin access. Ari can read selected code and write branches and pull requests.',
    action: 'Refresh from GitHub',
  },
  {
    title: 'Start your first check',
    detail: 'Review your settings, approve sandbox testing of a copy, then select “Start the first check now”. An incomplete check still needs attention.',
    action: 'Start the first check now',
  },
];

export function SetupGuide({ start = 0, landing = false }: { start?: number; landing?: boolean }) {
  const [dialog, setDialog] = useState<HTMLDialogElement | null>(null);
  const [index, setIndex] = useState(start);
  const step = steps[index]!;
  const last = index === steps.length - 1;
  return <>
    <button type="button" className={styles.launch} disabled={!dialog} aria-haspopup="dialog" onClick={() => {
      setIndex(start);
      dialog?.showModal();
    }}>{landing ? 'Try the walkthrough' : 'Setup help'}</button>
    <dialog ref={setDialog} className={styles.dialog} aria-labelledby="guide-title" data-lenis-prevent="">
      <div className={styles.top}>
        <span>Preview · No access granted</span>
        <button type="button" aria-label="Close walkthrough" onClick={() => dialog?.close()}>×</button>
      </div>
      <div className={styles.track} aria-hidden="true">{steps.map((s,i) => <i key={s.title} data-active={i <= index}/>)}</div>
      <div aria-live="polite" aria-atomic="true">
        <small>Step {index+1} of {steps.length}</small>
        <h2 id="guide-title">{step.title}</h2>
        <p>{step.detail}</p>
        <div className={styles.example}><span>Look for</span><b>{step.action}</b></div>
      </div>
      <details>
        <summary>What happens to my code?</summary>
        <p>Your repository can stay private on GitHub. Ari processes code and saves review results. AI providers may receive relevant snippets. Review the GitHub App permissions before installing. Limit or revoke access in GitHub → Settings → Installed GitHub Apps.</p>
      </details>
      <div className={styles.controls}>
        <button type="button" disabled={!index} onClick={() => setIndex(index-1)}>Back</button>
        {last && landing ? <Link href="/connect" onClick={() => dialog?.close()}>Connect GitHub</Link> :
          <button type="button" onClick={() => last ? dialog?.close() : setIndex(index+1)}>{last ? 'Got it' : 'Next'}</button>}
      </div>
    </dialog>
  </>;
}
