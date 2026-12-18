'use client';

import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Reveal } from '@/components/reveal';
import { BRAND_NAME } from '@/components/brand';

/*
 * Scroll-told landing chapters (pattern study of kairo.security, own implementation).
 * Each chapter is a tall "track" whose inner stage is sticky; scroll progress through the
 * track (0..1) drives the scene. Under reduced motion, or below the lg breakpoint, tracks
 * collapse to normal flow and scenes render their final, fully readable state.
 */

export function useTrack<T extends HTMLElement>(): [React.RefObject<T | null>, number, boolean] {
  const ref = useRef<T>(null);
  const [p, setP] = useState(1);
  const [sticky, setSticky] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const mq = window.matchMedia('(min-width: 1024px) and (prefers-reduced-motion: no-preference)');
    let measureFrame = 0;
    let smoothFrame = 0;
    let target = 1;
    let progress = 1;
    // Only a chapter on screen measures itself and re-renders; the others sit still.
    let visible = true;
    const smooth = () => {
      smoothFrame = 0;
      const delta = target - progress;
      progress = Math.abs(delta) < 0.001 ? target : progress + delta * 0.3;
      el.style.setProperty('--p', progress.toFixed(4));
      setP(progress);
      if (progress !== target) smoothFrame = requestAnimationFrame(smooth);
    };
    const update = () => {
      measureFrame = 0;
      setSticky(mq.matches);
      if (!mq.matches) {
        target = 1;
        progress = 1;
        el.style.setProperty('--p', '1');
        setP(1);
        return;
      }
      const r = el.getBoundingClientRect();
      const total = r.height - window.innerHeight;
      target = total <= 0 ? 1 : Math.min(1, Math.max(0, -r.top / total));
      if (!smoothFrame) smoothFrame = requestAnimationFrame(smooth);
    };
    const schedule = () => { if (visible && !measureFrame) measureFrame = requestAnimationFrame(update); };
    const io = typeof IntersectionObserver === 'undefined' ? null : new IntersectionObserver(([entry]) => {
      visible = entry?.isIntersecting ?? true;
      // One last measurement on the way out, so the scene settles at its start or end state.
      if (!measureFrame) measureFrame = requestAnimationFrame(update);
    });
    io?.observe(el);
    window.addEventListener('scroll', schedule, { passive: true });
    window.addEventListener('resize', schedule);
    mq.addEventListener('change', schedule);
    schedule();
    return () => {
      cancelAnimationFrame(measureFrame);
      cancelAnimationFrame(smoothFrame);
      io?.disconnect();
      window.removeEventListener('scroll', schedule);
      window.removeEventListener('resize', schedule);
      mq.removeEventListener('change', schedule);
    };
  }, []);
  return [ref, p, sticky];
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

/** Extra track, in steps, the last step keeps after it opens, so it is read before the chapter scrolls away. */
const LAST_STEP_HOLD = 0.5;

/** Which of `count` equal scroll steps progress `p` (0..1) is in; the last step also gets the hold. */
export function chapterStep(p: number, count: number): number {
  return Math.min(count - 1, Math.floor(clamp01(p) * (count + LAST_STEP_HOLD)));
}

function LandingVignette({ kind }: { kind: 'agents' | 'shield' | 'clock' | 'patrol' }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 100 100" className={`landing-vignette landing-vignette-${kind}`}>
      {kind === 'agents' && (
        <>
          <g className="vignette-ant" fill="none" stroke="currentColor" strokeWidth="2">
            <path d="M18 54h18m-13-4-5-7m13 7 5-7m-14 12-5 8m14-8 5 8M45 36h16m-12-4-5-7m13 7 5-7m-13 12-5 8m13-8 5 8" />
            <circle cx="21" cy="54" r="4" /><circle cx="34" cy="54" r="5" />
            <circle cx="48" cy="36" r="4" /><circle cx="60" cy="36" r="5" />
          </g>
          <circle className="vignette-threat" cx="82" cy="28" r="5" fill="#e5a5a5" />
        </>
      )}
      {kind === 'shield' && (
        <path className="vignette-shield" d="M50 12 78 23v20c0 20-12 35-28 45C34 78 22 63 22 43V23l28-11Zm-12 34 9 9 17-20" fill="none" stroke="currentColor" strokeWidth="3" strokeLinejoin="round" />
      )}
      {kind === 'clock' && (
        <>
          <circle cx="50" cy="50" r="34" fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="3 5" />
          <path className="vignette-clock-hand" d="M50 50V25M50 50l17 10" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
        </>
      )}
      {kind === 'patrol' && (
        <>
          <path d="M14 72c18-32 34-40 52-20s16 15 22 2" fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="2 6" />
          <circle className="vignette-patrol-dot" cx="16" cy="69" r="5" fill="currentColor" />
          <circle cx="68" cy="52" r="3" fill="currentColor" />
          <circle cx="88" cy="54" r="3" fill="currentColor" />
        </>
      )}
    </svg>
  );
}

/* ---------- 1. The problem ---------- */

const TICKS = 12;
const TICK_X = [4, 11, 17, 26, 31, 39, 47, 55, 62, 70, 79, 88];
const SNAPSHOT_CAUGHT = new Set([1, 6, 7]); // a scan at publish and a question to a chatbot each see a moment
const PROBLEM_LINES = [
  { title: 'Your AI tool built it in an afternoon.', body: 'Lovable, Bolt, Cursor or Claude Code wrote the app, the database and the rules for who can read it. The app works, so it looks finished.' },
  { title: 'A one-time check misses the next push.', body: 'A scan at publish, or a chat you remember to open, sees one moment. Then a prompt rewrites a policy and nobody looks again.' },
  { title: 'Every push, checked.', body: 'Ari checks each push the way a stranger would, and tells you in plain words what they could read or change.' },
];

export function ProblemScene() {
  const [ref, p, sticky] = useTrack<HTMLDivElement>();
  const phase = p < 0.34 ? 0 : p < 0.67 ? 1 : 2;
  const shown = Math.max(1, Math.ceil(clamp01(p / 0.3) * TICKS));
  const lens = clamp01((p - 0.7) / 0.25);
  const caught = (n: number) => (phase >= 1 && SNAPSHOT_CAUGHT.has(n)) || (phase === 2 && (TICK_X[n] ?? 100) <= lens * 92);
  const count = TICK_X.filter((_, n) => caught(n)).length;

  return (
    <div ref={ref} className="story-track story-track-3 bleed bleed-night">
      <section aria-labelledby="problem-title" className="story-stage relative flex flex-col justify-center py-16">
        <p className="kicker">The problem</p>
        <h2 id="problem-title" className="sr-only">Why every push needs checking</h2>
        <div className="story-swap mt-4 min-h-[9.5rem] max-w-3xl md:min-h-[8.5rem]">
          {PROBLEM_LINES.map((line, n) => (
            <div key={line.title} className="story-swap-item" data-on={phase === n || undefined} aria-hidden={sticky ? phase !== n : undefined}>
              <p className="display text-3xl font-semibold md:text-5xl">{line.title}</p>
              <p className="mt-3 max-w-xl text-sm text-muted md:text-base">{line.body}</p>
            </div>
          ))}
        </div>

        <p className="label-mono mt-10 text-faint">Illustration, not measured</p>
        <div className="relative mt-10" aria-hidden="true">
          <span className="label-mono absolute -top-8 left-0 rounded-md bg-night px-2 py-1 text-white" data-testid="problem-count">
            {count} of {TICKS} pushes checked
          </span>
          <span className="label-mono absolute -top-8 right-0 text-faint">This week</span>
          <div className="story-timeline">
            {TICK_X.map((x, n) => (
              <span key={x} className="story-tick" data-shown={n < shown || undefined} data-caught={caught(n) || undefined} style={{ left: `${x}%` }} />
            ))}
            <span className="story-pill" data-on={phase === 1 || undefined} style={{ left: '7%' }}>Scan at publish</span>
            <span className="story-pill" data-on={phase === 1 || undefined} style={{ left: '43%' }}>Asked a chatbot</span>
            <span className="story-lens" data-testid="story-timeline-capsule" style={{ width: `${Math.max(phase === 2 ? 8 : 0, lens * 96)}%`, opacity: phase === 2 ? 1 : 0 }}>
              <span className="label-mono truncate">{BRAND_NAME} checks every push</span>
            </span>
          </div>
          <div className="label-mono mt-3 flex justify-between text-faint">
            <span>Mon</span><span>Tue</span><span>Wed</span><span>Thu</span><span>Fri</span>
          </div>
        </div>
        <LandingVignette kind="agents" />
      </section>
    </div>
  );
}

/* ---------- 2. How it works: connect, see it, fix it, proven fixed ---------- */

const HOW = [
  {
    label: 'Connect', title: 'Connect your GitHub repo',
    body: 'Install the Ari GitHub App on one repository. Ari reads your Supabase migrations and the code your site ships, then checks again on every push.',
    file: 'vibe-notes',
    lines: [['ok', 'repository connected', ''], ['run', 'first full check', 'started'], ['ok', 'push to main', 're-checked']],
  },
  {
    label: 'See it', title: 'See what a stranger can see',
    body: 'Each problem in plain words: what leaks, who can reach it and why it matters. Anything read only from code is marked Suspected until something proves it.',
    file: 'what a stranger can see',
    lines: [['bad', 'notes: row-level security is off', 'Suspected'], ['bad', 'profiles: anyone can change any row', 'Suspected'], ['bad', 'service key shipped to the browser', 'Suspected']],
  },
  {
    label: 'Fix it', title: 'Press Fix it',
    body: 'Ari writes the migration and runs it on a throwaway database with two test users. Strangers must lose access and owners must keep theirs, or no pull request is opened.',
    file: 'throwaway database',
    lines: [['add', 'enable row level security', 'notes'], ['ok', 'stranger reads notes', '2 to 0'], ['ok', 'owner edits own note', 'still works']],
  },
  {
    label: 'Proven fixed', title: 'Merge it. Ari checks again.',
    body: 'You review and merge one pull request; Ari never merges for you. The next push is checked, and the problem is marked Proven fixed only when it is gone.',
    file: 'pull request',
    lines: [['ok', 'one pull request opened', ''], ['run', 'merged, push re-checked', ''], ['ok', 'Proven fixed', '']],
  },
] as const;

const MARK: Record<string, string> = { ok: '✓', q: '?', bad: '✕', run: '›', del: '−', add: '+' };

export function HowItWorks() {
  const [ref, p] = useTrack<HTMLDivElement>();
  const active = chapterStep(p, HOW.length);

  return (
    <div ref={ref} className="story-track story-track-how bleed bleed-ink text-white" id="how">
      <section aria-labelledby="how-title" className="story-stage story-rain relative flex flex-col justify-center py-16">
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1.2fr_1fr] lg:items-end">
          <div>
            <p className="kicker kicker-ghost">How it works</p>
            <h2 id="how-title" className="display mt-3 text-3xl font-semibold md:text-5xl">From a leak<br /><span className="text-white/60">to a proven fix.</span></h2>
          </div>
          <p className="max-w-md text-sm text-white/70">
            Four steps and one pull request. Nothing in your app changes until you merge it.
          </p>
        </div>
        <ol className="story-cards mt-10">
          {HOW.map((card, n) => (
            <li key={card.label} className="story-card" data-active={active === n || undefined}>
              <span className="story-card-num" aria-hidden="true">{n + 1}</span>
              <div className="story-card-body">
                <p className="label-mono mb-2 text-white/60">Example from our sample app</p>
                <div className="story-window" aria-hidden="true">
                  <p className="story-window-bar"><span>{card.file}</span><span>{BRAND_NAME}</span></p>
                  {card.lines.map(([kind, text, note], line) => (
                    <p key={text} className="story-window-line" data-kind={kind} data-testid={n === 0 && line === 0 ? 'story-events-line' : undefined}>
                      <span className="w-4 shrink-0">{MARK[kind]}</span><span className="flex-1 truncate">{text}</span>{note && <span className="text-faint">{note}</span>}
                    </p>
                  ))}
                </div>
                <h3 className="mt-5 text-xl font-semibold md:text-2xl">{card.title}</h3>
                <p className="mt-2 max-w-md text-sm text-white/70">{card.body}</p>
              </div>
              <span className="story-card-label label-mono">{card.label}</span>
            </li>
          ))}
        </ol>
        <LandingVignette kind="shield" />
        <LandingVignette kind="patrol" />
      </section>
    </div>
  );
}

/* ---------- 3. What a stranger saw (the live check on our sample app) ---------- */

const WALK = [
  { title: 'Open the site like a visitor', body: 'Only a site that serves your project\'s token file, so nobody can point Ari at an app they do not own.' },
  { title: 'Take the key it ships', body: 'The Supabase address and public key sit in the JavaScript every visitor downloads.' },
  { title: 'Ask for the data', body: 'Every table and bucket the site uses, first as a stranger, then as one test user.' },
  { title: 'Show what came back', body: 'Row counts and redacted samples, not guesses. Press Fix it, and the same check runs again after.' },
];

/** The live check's answers in the demo report (examples/vibe-notes-supabase/DEMO_REPORT.md). */
const SEEN = [
  { what: 'public.notes', got: '6 rows', from: 1 },
  { what: 'public.profiles', got: '3 emails', from: 2 },
  { what: 'bucket invoices', got: '3 files', from: 2 },
];

export function Walkthrough() {
  const [ref, p] = useTrack<HTMLDivElement>();
  const step = Math.min(WALK.length - 1, Math.floor(p * WALK.length * 0.999));

  return (
    <div ref={ref} className="story-track story-track-4">
      <section aria-labelledby="walk-title" className="story-stage relative grid content-center gap-10 py-16 lg:grid-cols-[1fr_1.3fr] lg:items-center">
        <div>
          <p className="kicker">What a stranger saw</p>
          <h2 id="walk-title" className="display mt-3 text-3xl font-semibold md:text-4xl">We pointed Ari at<br /><span className="text-muted">an app like yours.</span></h2>
          <ol className="mt-8 space-y-1">
            {WALK.map((s, n) => (
              <li key={s.title} className="story-step" data-active={step === n || undefined} data-done={n < step || undefined}>
                <p className="text-lg font-semibold">{s.title}</p>
                <p className="story-step-body text-sm text-muted">{s.body}</p>
              </li>
            ))}
          </ol>
        </div>
        <figure>
          <div className="stranger-view" data-step={step} data-testid="stranger-view">
            <p className="stranger-url"><span aria-hidden="true" className="stranger-dot" />vibe-notes, as a stranger</p>
            <table className="stranger-table">
              <caption className="sr-only">What a stranger could read from the sample app</caption>
              <thead><tr><th scope="col">Asked for</th><th scope="col">Got back</th></tr></thead>
              <tbody>
                {SEEN.map(row => (
                  <tr key={row.what} data-seen={step >= row.from || undefined}>
                    <th scope="row">{row.what}</th><td>{row.got}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="stranger-redacted" data-seen={step >= 2 || undefined}>m•••@e•••&ensp;o•••@e•••&ensp;l•••@e•••</p>
            <p className="stranger-headline" data-seen={step >= 3 || undefined}>A stranger could read 3 users&rsquo; emails.</p>
          </div>
          <figcaption className="mt-3 max-w-md text-xs text-muted">
            From the demo report on our own sample app, served on our machine. The live check runs only on a site you prove you own,
            and is switched off for new projects until its security review is done.
          </figcaption>
        </figure>
        <LandingVignette kind="clock" />
      </section>
    </div>
  );
}

/* ---------- 4. Proof points: measured on our sample app ---------- */

function CountUp({ to, suffix = '' }: { to: number; suffix?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [v, setV] = useState(to);
  useEffect(() => {
    const el = ref.current;
    if (!el || to === 0 || window.matchMedia('(prefers-reduced-motion: reduce)').matches || typeof IntersectionObserver === 'undefined') return;
    let frame = 0;
    const io = new IntersectionObserver(entries => {
      if (!entries.some(e => e.isIntersecting)) return;
      io.disconnect();
      const start = performance.now();
      const tick = (now: number) => {
        const t = Math.min(1, (now - start) / 1200);
        setV(Math.round((1 - Math.pow(1 - t, 3)) * to));
        if (t < 1) frame = requestAnimationFrame(tick);
      };
      setV(0);
      frame = requestAnimationFrame(tick);
    }, { threshold: 0.6 });
    io.observe(el);
    return () => { io.disconnect(); cancelAnimationFrame(frame); };
  }, [to]);
  return <span ref={ref}>{v}{suffix}</span>;
}

const STATS: Array<{ value: ReactNode; tag: string; body: string }> = [
  { value: <CountUp to={4} suffix="/4" />, tag: 'Found', body: 'Holes we planted in a Lovable-style sample app, all found: security off on a table, an open write policy, a public bucket, a service key in the browser.' },
  { value: '2 to 0', tag: 'Proven', body: 'Notes a stranger could read before and after the fix, on a throwaway database. The owner could still edit their own.' },
  { value: 'Zero', tag: 'Rule', body: 'Pull requests opened without a passing proof. If the fix fails its own test, Ari tells you and opens nothing.' },
];

export function ProofStats(): ReactNode {
  return (
    <section aria-labelledby="proof-title" className="bleed bleed-ink story-rain py-16 text-white">
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1.2fr_1fr] lg:items-end">
        <div>
          <p className="kicker kicker-ghost">Proof, not promises</p>
          <h2 id="proof-title" className="display mt-3 text-3xl font-semibold md:text-5xl">Why not just ask a chatbot?</h2>
        </div>
        <p className="max-w-md text-sm text-white/70">
          A chatbot reads the code you paste and tells you what might be wrong. Ari asks your live app, runs its fix, and checks again on every push.
          The numbers below come from our own sample app; we have no customer numbers yet.
        </p>
        <p className="max-w-md text-sm text-white/70 lg:col-start-2" data-testid="cost-watch-next">
          Coming next, not in Ari yet: a warning before a runaway cloud or AI bill lands, from the same connection.
        </p>
      </div>
      <div className="mt-10 grid grid-cols-1 gap-3 md:grid-cols-3">
        {STATS.map((s, n) => (
          <Reveal key={s.body} className="story-stat" delay={n * 90}>
            <p className="label-mono flex justify-between text-white/50"><span>{s.tag}</span></p>
            <p className="stat-num mt-8 font-mono font-semibold tracking-tight">{s.value}</p>
            <p className="mt-3 text-sm text-white/70">{s.body}</p>
          </Reveal>
        ))}
      </div>
    </section>
  );
}
