# Master Plan: Connect, check, fix

> Status: in progress. The owner asked for this to be built and settled D1-D6 on 2026-12-23. Revised the same day after provider research; the revision (marked *rev 2*) waits for the owner's confirmation. Everything under Assumptions is a default they have not confirmed.

## Unverified

| Claim | What would verify it |
|---|---|
| Ari's Supabase app can turn on project selection. Supabase describes it as beta, so the setting may be missing [S2] | Look in the app's settings; if missing, a Supabase support ticket |
| Which Railway permission covers project and service settings, and whether it also exposes variables | The Railway scopes page, which couldn't be opened from this session, then one real sign-in |
| How Google classifies `firebase.readonly`, which decides whether it reviews Ari [S6] | The label shown when adding the scope in Google Cloud |
| `FIX_PROOF_DATABASE_URL` and `ALLOW_AUTO_DELIVERY` in production | Railway settings, before phase 7 |
| A first-time founder understands the new screens | A real person doing `docs/pilot/first-run.md` (issue #1301) |

## Objective

A founder with no security background connects a repo, optionally signs in to their database provider, and sees whether their app is OK, what Ari really tested, and what Ari fixed. With one switch on, Ari fixes proven problems without asking again. Tier L.

Decisions:

- D1: merge to main once every required test passes. Merging `main` updates the live website (`vercel.json`).
- D2: when automatic fixing is turned on, tested fixes go straight to main unless the owner picks pull requests.
- D3: Supabase then Firebase are the first sign-ins to make ready for real users.
- D4 (*rev 2*): once the new code is live and tested, turn on `ALLOW_AUTO_DELIVERY` in production. Each project owner still has to switch automatic fixing on.
- D5 (*rev 2*): each connection is rechecked once a day, plus "Check now".
- D6 (*rev 2*): disconnecting deletes the sign-in and every result saved from it.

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
| F10 | Disconnect removes the credential and all saved results; daily recheck runs without a click | D5, D6 |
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
| E19 | F5 | Supabase access covers the whole organization, or more than one project | Refused with a plain message: connect again and pick just one | API test |
| E20 | F5 | Neon sign-in without a partner agreement | Shown as not available; Neon apps still get the code checks | UI and API tests |
| E21 | F5 | Railway or Neon returns no refresh token | Not marked connected; asks to try again | API test |
| E22 | F10 | Disconnect, then connect the same project again | Starts clean; no old results return | API test |
| E23 | F10 | Provider limits requests during daily checks | Waits and retries later; earlier results stay | Worker test |
| E24 | F5 | Double click on Connect, or two tabs | Only the newest sign-in counts | API test |
| E25 | F6, N3 | Very long project names, 200 problems, no problems | Wraps, scrolls inside the page, plain empty message | UI test |

## Tech Stack

No new framework, service or dependency. FastAPI, PostgreSQL, the existing job queue and Next.js (`frontend/package.json`) stay. Connector credentials reuse the encrypted private volume already used for Supabase (`backend/backend/supabase_oauth.py`).

Alternatives rejected: pasted database URLs hand Ari a password that can read customer rows (breaks N1). A hosted connector broker would hold customers' credentials with a third party (breaks N1).

### Stack Verdict: how Ari gets database facts

| Provider | Choice | Why it fits | Cost |
|---|---|---|---|
| Supabase | Its own sign-in, one project | Read scopes for projects, database and storage; the reply lists the granted projects, so Ari can refuse anything wider (N1) [S1][S3] | Needs project selection turned on, which can't be undone [S2] |
| Firebase | Google sign-in with `firebase.readonly` | That one scope reads the project list and the live rules' source (F6) [S4][S5] | Google may review the app first; unreviewed apps are capped at 100 new users [S6] |
| Railway | Login with Railway | Shows whether a database is open to the internet (F6) [S7] | Can't see inside the database |
| Neon | Its own sign-in, built but switched off | Same flow as the others | Only for Neon's commercial partners [S8], so no real user can use it yet |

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
| 7 | Go live: owner registers the Supabase and Firebase apps, D4 is set, one real sign-in each on disposable projects | none | Each connects, checks and disconnects for real |

## Pitfalls

- A repository permission never implies permission to change a live database. Fixes are migration files; they take effect when the owner deploys them.
- Railway sign-in shows hosting settings, not what is inside the database. The screen must say so.
- The labelled corpus is synthetic. Its numbers are not real-world accuracy.

- Supabase's project selection can't be turned off once saved. Try it on a separate test app first [S2].
- Railway only returns a refresh token with both `offline_access` and `prompt=consent` [S7]. Neon needs both `offline` and `offline_access` [S8].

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
- Whole-organization Supabase access stays refused, even if that means Supabase sign-in waits for the beta setting.
- Neon stays hidden behind "not available" rather than asking users for a password or key.
- Database fixes need a separate, isolated database server to test in (`backend/backend/settings.py:193`). If production has none, database fixes stay drafts until the owner approves adding one, because it may cost money.
- The existing Supabase check keeps its current schedule.

## Sources

- S1: https://github.com/supabase/supabase/blob/master/apps/docs/content/guides/integrations/build-a-supabase-oauth-integration.mdx
- S2: https://github.com/supabase/supabase/blob/master/apps/docs/content/guides/integrations/build-a-supabase-oauth-integration/scoped-access.mdx
- S3: https://github.com/supabase/supabase/blob/master/apps/docs/content/guides/integrations/build-a-supabase-oauth-integration/update-for-scoped-access.mdx
- S4: https://firebaserules.googleapis.com/$discovery/rest?version=v1
- S5: https://firebase.googleapis.com/$discovery/rest?version=v1beta1
- S6: https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification
- S7: https://docs.railway.com/integrations/oauth/login-and-tokens (read through search extracts)
- S8: https://github.com/neondatabase/website/blob/main/content/docs/guides/oauth-integration.md
