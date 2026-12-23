# Ari pilot brief — connect code and database safely

A founder should be able to answer three questions on Overview. What did Ari check? What can it access? What should I do next?

## Product decision

Connect a repository and its deployed database separately. Show whether the intended access rules match the deployed configuration, when they were last checked, and whether a tested change actually shipped. A GitHub connection alone cannot answer those questions. Keep the first run in Ari’s existing visual style, with one next action and expandable details.

## What the research supports

- [Lovable security](https://docs.lovable.dev/features/security) already covers code, database access and dependencies. Compete on showing which version was tested, which permission changed and whether the repair worked after deployment.
- [Supabase OAuth](https://supabase.com/docs/guides/integrations/build-a-supabase-integration) supports scoped consent. [Project listing](https://supabase.com/docs/reference/api/v1-list-all-projects) requires projects:read. [Advisors](https://supabase.com/docs/guides/observability/advisors) warn that findings can be intentional. Start here.
- [Firebase Rules](https://firebase.google.com/docs/reference/rules/rest/v1/projects.rulesets/get) supports fetching a ruleset with firebase.readonly. Resolve the active release before fetching source. [Emulator tests](https://firebase.google.com/docs/rules/unit-tests) support synthetic identities. A rules test says nothing about privileged server code bypassing client rules. Check the scope’s full reach and Google consent requirements before launch.
- [Railway OAuth](https://docs.railway.com/integrations/oauth) supports choosing resources. [Railway Postgres](https://docs.railway.com/databases/postgresql) needs separate database connectivity. Start with project and service selection only if provider permissions are narrow enough. Never retrieve environment variables to obtain credentials. Evaluate a customer-run, metadata-only report inside the private network. No database coverage until that report is independently verified.
- [GitHub Autofix](https://docs.github.com/en/code-security/responsible-use/security-and-quality-ai-features) evaluates suggestions against existing tests. Measure Ari on known-safe and known-broken fixtures, including owner access retained, other users denied and failed checks counted as unknown.

## Pilot journey

1. **Connect GitHub** — choose one repository. Show the branch, last commit reviewed, automatic review status, filters and a plain reason when skipped.
2. **Connect your database** — choose a provider, sign in on its site, select the project and environment, confirm the repository mapping. Allow Skip. No pasted password, URL or service key in the default flow. Show unavailable providers as unavailable.
3. **See what changed** — separate code review, deployed configuration, synthetic test and production verification. Show the last successful check and any newer failed attempt. Never show a green result during loading, errors or partial coverage.
4. **Choose how fixes arrive** — manual, automatic pull request, or owner-authorized automatic commits for eligible verified changes. Show the effective mode and its scope before saving. Never infer authorization to change production data from repository write permission.
5. **Recheck** — review eligible pushes and monitor supported provider changes separately. A 47-day-old result belongs to a specific review. Preserve history, avoid counting repeats as new problems, and never infer a fix from an absent observation. Give the next step instead of asking the founder to decide whether a guess is real.

## Current implementation and release gates

Ari’s Supabase page asks for a project reference or URL before authorization. The provider checks for one matching project and exact read scopes. The monitor reads storage bucket settings and security advisors. This is not a full database test. Prefer a provider project picker. Verify single-project consent in a disposable account before removing the explicit reference check. If the grant is broader than intended, refuse it. Firebase and Railway sign-in for Ari remain proposals.

Require owner consent, exact redirects, short-lived single-use state tied to the account and project, PKCE where supported, encrypted tokens and isolated tenant storage. Never log tokens or send database contents to a model. Explain exactly which metadata and code snippets can leave the project. Test wrong account, wrong environment, replay, revocation during queued work, expired credentials, provider downtime, disconnect and deletion. Stop background jobs on disconnect. Provide a clear revoke path and retention policy. No live tests against customer data to prove a suspicion.

Pilot success means a new founder can connect without help, explain what was checked, see why a change was blocked and turn automation off. Track completion, time to first verified result, repeat alerts, false positives by rule, successful rechecks and reverted changes. Require real evidence before claiming accuracy or pilot readiness.
