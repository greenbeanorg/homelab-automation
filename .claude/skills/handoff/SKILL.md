---
name: handoff
description: Check, review and package the current branch so Andy can apply it and run it.
disable-model-invocation: true
---

Hand the current branch to Andy.

1. Run `scripts/check.sh`. Stop if it fails.
2. Have the `change-reviewer` agent review the change. Give it the path of the
   design or brief. Fix what is real, say why you disagree with the rest, and
   run the check again.
3. Commit what's left on the branch. Never commit to `master`.
4. Write the patch: `git diff --binary origin/master...HEAD > ../outbox/<branch>.patch`
5. Reply with these, briefly:
   - **What changed**, and anything decided along the way.
   - **Not tested**, including every SKIP.
   - **Commands for Andy**, one block per host, in order: read-only check, dry
     run, real run, proof. Under each, what good output looks like. Mark any step
     that can't be undone. End each with `2>&1 | tee /srv/claude/inbox/<step>.log`
     so you can read the result, unless its output could hold a secret.
   - **Commit message** for him to use.
6. Stop there. Wait for him to say a step was run, then read its log before
   giving the next one.
