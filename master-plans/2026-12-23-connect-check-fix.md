# Master Plan: Connect, check, fix

> Status: in progress. The owner asked for this work to be built and settled the three decisions under D1-D3 on 2026-12-23. Everything under Assumptions is a default they have not confirmed.

## Unverified

| Claim | What would verify it |
|---|---|
| Exact sign-in endpoints, scopes and PKCE support for Firebase (Google), Railway and Neon | Official docs, cited in `docs/planning/CONNECTOR_HANDOFF.md` by the connector work, then one real sign-in per provider |
| Supabase shows a single-project chooser when no project is named up front | One real consent with a disposable project |
| A first-time founder understands the new screens | A real person doing the checklist in `docs/pilot/first-run.md` (issue #1301) |

## Objective

A founder with no security background connects a repo, optionally signs in to their database provider, and sees whether their app is OK, what Ari really tested, and what Ari fixed. With one switch on, Ari fixes proven problems without asking again. Tier L.

Decisions:

- D1: merge to main once every required test passes. Merging `main` updates the live website (`vercel.json`).
- D2: when automatic fixing is turned on, tested fixes go straight to main unless the owner picks pull requests.
- D3: Supabase then Firebase are the first sign-ins to make ready for real users.

## References

| ID | Reference | Contributed |
|---|---|---|
| R1 | The owner's messages, 2026-12-22 and 23 | F1-F9 |
| R2 | `docs/planning/CONNECTOR_RESEARCH.md`, `docs/pilot/first-run.md` | Consent and evidence rules, first-run checklist |
| R3 | PRs #1302, #1303, #1313, #1315 | Existing work folded into this branch |

## Context

- No Firebase, Railway or Neon connector and no Connections screen was ever pushed, although an earlier session reported them as built.
- Direct commits are off in production unless `ALLOW_AUTO_DELIVERY` is set (`backend/backend/settings.py:269`). Staging only recommends (`settings.py:274`). Without `FIX_PROOF_DATABASE_URL` a database fix can only be drafted (`backend/backend/fixes.py:977`). These are the server-side reasons a fix looks "not allowed".
- Problems labels untested results "Not proven" (`frontend/app/(console)/projects/[projectId]/findings/page.tsx:16`), which leaves the judging to the user.
- Conventions: contracts first in `shared/`, real PostgreSQL in tests, no model output as proof, no attribution lines in commits.

## Requirements

| ID | Requirement | Source |
|---|---|---|
| F1 | Every setup guide surface uses the console's own components and colours | R1 |
| F2 | Overview answers in order: is my app OK, what did Ari find and test, what do I do next (at most one action) | R1, R2 |
| F3 | Problems separates tested and real, possible, and old. Old results never count in the headline and say they may already be fixed | R1 |
| F4 | The screen says which commit was checked, when, and whether new pushes are checked automatically | R1 |
| F5 | Sign in to Supabase, Firebase, Railway or Neon and pick a project. Nothing to paste | R1, D3 |
| F6 | A connected provider gets a real check with a plain result, and says what Ari can and can't check | R1, R2 |
| F7 | One "Fix problems automatically" switch. On means no further approval for eligible, tested fixes | R1, D2 |
| F8 | Fewer false alarms, measured on labelled safe and vulnerable examples, without missing more real problems | R1 |
| F9 | Database checks work for plain Postgres, Firebase, common ORMs, SQL and MongoDB code, not just Supabase | R1 |
| N1 | Read-only minimal scopes, encrypted credentials, no token in any log, response or model input, no customer rows read | R1, R2 |
| N2 | Never green while loading, after an error or after a partial check | R2 |
| N3 | Usable at 340 px wide, by keyboard, with 44 px touch targets | R2 |

## Edge Cases

| ID | Req | Case | Expected behaviour | Proof |
|---|---|---|---|---|
| E1 | F5 | Server has no app registered with a provider | "Not available yet", no dead button | UI and API tests |
| E2 | F5 | User cancels, link expires, is reused, or returns in another session | Plain message, nothing connected, can retry | API tests |
| E3 | F5 | Not an owner, or another customer's project | Refused; status readable by members only | Cross-tenant tests |
| E4 | F5 | Chosen project isn't in what the user granted | Refused, stays unconnected | API test |
| E5 | F6 | Provider is down during a check | Shown as failed; earlier problems and time stay | Worker test |
| E6 | F5, F6 | Access revoked at the provider | "Reconnect", no retry loop | Worker test |
| E7 | F6 | Disconnect while a check runs | The late result is thrown away, credential deleted | Worker test |
| E8 | F5 | No database, or one that isn't listed | Clear skip; code checks still run | UI test |
| E9 | F3 | All results come from an old commit | Not counted; "Check again" offered | Unit and browser tests |
| E10 | F2 | No review yet, running, or failed | Each has its own message and one action | Unit tests |
| E11 | F7 | The fix fails its test or the result is unclear | Nothing is delivered; says why | Backend test |
| E12 | F7 | Owner who turned it on is removed | Automatic fixing stops | Backend test |
| E13 | F7 | Main moved or is protected | Pull request instead, never a force-push | Backend test |
| E14 | F7 | The same push is delivered twice | One fix | Backend test |
| E15 | F7 | Server forbids direct commits | Screen says fixes arrive as pull requests | UI test |
| E16 | F8 | Weak rule tightened in a later migration, commented-out SQL, server-only key, intended public read | No finding | Labelled corpus |
| E17 | F9 | Plain Postgres with no browser access and no row rules | No row-rule finding | Labelled corpus |
| E18 | F5 | Existing Supabase connections | Keep working unchanged | Existing Supabase tests |

## Tech Stack

No new framework, service or dependency. FastAPI, PostgreSQL, the existing job queue and Next.js (`frontend/package.json`) stay. Connector credentials reuse the encrypted private volume already used for Supabase (`backend/backend/supabase_oauth.py`).

Alternatives rejected: pasted database URLs hand Ari a password that can read customer rows (breaks N1). A hosted connector broker would hold customers' credentials with a third party (breaks N1).

## Architecture

Contract: `shared/shared/connections.py`. Routes: `docs/planning/CONNECTOR_HANDOFF.md`. Sign-in stores a pending state, the callback verifies it once, the owner picks a project, the provider confirms it, then a queued job checks it. A generation number on each connection rejects late results (E7).

## Implementation Phases

| Phase | Work | Branch | Done when |
|---|---|---|---|
| 1 | Connector backend: F5, F6, N1 | `work/connectors` | E1-E7, E18 pass on real PostgreSQL |
| 2 | Connections screen: F5, F6, N2, N3 | `work/connections-ui` | Every state tested and seen at 340 px and desktop |
| 3 | Clear first run, Overview, Problems: F1-F4 | `work/clarity` | E9, E10 pass and the browser suite is green |
| 4 | Accuracy and wider databases: F8, F9 | `work/accuracy` | Before and after numbers committed; no drop in caught problems |
| 5 | Automatic fixing: F7 | `work/autofix` | Push to delivered fix with no approval; E11-E15 pass |
| 6 | Combine, review security, run everything, merge | `claude/nice-goldberg-h2r4p9` | All 18 required checks pass, then merge (D1) |

## Pitfalls

- A repository permission never implies permission to change a live database. Fixes are migration files; they take effect when the owner deploys them.
- Railway sign-in shows hosting settings, not what is inside the database. The screen must say so.
- The labelled corpus is synthetic. Its numbers are not real-world accuracy.

## Verification

`make check`, `uv run mypy`, `make test`, the `security-agents` and `code-review` suites, frontend lint, types, unit tests and build, `tests/e2e/stack.py`, then the required GitHub checks. Screens are looked at, not only tested.

## Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| A provider behaves differently from its docs | Medium | A sign-in fails | Fails closed; stays unavailable until registered and tried once |
| Automatic commits break an app | Low | High | Opt-in, tested fixes only, pull request when main moved |
| Five parallel branches conflict | High | Low | Separate file ownership, full rerun after combining |

## Out of Scope

Registering sign-in apps with providers (needs the owner's accounts), reading customer rows, changing a live database, paid services.

## Assumptions

- Automatic fixing stays off until an owner turns it on.
- Ari keeps old results for history rather than deleting them.
- Recommended owner step: set `ALLOW_AUTO_DELIVERY=true` in production, which D2 needs. Not changed by this work.
