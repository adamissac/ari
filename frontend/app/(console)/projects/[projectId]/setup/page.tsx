'use client';

import type { DeliveryMode, Repository, RepositorySetup } from '@hackatl/frontend-transport';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { BuildRecipeReadiness } from '@/components/onboarding/build-recipe-readiness';
import { SetupDone } from '@/components/onboarding/setup-done';
import { useProject } from '@/components/project';
import { Term } from '@/components/term';
import { Button, ErrorState, Loading } from '@/components/ui';
import { api } from '@/lib/api';
import { useActionKeys } from '@/lib/action-key';
import {
  answerSetupQuestion,
  clearLegacySetupProgress,
  initialSetupProgress,
  progressFromServer,
  progressToServer,
  readLegacySetupProgress,
  resumeSetupQuestion,
  SETUP_SAVED_EVENT,
  type SetupProgress,
  type SetupQuestion,
} from '@/lib/setup-progress';
import { SCOPE_DURATION_DAYS, scopeBody, scopeStateFor } from '@/lib/real-assessment';
import { useResource } from '@/lib/use-resource';

const DELIVERY: Array<[DeliveryMode, string]> = [
  ['pull_request', 'A pull request you review and merge'],
  ['manual', 'Nothing until you approve it in Ari'],
  ['auto', 'Straight to your default branch'],
];
// Four steps a non-security person can answer in seconds. The other saved answers (comment
// strictness, which changes trigger a check, PR comments, fix delivery) take their recommended
// defaults and stay editable in Settings. Internal question numbers are kept for saved progress.
const STEPS = [
  { question: 1, title: 'Your repository', hint: 'This is the code Ari will check.' },
  { question: 5, title: 'Check every push', hint: 'Each change can open a new hole, so Ari checks again.' },
  { question: 6, title: 'Allow safe testing', hint: 'Ari only tests a sealed-off copy of your code, never your live app.' },
  { question: 8, title: 'Start', hint: 'Ari looks for what a stranger could see.' },
] as const;
const stepIndex = (question: number) => {
  const exact = STEPS.findIndex(step => step.question === question);
  if (exact >= 0) return exact;
  return question < 5 ? 0 : question === 7 ? 2 : STEPS.length - 1;
};
export default function SetupPage() {
  const { project, reloadProject } = useProject();
  const searchParams = useSearchParams();
  const repoParam = searchParams.get('repo');
  const repos = useResource(`setup-repos:${project.id}`, signal => api().repositories(project.id, { signal }));
  const scopes = useResource(`setup-scopes:${project.id}`, signal => api().scopes(project.id, { signal }));

  if (repos.status === 'loading' || scopes.status === 'loading') return <Loading label="Loading setup" />;
  if (repos.status === 'error') return <ErrorState error={repos.error} onRetry={repos.reload} />;
  if (scopes.status === 'error') return <ErrorState error={scopes.error} onRetry={scopes.reload} />;
  const repo = repos.data.items.find(item => item.id === repoParam)
    ?? repos.data.items.find(item => !item.disconnected)
    ?? repos.data.items[0];
  if (!repo) {
    return <div className="text-sm text-muted">No repository is connected yet. <Link className="font-semibold text-brand" href="/connect">Connect one</Link> to start setup.</div>;
  }
  if (repo.disconnected) {
    return (
      <div className="text-sm text-muted" data-testid="setup-disconnected">
        <span className="font-mono text-ink">{repo.full_name}</span> is disconnected, so Ari can&apos;t set it up.{' '}
        <Link className="font-semibold text-brand" href="/connect">Connect a repository</Link> to continue.
      </div>
    );
  }
  const scope = scopeStateFor(scopes.data.items, repo.id, new Date());
  return (
    <SavedWalkthrough
      key={repo.id}
      repo={repo}
      scope={scope}
      reload={() => { scopes.reload(); reloadProject(); }}
    />
  );
}

function SavedWalkthrough(props: { repo: Repository; scope: ReturnType<typeof scopeStateFor>; reload: () => void }) {
  const { project } = useProject();
  const setup = useResource(`setup-progress:${props.repo.id}`, signal => api().repositorySetup(props.repo.id, { signal }));
  // Filtered on the server: another repository's newer runs can't hide this one's.
  const runs = useResource(`setup-runs:${project.id}:${props.repo.id}`, signal => api().assessments(project.id, { signal, repoId: props.repo.id }));
  if (setup.status === 'loading' || runs.status === 'loading') return <Loading label="Loading saved setup" />;
  if (setup.status === 'error') return <ErrorState error={setup.error} onRetry={setup.reload} context="Could not load saved setup" />;
  if (runs.status === 'error') return <ErrorState error={runs.error} onRetry={runs.reload} />;
  return <Walkthrough {...props} hasRun={runs.data.items.length > 0} reload={() => { runs.reload(); props.reload(); }} saved={setup.data} />;
}

function Walkthrough({
  repo,
  scope,
  hasRun,
  reload,
  saved,
}: {
  repo: Repository;
  scope: ReturnType<typeof scopeStateFor>;
  hasRun: boolean;
  reload: () => void;
  saved: RepositorySetup;
}) {
  const { project, reloadProject } = useProject();
  const scopeKeys = useActionKeys('setup-scope');
  const runKeys = useActionKeys('setup-run');
  const [initial] = useState(() => initialSetupProgress(progressFromServer(saved), readLegacySetupProgress(project.id, repo.id)));
  const [progress, setProgress] = useState<SetupProgress>(initial.progress);
  const [questionOverride, setQuestionOverride] = useState<number | null>(null);
  const currentQuestion = questionOverride ?? resumeSetupQuestion(progress);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [runError, setRunError] = useState<unknown>(null);
  // Finished setup opens on the completed view; it is never asked again (Back to setup reopens it).
  const [finished, setFinished] = useState(initial.progress.complete);
  const [startedAssessmentId, setStartedAssessmentId] = useState<string | null>(null);
  const review = project.settings.review;
  const { strictness, review_pushes: pushes, review_pull_requests: pullRequests, comment_on_pull_requests: comments } = review;
  // Per repository: starts from this repository's own automatic switch.
  // Watching is the default answer: each change can open a new hole, so re-checking pushes
  // is the point of Ari. A saved answer, either way, is kept.
  const [watch, setWatch] = useState(() => {
    const saved = initial.progress.answers.watch;
    return typeof saved === 'boolean' ? saved : true;
  });
  // The first full check starts when setup finishes, unless one already ran or the owner
  // already tried a start in this visit (they saw the result and chose what to do next).
  const [startAttempted, setStartAttempted] = useState(false);
  const [autoStart, setAutoStart] = useState<'started' | 'failed' | null>(null);
  const authorized = scope.kind === 'active';
  const savedAnswer = progress.answers[QUESTION_KEYS[currentQuestion - 1] as SetupQuestion];
  const deliveryLabel = DELIVERY.find(([mode]) => mode === project.settings.delivery_mode)?.[1] ?? project.settings.delivery_mode;

  const saveProgress = async (next: SetupProgress) => {
    const stored = progressFromServer(await api().saveRepositorySetup(repo.id, progressToServer(next)));
    setProgress(stored);
    clearLegacySetupProgress(project.id, repo.id);
    window.dispatchEvent(new Event(SETUP_SAVED_EVENT));
    return stored;
  };

  // Progress an earlier build kept only in this browser moves to the server once.
  const migrated = useRef(false);
  useEffect(() => {
    if (!initial.migrate || migrated.current) return;
    migrated.current = true;
    api().saveRepositorySetup(repo.id, progressToServer(initial.progress)).then(
      stored => {
        setProgress(current => (current === initial.progress ? progressFromServer(stored) : current));
        clearLegacySetupProgress(project.id, repo.id);
        window.dispatchEvent(new Event(SETUP_SAVED_EVENT));
      },
      () => { /* kept locally; the next answer saves everything */ },
    );
  }, [initial, project.id, repo.id]);

  const recordAnswer = async (key: SetupQuestion, value: string | boolean) => {
    await saveProgress(answerSetupQuestion(progress, key, value));
    setQuestionOverride(STEPS[Math.min(stepIndex(currentQuestion) + 1, STEPS.length - 1)]!.question);
  };

  const persistSettings = async (settings: typeof project.settings) => {
    await api().updateProject(project.id, { name: project.name, settings });
    await reloadProject();
  };

  const act = async (label: string, run: () => Promise<void>) => {
    setBusy(label);
    setError(null);
    try { await run(); } catch (err) { setError(err); } finally { setBusy(null); }
  };

  const continueQuestion = () => act('save', async () => {
    switch (currentQuestion) {
      case 1:
      case 2:
      case 3:
      case 4: {
        // The repository step also saves the review defaults (editable later in Settings).
        await persistSettings({ ...project.settings, review: { ...review, strictness, review_pushes: pushes, review_pull_requests: pullRequests, comment_on_pull_requests: comments } });
        let next = answerSetupQuestion(progress, 'readiness', true);
        next = answerSetupQuestion(next, 'strictness', String(strictness));
        next = answerSetupQuestion(next, 'reviewChanges', true);
        next = answerSetupQuestion(next, 'comments', comments);
        await saveProgress(next);
        setQuestionOverride(5);
        return;
      }
      case 5:
        await persistSettings({
          ...project.settings,
          // Opting in needs project monitoring on; opting this repository out must not
          // switch it off for the project's other repositories.
          monitoring_policy: { ...project.settings.monitoring_policy, enabled: watch || project.settings.monitoring_policy.enabled },
          review: { ...review, strictness, review_pushes: pushes, review_pull_requests: pullRequests, comment_on_pull_requests: comments },
        });
        // Watching means this repository's commits are actually reviewed: the per-repository
        // automatic switch is the gate pushes check, so the answer always sets it (the
        // repository prop is a snapshot and can be stale after Back).
        await api().updateRepository(repo.id, { automatic_assessments: watch });
        window.dispatchEvent(new Event('ari:automation-changed'));
        await recordAnswer('watch', watch);
        return;
      case 6:
      case 7: {
        if (!authorized) return;
        // Fixes arrive as pull requests unless the owner already chose otherwise in Settings.
        const next = answerSetupQuestion(answerSetupQuestion(progress, 'scope', true), 'delivery', project.settings.delivery_mode);
        await saveProgress(next);
        setQuestionOverride(8);
        return;
      }
      default:
        await finishSetup();
    }
  });

  const requestScope = () => act('scope', async () => {
    const signature = `${project.id}|${repo.id}`;
    const body = scopeKeys.payloadFor(signature, () => scopeBody(repo.id, new Date()));
    const created = await api().createScope(project.id, body, { idempotencyKey: scopeKeys.keyFor(signature) });
    scopeKeys.done();
    await api().approveScope(created.id);
    reload();
  });
  const approveScope = (id: string) => act('scope', async () => { await api().approveScope(id); reload(); });

  const startAssessment = async () => {
    if (scope.kind !== 'active') return;
    setBusy('run');
    setRunError(null);
    setStartAttempted(true);
    try { await launchAssessment(scope.scope.id); } catch (err) { setRunError(err); } finally { setBusy(null); }
  };

  const launchAssessment = async (scopeId: string) => {
    const signature = `${project.id}|${repo.id}`;
    const assessment = await api().startAssessment(
      project.id,
      { scope_id: scopeId, repo_id: repo.id, commit_sha: null, snapshot_id: null, budget: null },
      runKeys.keyFor(signature),
    );
    runKeys.done();
    setStartedAssessmentId(assessment.id);
  };

  const finishSetup = async () => {
    if (authorized && !hasRun && !startAttempted && !startedAssessmentId) {
      setStartAttempted(true);
      try { await launchAssessment(scope.scope.id); setAutoStart('started'); } catch { setAutoStart('failed'); }
    }
    const completed = { ...progress, answers: { ...progress.answers, reviewStart: true }, complete: true };
    await saveProgress(completed);
    setQuestionOverride(8);
    setFinished(true);
  };

  const step = stepIndex(currentQuestion);
  const goBack = () => {
    if (step > 0) setQuestionOverride(STEPS[step - 1]!.question);
  };

  const scopeExpiry = scope.kind === 'none' ? null : scope.scope.expires_at;
  const scopeDate = scopeExpiry ? new Date(scopeExpiry).toLocaleDateString() : null;
  const scopeLabel = authorized ? 'Approved' : scope.kind === 'pending' ? 'Pending approval' : 'Not approved';
  const title = STEPS[step]!.title;
  const canContinue = (currentQuestion !== 6 && currentQuestion !== 7) || authorized;

  return (
      <div className="grid w-full min-w-0 grid-cols-1 gap-6 pb-10 lg:grid-cols-[15rem_minmax(0,1fr)] lg:gap-10 lg:pt-2">
        <nav aria-label="Setup progress">
          <p className="text-xs text-muted lg:hidden">Step {step + 1} of {STEPS.length}: {title}</p>
          <div role="progressbar" aria-label={`Step ${step + 1} of ${STEPS.length}`} aria-valuemin={1} aria-valuemax={STEPS.length} aria-valuenow={step + 1} className="mt-2 h-1 rounded bg-panel-2 lg:sr-only">
            <span className="block h-1 rounded bg-brand" style={{ width: `${(step + 1) / STEPS.length * 100}%` }} />
          </div>
          <ol className="hidden space-y-1 lg:block">
            {STEPS.map((item, index) => {
              const done = finished || progress.answers[QUESTION_KEYS[item.question - 1] as SetupQuestion] !== undefined;
              const current = !finished && step === index;
              return (
                <li key={item.title} aria-current={current ? 'step' : undefined} className={`step-item flex items-center gap-3 rounded-md px-3 py-2 text-sm ${current ? 'step-item-current text-ink' : done ? 'text-muted' : 'text-faint'}`}>
                  <span className="w-6 shrink-0 text-xs tabular-nums">{done && !current ? '✓' : index + 1}</span>
                  <span>{item.title}</span>
                </li>
              );
            })}
          </ol>
        </nav>

        <div className="min-w-0">
          <p className="text-sm text-muted">Setup for {repo.full_name}</p>
          <h1 className="setup-title mt-1 min-w-0 max-w-full whitespace-normal break-words text-2xl font-semibold tracking-tight sm:text-3xl">Set up Ari for {repo.full_name.split('/')[1]}</h1>
          <p className="mt-2 mb-6 text-sm text-muted">Four quick steps. You can change any choice later in Settings.</p>
          {error !== null && <div className="mb-4"><ErrorState error={error} /></div>}
          {finished ? (
            <SetupDone projectId={project.id} repoId={repo.id} onBack={() => setFinished(false)} firstCheck={autoStart} firstCheckId={startedAssessmentId} />
          ) : (
          <section data-testid={`setup-step-${STEPS[step]!.question}`} className="rounded-xl border border-line bg-panel p-5 sm:p-6 motion-safe:animate-[setup-slide-in_250ms_ease-out]">
            <p className="text-sm text-muted">Step {step + 1} of {STEPS.length} {savedAnswer !== undefined && <span role="status" className="ml-2 text-ok">Saved</span>}</p>
            <h2 className="mt-1 text-xl font-semibold tracking-tight">{title}</h2>
            <p className="mt-1 text-sm text-muted">{STEPS[step]!.hint}</p>
            <div className="mt-5">
              {currentQuestion <= 4 && (
                <>
                  <dl className="grid gap-4 sm:grid-cols-2">
                    <div><dt className="label-mono text-muted">Repository</dt><dd className="mt-1 break-all font-mono text-sm text-ink">{repo.full_name}</dd></div>
                    <div><dt className="label-mono text-muted">Default branch</dt><dd className="mt-1 font-mono text-sm text-ink">{repo.default_branch}</dd></div>
                    <div className="sm:col-span-2"><dt className="label-mono text-muted">GitHub App</dt><dd className="mt-1 text-sm text-muted">{repo.installation_id != null ? 'Ari GitHub App: installed' : 'Not connected through the GitHub App'}</dd></div>
                  </dl>
                  <div className="mt-5 border-t border-line pt-4">
                    <p className="label-mono mb-2 text-muted">Build recipe</p>
                    <BuildRecipeReadiness projectId={project.id} repo={repo} />
                  </div>
                </>
              )}
              {currentQuestion === 5 && (
                <fieldset>
                  <legend className="mb-3 text-sm font-medium">Should Ari check every new push to this repository?</legend>
                  <div className="divide-y divide-line">
                    {[[true, 'Yes, watch for commits (recommended)'], [false, 'No, do not watch yet']] .map(([value, label]) => (
                      <label key={String(value)} className="flex items-center gap-3 py-3 text-sm"><input type="radio" name="watch" checked={watch === value} onChange={() => setWatch(value as boolean)} />{label}</label>
                    ))}
                  </div>
                </fieldset>
              )}
              {(currentQuestion === 6 || currentQuestion === 7) && (
                <>
                  <p className="text-sm text-muted">Ari builds a private copy of <span className="font-mono text-ink">{repo.full_name}</span> in a <Term t="sandbox">sandbox</Term> and tests only that copy. This permission lasts {SCOPE_DURATION_DAYS} days and you can withdraw it any time under More, Test permissions.</p>
                  <dl className="mt-4 grid gap-3 border-y border-line py-4 text-sm sm:grid-cols-2">
                    <div><dt className="label-mono text-muted">Target</dt><dd className="mt-1 break-words font-mono text-ink">{repo.full_name}</dd></div>
                    <div><dt className="label-mono text-muted">Duration</dt><dd className="mt-1 text-muted">{scopeDate ? <>Until <time dateTime={scopeExpiry!}>{scopeDate}</time></> : `${SCOPE_DURATION_DAYS} days`}</dd></div>
                  </dl>
                  {authorized ? <p className="mt-4 text-sm text-info">Testing authorized{scope.scope.expires_at ? <> until <time dateTime={scope.scope.expires_at}>{new Date(scope.scope.expires_at).toLocaleString()}</time></> : ''}.</p> :
                    scope.kind === 'pending'
                      ? <Button variant="primary" className="mt-4" disabled={busy !== null} onClick={() => void approveScope(scope.scope.id)}>{busy === 'scope' ? 'Approving…' : scopeDate ? `Approve sandbox testing until ${scopeDate}` : 'Approve pending sandbox testing'}</Button>
                      : <Button variant="primary" className="mt-4" disabled={busy !== null} onClick={() => void requestScope()}>{busy === 'scope' ? 'Approving…' : `Approve sandbox testing for ${SCOPE_DURATION_DAYS} days`}</Button>}
                </>
              )}
              {currentQuestion === 8 && (
                <>
                  <p className="mb-4 text-sm text-muted">Finish setup and Ari starts its first check. It takes a few minutes; you can leave this page.</p>
                  <dl className="divide-y divide-line border-y border-line">
                    <Summary label="Check every push" value={watch ? 'Yes' : 'No'} />
                    <Summary label="Safe testing" value={scopeLabel} />
                    <Summary label="Fixes arrive as" value={deliveryLabel} />
                  </dl>
                  <div className="flex items-start justify-between gap-3 border-b border-line py-3 text-sm"><span className="shrink-0 text-muted">Running your app</span><span className="text-right"><BuildRecipeReadiness projectId={project.id} repo={repo} compact /></span></div>
                  {hasRun && <p className="mt-4 text-sm"><Link className="font-semibold text-brand" href={`/projects/${project.id}/commits?repo=${encodeURIComponent(repo.id)}#assessments`}>See your reviews</Link></p>}
                  <div className="mt-5 flex flex-wrap items-center gap-3">
                    <Button variant="primary" disabled={busy !== null || !authorized} title={authorized ? undefined : 'Approve sandbox testing first'} onClick={() => void startAssessment()}>{busy === 'run' ? 'Starting…' : hasRun ? 'Check again now' : 'Start the first check now'}</Button>
                    <span className="text-xs text-muted">{authorized ? (hasRun || startAttempted ? 'You can finish setup if a start fails.' : 'Finish setup starts the first full check for you.') : 'Allow safe testing in step 3 to start a check.'}</span>
                  </div>
                  {runError !== null && (
                    <div className="mt-3 flex flex-col gap-2" data-testid="setup-start-failed">
                      <ErrorState error={runError} onRetry={() => void startAssessment()} context="The first check did not start" />
                      <p className="text-sm text-muted">
                        Your setup choices are saved. You can retry, re-check GitHub access from{' '}
                        <Link className="font-semibold text-brand" href="/connect">Organizations → Refresh from GitHub</Link>, or finish setup and start a review later from{' '}
                        <Link className="font-semibold text-brand" href={`/projects/${project.id}/commits?repo=${encodeURIComponent(repo.id)}#start-assessment`}>Checked commits</Link>.
                      </p>
                    </div>
                  )}
                  {startedAssessmentId && <p role="status" className="mt-3 text-sm text-ok">Check started. <Link className="font-semibold text-brand" href={`/projects/${project.id}/assessments/${startedAssessmentId}?repo=${encodeURIComponent(repo.id)}`}>Watch it run</Link></p>}
                </>
              )}
            </div>
            <div className="mt-5 flex items-center justify-between gap-3">
              <Button disabled={step === 0 || busy !== null} onClick={goBack}>Back</Button>
              {step < STEPS.length - 1
                ? <Button variant="primary" disabled={busy !== null || !canContinue} onClick={() => void continueQuestion()}>{busy === 'save' ? 'Saving…' : 'Continue'}</Button>
                : <Button variant="primary" disabled={busy !== null} onClick={() => void act('save', finishSetup)}>Finish setup</Button>}
            </div>
          </section>
          )}
        </div>
      </div>
  );
}

const QUESTION_KEYS = ['readiness', 'strictness', 'reviewChanges', 'comments', 'watch', 'scope', 'delivery', 'reviewStart'] as const;

function Summary({ label, value }: { label: string; value: string }) {
  return <div className="flex items-center justify-between gap-3 py-3 text-sm"><dt className="text-muted">{label}</dt><dd className="text-right text-ink">{value}</dd></div>;
}
