# Working on a change

Start with [what this project checks](PROJECT.md). A harness is a set of repeatable checks around a change. It gives a specific reason to stop and a way to repeat the test after a repair. It is development tooling. It has no release button.

## The short version

Run `node harness/run.cjs` from the project root for a quick check. **Pass** means the named examples worked on those files. **STOP** or a nonzero exit means something failed, is missing or took too long. Read the first failed example. A missing tool counts as unverified. The short check works in a source copy without Git. It does not write a pass receipt and clears any older local review result in a checkout.

The existing Python test discovery runs the new cases when the Yahoo update job's path filters match. It does not fetch league data on a pull request. Changes under the harness folder also trigger review checks. Only the pull request filter was expanded. The normal push and hourly update rules stay in place.

## How to tell whether the tests actually ran

At least six original playoff examples and three extra checks must finish. Each group must report its total. A skipped test, an expected failure or an empty group stops the check. This project counts tests in each group. Renaming one example does not change the count. Replacing a missing example with a different one could still pass, so compare the cases with [the playoff rules](PROJECT.md) during review. If you rename or split a whole group, update `harness/checks.cjs` and `harness/run.cjs` together and repeat the checker’s own test. Keep the original protection.

Run `node --test harness/runner.test.cjs` to check the checker itself. It makes a temporary practice folder, tries incomplete test runs and removes its own temporary files. It has no access to a live account through the examples.

## Keep two jobs from colliding

1. Write the intended outcome, one example of success and one mistake the change must reject in the existing work record. Read the project's rules and earlier fixes. Decide who owns each file. Give separate workers different tasks and folders.
2. Fetch the current record with `git fetch origin`. The target here is **main**. A branch is a named line of changes. A worktree is a second folder with its own branch. Use the following example only when the assignment is to edit the project guide.

```sh
node harness/run.cjs start clarify-example harness/PROJECT.md
```

3. Enter the sibling folder printed by the command. This starts at the target, leaving your current folder and any unfinished changes alone. Give each job a unique lowercase name. List all allowed paths after it. Use exact filenames or end folders with a slash. Quote spaces. The list records the assignment and does not grant permission. Only run trusted code in an isolated test environment without production secrets.
4. Make a small change. Run the short check and the relevant full project checks. On failure, fix the cause, repeat the failed example, then check surrounding behavior. Stop repeating identical failures. If blocked, keep the last good result, the failure and the next safe step. After an uncertain external write, read the destination before any retry.
5. Review the diff, commit just the assignment in that folder, then run the following commands there. The second one belongs immediately before handoff.

```sh
node harness/run.cjs review
node harness/run.cjs gate
```

## What the last two commands mean

**Review** requires a clean folder, a new commit on the assigned branch and the original starting point. It checks changed paths, including intermediate commits, for work outside the list and for selected sensitive filenames such as private keys and local environment files. It checks Git whitespace and conflict markers, runs the short tests, then compares the branch and target again. It records the exact revision, starting version, changed files, scope and time under the worktree's private Git directory. This is a local receipt, never a credential or release approval.

**Gate** repeats the scope and freshness checks and compares the receipt. If the files, branch, target or tested revision moved, stop. Fetch and reconcile in a fresh worktree if the target changed. Rerun the checks and review the exact new version. Keep the old folder until its work is accounted for. Both commands need read access to the origin remote. They never push, merge, delete a working folder or deploy.

**Limits** These are local checks for accidental mistakes. They cannot prevent editing a file, detect every secret, restrict a user's account or enforce a GitHub branch rule. Ignored files and uncommitted work elsewhere are outside the receipt. Another clone cannot use this receipt. For a repository connector without local Git, use a separate remote branch at the latest target, compare every changed path and verify tests on the exact proposed revision instead. Never report the local gate as run in that case.

## How a lesson becomes permanent

Keep a small, repeatable example of a defect in the project's tests. Explain the reason and expected result here or in the existing project decision record. Use invented examples and record no private data. Verify the example fails with the defect and passes with the repair. When the owner changes a rule, update the decision and test together. Apply it only where it belongs.

Before integration, one reviewer checks the combined change, full required tests and latest target. Record what passed, what failed, the exact version and what remains unknown in the pull request. A missing or skipped check is unverified. After an authorized release, inspect the actual environment separately. To undo an unmerged proposal, leave it out of integration. For an integrated change, use a reviewed revert of that change only, rerun the checks and use the existing recovery path. Keep user records and unrelated changes intact.
