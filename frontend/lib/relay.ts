import type { AgentName, AssessmentState } from '@hackatl/frontend-transport';
import { agentRole } from '@/lib/status';

/**
 * The eight agents as one relay, in orchestrated order, with the human approval
 * gate where the orchestrator pauses. Status and handoff text come only from the
 * persisted runs and findings passed in.
 */
export type RelayStatus = 'not_run' | 'not_needed' | 'not_reached' | 'queued' | 'running' | 'done' | 'failed' | 'cancelled';

export interface RelayTile {
  kind: 'agent';
  agent: AgentName;
  label: string;
  stage: string;
  job: string;
  status: RelayStatus;
  statusText: string;
  handoff: string;
}
export interface RelayGate { kind: 'gate'; status: 'waiting' | 'passed' | 'declined' | 'not_reached' | 'not_used'; text: string }
export type RelayItem = RelayTile | RelayGate;

interface RunFacts { agent: AgentName; status: string; tool_calls: readonly unknown[] }
/** A persisted approval record for this assessment. */
export interface ApprovalFacts { subject_type: string; status: string }
export interface FindingFacts { kind: string; status: string }

const ORDER: readonly { agent: AgentName; stage: string; job: string }[] = [
  { agent: 'reviewer', stage: 'Check the change', job: 'Reads the change and checks it does what was intended.' },
  { agent: 'scout', stage: 'Attack safely', job: 'Looks for places an attacker could get in.' },
  { agent: 'probe', stage: 'Attack safely', job: 'Tries each suspicion in a sealed-off test copy.' },
  { agent: 'trace', stage: 'Attack safely', job: 'Works out what a real weakness could reach.' },
  { agent: 'diagnose', stage: 'Plan the fix', job: 'Finds the root cause and plans a fix.' },
  { agent: 'patch', stage: 'Fix', job: 'Writes a proposed fix in an isolated copy.' },
  { agent: 'verify', stage: 'Prove', job: 'Re-runs the attack and the normal tests on the fix.' },
  { agent: 'fortify', stage: 'Prevent', job: 'Suggests how to stop it coming back.' },
];

const STATUS_TEXT: Record<RelayStatus, string> = {
  not_run: 'Has not run',
  not_needed: 'Not needed',
  not_reached: 'Not reached',
  queued: 'Waiting to start',
  running: 'Started',
  done: 'Finished',
  failed: 'Failed',
  cancelled: 'Cancelled',
};

const SETTLED_STATES: ReadonlySet<AssessmentState> = new Set(['COMPLETED', 'FAILED', 'CANCELLED', 'BUDGET_EXHAUSTED']);

/**
 * The reason the orchestrator recorded for ending the chain early, from its persisted
 * state_changed events (e.g. "no confirmed findings"). The run pauses on skipped phases
 * only while it still owes a functional approval, so either form may appear.
 */
export function earlyEndNote(events: readonly { type: string; state?: string | null; message: string }[]): string | null {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (!e || e.type !== 'assessment.state_changed') continue;
    const skipped = e.message.match(/^skipped \((.+)\);/);
    if (skipped?.[1]) return skipped[1];
    // A bare "state -> REPORTING" is the state machine's log line, not a reason a person can read.
    if (e.state === 'REPORTING' && e.message && !e.message.startsWith('state ->')) return e.message;
  }
  return null;
}

/** Statuses that only exist after a test confirmed the weakness. Closed, accepted-risk, stale and inconclusive are not on this list. */
const CONFIRMED_STATUSES: ReadonlySet<string> = new Set(['validated', 'diagnosed', 'patch_proposed', 'verified', 'patch_rejected', 'unresolved', 'hardened']);

const plural = (n: number, one: string, many = `${one}s`): string => `${n} ${n === 1 ? one : many}`;

export function relaySummary(
  items: readonly RelayItem[],
  findings: readonly FindingFacts[],
): {
  behaviour: number;
  suspicions: number;
  confirmed: number;
  fixesVerified: number;
  finished: number;
  skipped: number;
  total: number;
} {
  const agents = items.filter((item): item is RelayTile => item.kind === 'agent');
  const securityFindings = findings.filter(finding => finding.kind === 'security');
  return {
    behaviour: findings.filter(finding => finding.kind === 'functional').length,
    suspicions: securityFindings.length,
    confirmed: securityFindings.filter(finding => CONFIRMED_STATUSES.has(finding.status)).length,
    fixesVerified: findings.filter(finding => finding.status === 'verified' || finding.status === 'hardened').length,
    finished: agents.filter(item => item.status === 'done').length,
    skipped: agents.filter(item => item.status === 'not_needed' || item.status === 'not_reached').length,
    total: agents.length,
  };
}

function statusOf(runs: readonly RunFacts[], state: AssessmentState): RelayStatus {
  const latest = runs[runs.length - 1];
  if (!latest) {
    // A completed assessment means the chain legitimately ended before this agent's
    // step (recorded as a skip note). Any other terminal state means the run stopped
    // first — neither is a silent gap.
    if (state === 'COMPLETED') return 'not_needed';
    if (SETTLED_STATES.has(state)) return 'not_reached';
    return 'not_run';
  }
  if (latest.status === 'succeeded') return 'done';
  if (latest.status === 'failed' || latest.status === 'cancelled' || latest.status === 'queued' || latest.status === 'running') return latest.status;
  return 'not_run';
}

function handoff(agent: AgentName, status: RelayStatus, findings: readonly FindingFacts[], skipNote: string | null): string {
  if (status === 'not_needed') {
    return skipNote ? `Not needed — the run ended early: ${skipNote}.` : 'Not needed — the run ended before this step had work.';
  }
  if (status === 'not_reached') return 'The run ended before this step was reached.';
  if (status === 'not_run') return 'Nothing handed on yet.';
  if (status === 'failed') return 'Stopped with an error, so nothing was handed on.';
  if (status === 'cancelled') return 'Cancelled before handing anything on.';
  if (status !== 'done') return 'No finished result recorded.';
  const sec = findings.filter(f => f.kind === 'security');
  switch (agent) {
    case 'reviewer': {
      const n = findings.filter(f => f.kind === 'functional').length;
      return n === 0 ? 'Recorded no behaviour problems.' : `Recorded ${plural(n, 'behaviour problem')}.`;
    }
    case 'scout':
      return sec.length === 0 ? 'Recorded no security suspicions.' : `Passed ${plural(sec.length, 'suspicion')} to Probe.`;
    case 'probe': {
      const refuted = sec.filter(f => f.status === 'refuted').length;
      const open = sec.filter(f => f.status === 'hypothesis').length;
      const inconclusive = sec.filter(f => f.status === 'inconclusive').length;
      const confirmed = sec.filter(f => CONFIRMED_STATUSES.has(f.status)).length;
      const parts = [
        confirmed ? `${confirmed} confirmed` : null,
        refuted ? `${refuted} ruled out` : null,
        inconclusive ? `${inconclusive} inconclusive` : null,
        open ? `${open} still marked unconfirmed` : null,
      ].filter(Boolean);
      return parts.length ? `Test results: ${parts.join(', ')}. Each finding shows its recorded test.` : 'Finished. Each finding shows its recorded test.';
    }
    case 'verify': {
      const accepted = findings.filter(f => f.status === 'verified' || f.status === 'hardened').length;
      const rejected = findings.filter(f => f.status === 'patch_rejected').length;
      if (accepted === 0 && rejected === 0) return 'Finished. Each finding shows its recorded verdict.';
      return [accepted ? `${plural(accepted, 'fix', 'fixes')} accepted` : null, rejected ? `${rejected} rejected` : null].filter(Boolean).join(', ') + '.';
    }
    default:
      return 'Finished and handed on. Details are on each finding.';
  }
}

export function agentRelay(input: { runs: readonly RunFacts[]; findings: readonly FindingFacts[]; state: AssessmentState; approvals?: readonly ApprovalFacts[] | null; skipNote?: string | null }): RelayItem[] {
  const skipNote = input.skipNote ?? null;
  const items: RelayItem[] = [];
  for (const step of ORDER) {
    if (step.agent === 'patch') items.push(gate(input));
    const runs = input.runs.filter(r => r.agent === step.agent);
    const status = statusOf(runs, input.state);
    items.push({
      kind: 'agent', agent: step.agent, label: agentRole(step.agent).label, stage: step.stage, job: step.job,
      status, statusText: STATUS_TEXT[status], handoff: handoff(step.agent, status, input.findings, skipNote),
    });
  }
  return items;
}

function gate(input: { runs: readonly RunFacts[]; state: AssessmentState; approvals?: readonly ApprovalFacts[] | null }): RelayGate {
  if (input.state === 'AWAITING_APPROVAL') return { kind: 'gate', status: 'waiting', text: 'Waiting for a person to approve a fix. No code is changed until then.' };
  // The approval record is the only evidence of a decision; a patch run proves nothing about who approved.
  if (!input.approvals) return { kind: 'gate', status: 'not_reached', text: 'The approval record could not be read, so whether a person approved is unknown.' };
  const remediation = input.approvals.filter(a => a.subject_type === 'remediation');
  if (remediation.some(a => a.status === 'approved')) return { kind: 'gate', status: 'passed', text: 'A person approved building a fix.' };
  if (remediation.some(a => a.status === 'declined')) return { kind: 'gate', status: 'declined', text: 'A person declined the fix. No fix was built.' };
  if (remediation.some(a => a.status === 'pending')) return { kind: 'gate', status: 'waiting', text: 'Waiting for a person to approve a fix. No code is changed until then.' };
  const done = input.state === 'COMPLETED' || input.state === 'FAILED' || input.state === 'CANCELLED' || input.state === 'BUDGET_EXHAUSTED';
  if (done) return { kind: 'gate', status: 'not_used', text: 'No approval record: no fix was approved or built.' };
  return { kind: 'gate', status: 'not_reached', text: 'A person must approve before any fix is built.' };
}

/**
 * One sentence on what the non-live model turns were, built per provider mode.
 * Only fake/replay turns are "scripted"; deterministic runs made no model call;
 * live turns are counted as live. Empty when every turn was live.
 */
export function providerNote(counts: Iterable<readonly [string, number]>): string {
  const entries = [...counts];
  if (entries.length === 0 || entries.every(([mode]) => mode === 'live')) return '';
  const part = (mode: string, n: number): string => {
    if (mode === 'live') return `${n} from a live model`;
    if (mode === 'fake') return `${n} scripted`;
    if (mode === 'replay') return `${n} replayed from a recording`;
    if (mode === 'none') return `${n} with no model call`;
    return `${n} from an unrecognised provider mode (${mode})`;
  };
  return `Tool execution, sandbox checks, tests and persistence are still real. Model replies: ${entries.map(([m, n]) => part(m, n)).join(', ')}.`;
}
