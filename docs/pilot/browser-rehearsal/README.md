# First project in Chromium

**Release concern.** A founder can leave setup believing a check is running when no assessment started. The overview can also promise ongoing coverage that the founder declined.

The public landing page's **Check my app** took me through **Continue with GitHub** to GitHub sign-in for Ari Security. This browser had no GitHub session. Everything below ran locally against 9c5e9037, with real browser cookies, Next.js, FastAPI, disposable PostgreSQL, the worker, and a local Git checkout. GitHub responses and model turns were scripted. This does not validate live OAuth, provider access, or delivery to GitHub.

## Repeat the customer journey

Use the local manual stack in frontend/tests/e2e/stack_manual.py with development sign-in. The stock fixture only lists already connected repositories. For this run a temporary fixture supplied a new organization and the following inputs.

1. Sign in through the form as a fresh development user. Give that user a simulated private GitHub listing for founder-lab/payments-lite on main and include it in the fake installation repository lookup. Without that method the manual GitHub double raised AttributeError and connect returned 500.
2. Refresh the picker, choose founder-lab and connect payments-lite. Let Ari create the project through the UI. Bind its new repository ID to the manual stack's owned payments-lite checkout. Do not seed a project or assessment for this user.
3. Choose **No, do not watch yet**, approve sandbox testing, leave the first check selected and finish setup. Reproduce a failed start by leaving the provider's default-branch lookup unavailable. The separate recipe job also lacked SECURITY_WORKDIR in this harness.
4. Inspect setup and overview before starting anything else. Under **More → Checked commits**, choose the approved sandbox. A blank SHA returned 503 in this fixture. Open the listed commit, copy its full SHA from its URL and retry with that SHA. The assessment entered indexing.
5. Reload, sign out, reload, then sign back in. The owner returned to the same assessment. In a separate browser context, sign in as an unrelated user and open that assessment URL. [The project was hidden](14-other.png). [The owner saw completion](20-final.png) with two findings confirmed by tests and two independently accepted candidate fixes. The two approvals were automatic in this run. Both delivery jobs failed in the fixture because no real GitHub App installation was attached. No live PR delivery was tested.
6. In Settings disconnect the repository, inspect both lists, reload, reconnect, inspect again and reload. Automatic reviews remained off after reload.

## Regression cases for the frontend owner

| Case | Observed | Pass condition |
| --- | --- | --- |
| First check fails | [Setup](09-review.png) says both checking now and did not start. | Show one status. Only claim an active check after a successful start. Offer a retry when it fails. |
| Push checks declined | [Overview](10-overview.png) promises every push while the header says Off. | Distinguish connected from watching. Show no coverage claim until enabled. |
| Connection changed | [Disconnect](22-disconnect.png) and [reconnect](25-stale.png) leave the GitHub list or header stale until [reload](26-after.png). | Update the header, repository controls and GitHub list together without a refresh. |
