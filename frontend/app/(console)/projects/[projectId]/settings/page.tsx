'use client';

import type { Project } from '@hackatl/frontend-transport';
import { useState, type FormEvent } from 'react';
import { useProject } from '@/components/project';
import { Repositories } from '@/components/repositories';
import { Button, ErrorState, Field, inputClass, PageTitle, Panel } from '@/components/ui';
import { api } from '@/lib/api';
import { AUTO_WARNING, draftOf, parseSettings, type Draft } from '@/lib/settings';

export default function SettingsPage() {
  const { project, repos, selectedRepo, reloadProject } = useProject();
  const [saved, setSaved] = useState<Project>(project);
  const [draft, setDraft] = useState<Draft>(() => draftOf(project));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const set = <K extends keyof Draft>(k: K) => (v: Draft[K]) => setDraft(d => ({ ...d, [k]: v }));
  const dirty = JSON.stringify(draft) !== JSON.stringify(draftOf(saved));
  const parsed = parseSettings(draft);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if ('error' in parsed) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const next = await api().updateProject(saved.id, { name: draft.name.trim(), settings: parsed.settings });
      setSaved(next);
      reloadProject();
      setDraft(draftOf(next));
      setMessage('Saved. New checks use these settings; a check already running keeps the limits it started with.');
    } catch (err) { setError(err); } finally { setBusy(false); }
  };

  return (
    <div className="flex min-w-0 flex-col gap-6">
      <PageTitle
        title="Settings"
        subtitle={selectedRepo
          ? <>Settings for <span className="font-mono text-ink">{selectedRepo.full_name}</span>. Changes below apply to all repositories in this project.</>
          : 'Project settings apply to all repositories in this project; no repository is connected.'}
      />
      <Repositories repos={repos} />
      <h2 className="text-lg font-medium text-ink">Project settings <span className="text-sm font-normal text-muted">(all repositories in this project)</span></h2>
      <form onSubmit={submit} className="grid min-w-0 grid-cols-1 gap-6 lg:grid-cols-2" aria-label="Project settings">
      <div className="flex flex-wrap items-center gap-3 lg:col-span-2">
        <Button type="submit" variant="primary" disabled={busy || !dirty || 'error' in parsed}>Save settings</Button>
        <Button type="button" disabled={busy || !dirty} onClick={() => setDraft(draftOf(saved))}>Discard changes</Button>
        {!dirty && !message && <span className="text-sm text-muted">Unsaved changes show here and at the bottom of this form.</span>}
      </div>
      <Panel title="Project" className="lg:col-span-2">
        <Field label="Name"><input className={inputClass} value={draft.name} onChange={e => set('name')(e.target.value)} maxLength={200} /></Field>
        <div className="mt-3">
          <Field label="Languages" hint="Comma-separated, like TypeScript, Python.">
            <input className={inputClass} value={draft.languages} onChange={e => set('languages')(e.target.value)} />
          </Field>
        </div>
      </Panel>
      <Panel title="How fixes reach you" className="lg:col-span-2" id="fix-delivery">
        <p className="mb-3 text-sm text-muted">What Ari does with a fix once its re-test passes. Needs the GitHub App&apos;s write permission.</p>
        {([
          ['pull_request', 'Pull request (recommended)', 'Every tested fix arrives as a pull request. You review it and press Merge.'],
          ['manual', 'Ask me first', 'Ari asks you before it writes each fix, and sends nothing until you approve.'],
          ['auto', 'Commit directly', 'Ari commits every tested fix straight to your main branch, with no human check. If the branch moved or is protected, it opens a pull request instead.'],
        ] as const).map(([value, label, hint]) => (
          <label key={value} className="mb-2 flex items-start gap-2 text-sm">
            <input type="radio" name="delivery" checked={draft.deliveryMode === value}
              onChange={() => { if (value !== 'auto' || window.confirm(AUTO_WARNING)) set('deliveryMode')(value); }} />
            <span><strong>{label}</strong>: {hint}</span>
          </label>
        ))}
      </Panel>
      <Panel title="Check every push" className="lg:col-span-2">
        <p className="mb-3 text-sm text-muted">
          When you push new code, Ari checks what changed. Needs an approved test permission.
        </p>
        <label className="mb-3 flex min-h-11 items-center gap-2 text-sm">
          <input type="checkbox" checked={draft.enabled} onChange={e => set('enabled')(e.target.checked)} />
          Check every push automatically
        </label>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="Wait between push checks (seconds)" hint="Pushes that land inside this wait are checked together.">
            <input className={inputClass} inputMode="numeric" value={draft.interval} onChange={e => set('interval')(e.target.value)} />
          </Field>
          <Field label="Files that never need a check" hint="One pattern per line, like docs/**. A push that only touches these is noted but not checked.">
            <textarea className={`${inputClass} min-h-24 font-mono`} value={draft.ignore} onChange={e => set('ignore')(e.target.value)} />
          </Field>
        </div>
      </Panel>
      <Panel title="Code review" className="lg:col-span-2">
        <p className="mb-3 text-sm text-muted">
          Which pushes and pull requests Ari reads, and whether it comments on GitHub.
        </p>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={draft.reviewPushes} onChange={e => set('reviewPushes')(e.target.checked)} />
            Review pushes (every branch unless narrowed below)
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={draft.reviewPullRequests} onChange={e => set('reviewPullRequests')(e.target.checked)} />
            Review pull requests
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={draft.reviewDraftPrs} onChange={e => set('reviewDraftPrs')(e.target.checked)} />
            Include draft pull requests
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={draft.commentOnPullRequests} onChange={e => set('commentOnPullRequests')(e.target.checked)} />
            Post review comments on pull requests
          </label>
        </div>
        <fieldset className="mt-4">
          <legend className="mb-2 text-sm font-medium">Which problems to comment on</legend>
          {([
            [1, 'Everything', 'Comment on problems of every severity.'],
            [2, 'Medium and above', 'Skip low-severity problems.'],
            [3, 'Serious only', 'Comment only on high and critical problems.'],
          ] as const).map(([value, label, hint]) => (
            <label key={value} className="mb-2 flex items-start gap-2 text-sm">
              <input type="radio" name="review-strictness" checked={draft.strictness === value}
                onChange={() => set('strictness')(value)} />
              <span><strong>{label}</strong>: {hint}</span>
            </label>
          ))}
          <p className="text-sm text-muted">This only changes the GitHub comment. Every problem is still listed in Ari.</p>
        </fieldset>
        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="Include branches" hint="Comma-separated patterns, like main, release/*. Empty means your main branch.">
            <textarea className={`${inputClass} min-h-20 font-mono`} value={draft.includeBranches} onChange={e => set('includeBranches')(e.target.value)} />
          </Field>
          <Field label="Exclude branches" hint="Comma-separated patterns to skip.">
            <textarea className={`${inputClass} min-h-20 font-mono`} value={draft.excludeBranches} onChange={e => set('excludeBranches')(e.target.value)} />
          </Field>
          <Field label="Include authors" hint="GitHub usernames, comma- or newline-separated. Empty means everyone.">
            <textarea className={`${inputClass} min-h-20 font-mono`} value={draft.includeAuthors} onChange={e => set('includeAuthors')(e.target.value)} />
          </Field>
          <Field label="Exclude authors" hint="GitHub usernames to skip. By default Ari skips its own bot, Dependabot and Renovate.">
            <textarea className={`${inputClass} min-h-20 font-mono`} value={draft.excludeAuthors} onChange={e => set('excludeAuthors')(e.target.value)} />
          </Field>
        </div>
        <div className="mt-4 max-w-xs">
          <Field label="Maximum reviews per hour" hint="Optional. Ari never does more than 10 an hour; you can set a lower number.">
            <input className={inputClass} type="number" min={1} step={1} value={draft.maxReviewsPerHour}
              onChange={e => set('maxReviewsPerHour')(e.target.value)} placeholder="10" />
          </Field>
        </div>
      </Panel>
      <Panel title="Spending limits" className="lg:col-span-2">
        <p className="mb-3 text-sm text-muted">Hard limits for each check you start. A check that reaches one stops and says so.</p>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Field label="AI usage limit (tokens)" hint="Roughly how much text the AI may read and write."><input className={inputClass} inputMode="numeric" value={draft.maxTokens} onChange={e => set('maxTokens')(e.target.value)} /></Field>
          <Field label="Cost limit (US dollars)"><input className={inputClass} inputMode="decimal" value={draft.maxUsd} onChange={e => set('maxUsd')(e.target.value)} /></Field>
          <Field label="Time limit (seconds)"><input className={inputClass} inputMode="numeric" value={draft.maxWall} onChange={e => set('maxWall')(e.target.value)} /></Field>
        </div>
        <p className="mb-2 mt-4 text-sm text-muted">Limits for each check a push starts (separate from checks you start yourself).</p>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Field label="AI usage limit for push checks (tokens)"><input className={inputClass} inputMode="numeric" value={draft.monTokens} onChange={e => set('monTokens')(e.target.value)} /></Field>
          <Field label="Cost limit for push checks (US dollars)"><input className={inputClass} inputMode="decimal" value={draft.monUsd} onChange={e => set('monUsd')(e.target.value)} /></Field>
          <Field label="Time limit for push checks (seconds)"><input className={inputClass} inputMode="numeric" value={draft.monWall} onChange={e => set('monWall')(e.target.value)} /></Field>
        </div>
      </Panel>
      <div className="flex flex-wrap items-center gap-3 lg:col-span-2">
        <Button type="submit" variant="primary" disabled={busy || !dirty || 'error' in parsed}>Save settings</Button>
        <Button type="button" disabled={busy || !dirty} onClick={() => setDraft(draftOf(saved))}>Discard changes</Button>
        {'error' in parsed && <span role="alert" className="text-sm text-bad">{parsed.error}</span>}
        {message && <span role="status" className="text-sm text-muted">{message}</span>}
      </div>
      {error !== null && <div className="lg:col-span-2"><ErrorState error={error} context="Settings not saved (only project owners can change settings)" /></div>}
    </form>
    </div>
  );
}
