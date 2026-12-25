# Orchestrate reference

Detail kept out of `CLAUDE.md` and this skill's hot path. Read it when a
change touches the verify commands or the substrate seams.

## The verify commands

| command | runs | when |
|---|---|---|
| `bin/verify` | the schema, every unit and API test in up to four processes and the domain tests in one more, the front's types, build and vitest; when nothing but documents changed since `origin/dev`, only the tests that read documents | once before a push, on the committed tree |
| `bin/acceptance --only <modules>` | those modules of `test/` on the live range | a range-facing change, before it is pushed |
| `CR_FINAL_CHECK=1 bin/acceptance --only <group>` | one group of acceptance modules on the live range | the final check before gate 2, as the `release` skill's step 4 runs it: every group under an hour, together naming every module of `test/` |

The final check before `main` is the `release` skill's step 4; follow it there.
Without `CR_FINAL_CHECK=1`, `bin/acceptance` without `--only` refuses to start.
`.githooks/pre-push` runs
`bin/verify` on the merge of `origin/dev` and a commit pushed to
`dev`, and refuses the push when it is red, keeping the run's whole output in
`~/.cache/fsl-work/pre-push/` and naming the failing tests; it also refuses a push to `dev`
or `main` that is not a fast-forward, and a push to `main` without a released
`v*` tag.
A push's output, in this session and in every brief that pushes, is kept whole:
never pipe `git push` through `tail` or `head`, which drops the hook's failure lines.
The hook's last line names the log file, so read that file when a push is refused.

The change is everything since the merge-base with `origin/dev`, uncommitted
and untracked files included. A document is a file under `docs/` or a `*.md`
outside `bots/`, whose prompts are code. With no change at all, as on CI after
a push, everything runs.

`bin/acceptance` tests the code the platform already runs, so deploy the change
first. It refuses while a round is open and prunes only the allocations the run
made. Range-facing are `apps/`, `wargames/`, `deploy/`, `platform/` outside its
tests, `test/`, `bots/`, `openapi/`, `compose.yaml` and `bin/acceptance`.

## The substrate seams

Each is the only file allowed to know its thing; keeping them the only ones is
what lets a piece be swapped without touching the rest.

The seams, their owners and the closed list of exceptions are the 격리 경계
table of `docs/ARCHITECTURE.md`; it is not copied here, so it cannot drift.
`platform/tests/seams/test_isolation_seams.py` reads that table and scans
`platform/`, `front/src`, `bots/`, `test/` and `bin/` for each seam's marker
strings, failing on a file outside the owner and its listed exceptions.
The `expect` rule is in the Scoring rules at the top of `docs/DECISIONS.md`.
