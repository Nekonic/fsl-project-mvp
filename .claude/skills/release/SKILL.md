---
name: release
description: The steps from a version candidate on dev to main in this repo. Use when a state on dev is to become a version (vMAJOR.MINOR.PATCH), before gate 2, before pushing a v* tag, and before moving main. Writes the release record release-<tag>.md in the clone's git directory (git rev-parse --git-common-dir) that the pre-push hook checks.
---

# Release

A version goes to `main` only through these steps, in this order. Each step
ends with one line in the release record; a step with no line did not happen.
The hooks hold the order (`docs/DECISIONS.md` 2026-11-30): `.githooks/pre-push`
runs `bin/release-check` on every `v*` tag push, and on a push to `main` for the
`v*` tag on the pushed commit (or on its first parent when the commit is the
`merge -s ours` of step 7, with the same tree), and refuses it while the record
lacks the `orders`, `defects`, `final-check` or `docs-review` line (`gate2` is the
session's own to hold), names another commit, `docs/STATE.md` holds a backlog item with
no quoted user deferral, or, where the order list
`~/.cache/fsl-work/user-orders.md` (`CR_WORK_DIR`) exists, a `진행` or `남음`
row carries no `미룸: 사용자 MM-DD "<quote>"`. With no order list, as for a club
member who took the repo over, the check says its rows were not checked and
reads the backlog alone.
Why: on 2026-11-30 a version was readied for `main` with known defects neither
fixed nor deferred (the user: "왜 자꾸 안고치고 내려고해?"). The steps are for a
version going to `main`; pushes to `dev` and working branches need none of
them. When unsure, the user wants `main` to hold a version whose every known
defect is fixed or deferred in their own words.

## The record

`release-<tag>.md` in the clone's git directory, written as the steps land:
`"$(git rev-parse --path-format=absolute --git-common-dir)/release-<tag>.md"`
(the `.git` of the checkout, which every worktree of it shares and no push
carries). Tag and push the tag and `main` from that clone; another clone has
no record and its hook refuses them.

```
tag: v1.0.0
commit: <the 40-hex commit the tag will point at>

- [x] orders: bin/orders-check 0 defects; open rows 27, 41, 44 deferred (quotes on the gate-2 page)
- [x] defects: STATE backlog 0 without a deferral; review round r10 0 score and 0 broken findings, wording fixed; fix-all inventory 60 of 60
- [x] final-check: bin/cloud up of the candidate on the platform VM (6 min); bin/verify exit 0 (<n> passed); acceptance group A <n>/<n> (<n> min), and B where one group would pass an hour
- [x] docs-review: reviewer found 0 documents out of step (docs-review-3.json)
- [x] gate2: <artifact URL>; approved: "<the user's words>"
- [x] main: moved by fast-forward (or: merge -s ours, see step 7)
```

The commit line is the one place a hash is written: the record is a file of
the clone's git directory, not a document, and the hook compares it with the
tag. Nothing from this record goes into the repo's documents with its hash.

## Steps

1. **Candidate.** `bin/facts`; take the `origin/dev` commit as the candidate
   and write `tag:` and `commit:`. Anything pushed to `dev` after this starts
   the record again.

2. **Orders.** Run `bin/orders-check` (all rows of the ledger and its archive
   `~/.cache/fsl-work/user-orders-archive.md`, not `--fast`; the pre-push hook
   runs only the `fast` ones on each dev push). It must print 0 defects. Every
   row still `남음` or `진행` is either
   done now (its `검사` passes, state `끝남`) or carries the user's own words
   deferring it, quoted in its row as `미룸: 사용자 MM-DD "<the words>"`;
   `bin/release-check` refuses the tag while a `진행` or `남음` row has no such
   text, where the order list exists (DECISIONS 2026-12-06). A deferral the
   user did not say is not written. A `검사` never reads `~/.cache/fsl-work/pvp-check/` (rewritten on
   every run; `bin/orders-check` refuses it). Where there is no order list, the
   `orders` line says so and the gate sees only what the backlog of step 3
   holds: an open row the backlog does not name is not checked, so every known
   defect goes in that backlog as well as in its row.

3. **Defects.** Every known defect is fixed or carries a quoted user deferral:
   `bin/release-check <tag> --rev origin/dev` lists the `docs/STATE.md` backlog
   items (Next steps, Open points, Not live-verified, Decisions left for a
   person, Known gaps, Open risks) that have none. At this step only its
   `docs/STATE.md:` lines count: it also exits 1 for the record lines of
   steps 4 and 5, which are not written yet. The last review round's
   findings (`~/.cache/fsl-work/gate2-r*-findings.json`) and any inventory the
   user ordered fixed are read item by item. A fixed item leaves the backlog; a
   deferred one keeps `사용자 MM-DD: "<quote>"` (or `the user, 2026-MM-DD:
   "<quote>"`) in its text. Then the live review round of the `orchestrate`
   skill, answer-blind, every course in full: no score finding and no broken
   finding; otherwise fix and walk again. A wording finding brings no new walk:
   it goes to the backlog, and before the tag it is fixed or carries a quoted
   user deferral like every other item. Asking the user to defer is a chat
   choice (AskUserQuestion, CLAUDE.md): at most three questions, options with
   the recommended one first and its basis.

4. **Final check.** Only after step 3 found nothing: deploy the candidate as
   the `deploy` skill says, the record's commit in full as the ref (the tag is
   made only in step 6), and name that `up` in the `final-check` line. When
   `bin/cloud`, `bin/backup`, `deploy/host/` or the README's install changed
   since the last version, also install the candidate once on a new VM with a
   backup in `backups/` (README "플랫폼 VM이 망가졌을 때"); then
   `bin/verify`, then the whole acceptance suite as
   `CR_FINAL_CHECK=1 bin/acceptance --only <group>` runs, as few as keep each
   group under an hour by `test/durations.json`, together naming every module of
   `test/`. The modules that share a round of `test/shared_rounds.py` stay in one
   group: one of them carries the round's seconds, and a second group would play
   the round again.
   A run past an hour is an error to diagnose ("1시간 초과"), not a rerun. A
   failure goes back to step 3, and the record starts again from step 1 once
   the fix is on `dev`.

5. **Docs review.** A fresh-context `reviewer` agent lists every document out
   of step with the code at the candidate (`README.md`, `CLAUDE.md`,
   `docs/ARCHITECTURE.md`, `docs/STATE.md`, `docs/state/now.md`,
   `docs/OPENSTACK.md`, the skills). Zero, or fix and review again.
   A wrong sentence in `README.md` or `docs/WARGAME-GUIDE.md` is deleted or
   shortened, never qualified: a detail goes to `docs/OPENSTACK.md` or
   `docs/ARCHITECTURE.md`. Then an agent that is given only that file reads it
   from the top as a newcomer and lists every sentence it cannot understand
   from what came before, or that gives it nothing to do; those go too. Why:
   from 12-10 to 12-26 these reviews took the README from 359 lines to 607,
   and every sentence the user then named had come in with one of them.

6. **Tag and gate 2.** `git tag -a <tag> <commit> -m <tag>` and
   `git push origin <tag>`; the pre-push hook runs `bin/release-check`. Then
   the gate-2 page (an Artifact): what changed as a table or diagram, one row
   per live path and its run, the final-check numbers, the open rows and their
   quoted deferrals. Wait for the user's approval and quote it in the record.

7. **Main.** No pull request, no force-push.
   - `git merge-base --is-ancestor origin/main <commit>`: then
     `git push origin <commit>:main`, a fast-forward.
   - Otherwise (main's history is not dev's, as with the first release): on a
     branch at the tagged commit, `git merge -s ours --allow-unrelated-histories
     origin/main -m "<tag> on main"` makes a commit with the tag's tree and both
     histories (without the flag git refuses, since main's first commit shares
     no ancestor with dev); push it to `dev` as a fast-forward, then to `main`
     as a fast-forward. Check `git diff <tag> origin/main` is empty.
   Then, where the order list exists, the user-orders row of the release goes
   to `끝남` with a `검사` such as `git merge-base --is-ancestor <tag>
   origin/main`, and the working branches are deleted (their hashes in
   `~/.cache/fsl-work/backup-safe/` where it exists).
