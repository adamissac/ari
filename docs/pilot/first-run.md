# First-run usability check for the pilot

A founder should be able to answer three questions on every screen without help. What has Ari done? What can it access? What should I do next?

## Test with a first-time user

Use a disposable repository and a test account. Let the participant drive without coaching. Test on a phone and a desktop. Record the screen and the confusing phrase when they hesitate. Keep credentials, repository contents and personal details out of notes.

- [ ] From the homepage, preview setup, go back and close it. The preview should match the rest of Ari and grant no access.
- [ ] Sign in, choose just one repository, and explain which code the GitHub App can read and where it can write. Find the instructions for removing access.
- [ ] Explain whether future changes will be checked automatically and what testing a copy means. The user should understand these choices before approving them.
- [ ] Finish setup. Can the user tell whether a review actually started? If it failed, can they retry without repeating setup?
- [ ] Open Overview and distinguish a possible issue from one Ari verified. Ask whether the live site was tested. The answer should come from the screen.
- [ ] Before requesting a repair, identify whether Ari can only draft SQL, can try a test, or has already opened a pull request. No one should mistake a draft for a deployed fix.
- [ ] Repeat with a missing repository, a disconnected project, a failed refresh and a server without an isolated database. Verify there is a clear recovery action.

## Release decision

Treat a misunderstanding about access, review status, or whether a change went live as a release blocker. Record the observed task, exact confusing wording, and the expected next action in the pilot issue. Repeat the failed task after correcting it. Automated tests verify behavior. Only a first-time participant can verify comprehension.
