'use client';

import type { AuthorizedScope, CheckCategory } from '@hackatl/frontend-transport';
import { useState, type FormEvent } from 'react';
import { useProject } from '@/components/project';
import { Term } from '@/components/term';
import { useSession } from '@/components/session';
import { Async, Badge, Button, Details, Empty, ErrorState, Field, inputClass, Mono, PageTitle, Panel, StatGrid, Time } from '@/components/ui';
import { api } from '@/lib/api';
import { useActionKeys } from '@/lib/action-key';
import { REQUEST_SCOPE_NOTE, SCOPE_CHECK_CATEGORIES, SCOPE_SANDBOX_EXPLANATION } from '@/lib/scope';
import { isSandboxOnlyScope, scopeBody } from '@/lib/real-assessment';
import { effectiveScopeStatus, SCOPE_STATUS } from '@/lib/status';
import { useResource } from '@/lib/use-resource';

export default function ScopesPage() {
  const { project, selectedRepo } = useProject();
  const scopes = useResource(`scopes:${project.id}`, s => api().scopes(project.id, { signal: s }));
  return (
    <div className="flex min-w-0 flex-col gap-6">
      <PageTitle title="Test permissions" subtitle={selectedRepo ? <>Ari only tests <span className="font-mono text-ink">{selectedRepo.full_name}</span> on a throwaway copy, and only after an owner approves a <Term t="scope">test permission</Term> here.</> : 'Connect a repository to manage its test permissions.'} />
      <Async resource={scopes} label="test permission counts">
        {page => {
          const mine = page.items.filter(scope => selectedRepo && scope.targets.some(target => target.repo_id === selectedRepo.id));
          return <StatGrid testId="scope-stats" items={[
            { label: 'Active', value: mine.filter(scope => effectiveScopeStatus(scope) === 'active').length },
            { label: 'Pending approval', value: mine.filter(scope => effectiveScopeStatus(scope) === 'pending').length },
            { label: 'All', value: mine.length },
          ]} />;
        }}
      </Async>
      <div className="grid min-w-0 grid-cols-1 gap-6 xl:grid-cols-[3fr_2fr]">
      <Panel title="Permissions for this repository">
        <Async resource={scopes} label="test permissions">
          {page => {
            const items = page.items.flatMap(scope => {
              const targets = selectedRepo ? scope.targets.filter(target => target.repo_id === selectedRepo.id) : [];
              return targets.length > 0 ? [{ scope, targets }] : [];
            });
            return items.length === 0 ? <Empty>{selectedRepo ? 'No test permission yet. Ask for one with the form on this page; an owner then approves it.' : 'Connect a repository first.'}</Empty> : (
              <ul className="divide-y divide-line">{items.map(({ scope, targets }) => <ScopeRow key={scope.id} scope={scope} targets={targets} repoName={selectedRepo!.full_name} onChange={scopes.reload} />)}</ul>
            );
          }}
        </Async>
      </Panel>
      <RequestScope onCreated={scopes.reload} />
    </div>
      <Details summary="How test permissions work">
        <p data-testid="scope-sandbox-explanation">{SCOPE_SANDBOX_EXPLANATION}</p>
        <p>A test permission names the only <Term t="sandbox">sandbox</Term> copy Ari may build and test, and the only kinds of tests it may run there. It starts working once a project owner approves it. Owners may approve their own sandbox-only permissions; anything else needs a second owner. Ari&apos;s server enforces this, not just this page.</p>
        <p data-testid="request-scope-note">{REQUEST_SCOPE_NOTE}</p>
      </Details>
    </div>
  );
}

const CATEGORY_LABEL: Record<string, string> = {
  'access_control.ownership': 'Can one user see another user\'s data?',
  'access_control.authentication': 'Can someone get in without signing in?',
  'input_validation.bounds': 'Does the app accept values it should refuse?',
};
const categoryLabel = (category: string) => CATEGORY_LABEL[category] ?? category;

function ScopeRow({ scope, targets, repoName, onChange }: { scope: AuthorizedScope; targets: AuthorizedScope['targets']; repoName: string; onChange: () => void }) {
  const { me } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try { await fn(); onChange(); } catch (err) { setError(err); } finally { setBusy(false); }
  };
  const mine = scope.requested_by === me.user.id;
  const needsOtherOwner = mine && !isSandboxOnlyScope(scope);
  const status = effectiveScopeStatus(scope);
  return (
    <li className="py-4 first:pt-0 last:pb-0" data-testid={`scope-${scope.id}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="min-w-0 break-words font-medium">{scope.name}</span>
        <Badge view={SCOPE_STATUS[status]} />
      </div>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs text-muted">
        <dt>Targets</dt>
        <dd>{targets.map(t => <div key={t.repo_id + t.build_recipe_ref}>A throwaway copy of {repoName}, built from <Mono>{t.build_recipe_ref}</Mono>{t.exposed_ports.length > 0 && <> (ports {t.exposed_ports.join(', ')})</>}</div>)}</dd>
        <dt>Tests allowed</dt><dd>{scope.allowed_check_categories.map(categoryLabel).join(', ') || 'none'}</dd>
        <dt>Requested by</dt><dd><Mono>{scope.requested_by}</Mono>{mine && ' (you)'}</dd>
        <dt>Approved</dt><dd>{scope.approved_by ? <><Mono>{scope.approved_by}</Mono> · <Time iso={scope.approved_at} /></> : '—'}</dd>
        <dt>Expires</dt><dd><Time iso={scope.expires_at} /></dd>
        {scope.notes && <><dt>Notes</dt><dd>{scope.notes}</dd></>}
      </dl>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {status === 'pending' && (
          <Button variant="primary" disabled={busy || needsOtherOwner} onClick={() => act(() => api().approveScope(scope.id))} title={needsOtherOwner ? 'Another owner has to approve this one' : undefined}>
            Approve
          </Button>
        )}
        {(status === 'pending' || status === 'active') && (
          <Button variant="danger" disabled={busy} onClick={() => act(() => api().revokeScope(scope.id))}>Revoke</Button>
        )}
        {status === 'pending' && needsOtherOwner && <span className="text-xs text-warn">Waiting for another member to approve.</span>}
      </div>
      {error !== null && <div className="mt-2"><ErrorState error={error} context="Could not change this permission" /></div>}
    </li>
  );
}

function RequestScope({ onCreated }: { onCreated: () => void }) {
  const { project, selectedRepo } = useProject();
  const [name, setName] = useState('');
  const [recipe, setRecipe] = useState('build_recipe.json');
  const [categories, setCategories] = useState<CheckCategory[]>([...SCOPE_CHECK_CATEGORIES]);
  const [days, setDays] = useState(7);
  const [notes, setNotes] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const keys = useActionKeys('create-scope');
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedRepo) return;
    setBusy(true);
    setError(null);
    const sig = JSON.stringify([name.trim(), selectedRepo.id, recipe.trim(), categories, days, notes.trim()]);
    try {
      // Built once per action: a retry resends the same expiry under the same key.
      const body = keys.payloadFor(sig, () => {
        const defaults = scopeBody(selectedRepo.id, new Date());
        return {
          ...defaults,
          name: name.trim(),
          targets: [{ ...defaults.targets[0]!, build_recipe_ref: recipe.trim() }],
          allowed_check_categories: categories,
          expires_at: new Date(Date.now() + days * 86_400_000).toISOString(),
          notes: notes.trim() || null,
        };
      });
      await api().createScope(project.id, body, { idempotencyKey: keys.keyFor(sig) });
      keys.done();
      setName('');
      onCreated();
    } catch (err) { setError(err); } finally { setBusy(false); }
  };
  return (
    <Panel title="Ask for a test permission">
      {!selectedRepo ? <Empty>Connect a repository first.</Empty> : (
        <form onSubmit={submit} className="flex flex-col gap-3">
          <Field label="Name" hint="Anything that helps you recognise it, like “staging copy”."><input className={inputClass} value={name} onChange={e => setName(e.target.value)} required name="scope_name" /></Field>
          <p className="text-sm text-muted" data-testid="scope-selected-repo">Repository to copy and test: <span className="font-mono text-ink">{selectedRepo.full_name}</span></p>
          <Field label="Build recipe file" hint="The file that tells Ari how to start your app. Ari proposes one when you connect."><input className={`${inputClass} font-mono`} value={recipe} onChange={e => setRecipe(e.target.value)} required name="recipe" /></Field>
          <fieldset className="text-sm">
            <legend className="mb-1 text-muted">Tests Ari may run</legend>
            {SCOPE_CHECK_CATEGORIES.map(c => (
              <label key={c} className="flex min-h-11 items-center gap-2 py-0.5">
                <input type="checkbox" checked={categories.includes(c)} onChange={e => setCategories(cs => e.target.checked ? [...cs, c] : cs.filter(x => x !== c))} />
                <span>{categoryLabel(c)}</span>
              </label>
            ))}
          </fieldset>
          <Field label="Expires after (days, up to 90)"><input type="number" min={1} max={90} className={inputClass} value={days} onChange={e => setDays(Number(e.target.value))} name="days" /></Field>
          <Field label="Notes (optional)"><input className={inputClass} value={notes} onChange={e => setNotes(e.target.value)} name="notes" /></Field>
          <Button type="submit" variant="primary" disabled={busy || !name.trim() || categories.length === 0}>Ask for permission</Button>
          {error !== null && <ErrorState error={error} context="Permission not requested" />}
        </form>
      )}
    </Panel>
  );
}
