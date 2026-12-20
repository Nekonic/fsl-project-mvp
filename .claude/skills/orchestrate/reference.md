# Orchestrate reference

Detail pulled out of `CLAUDE.md` and this skill's hot path. Read it when a
change touches the verify modes or the substrate seams.

## The verify modes

| command | runs | when |
|---|---|---|
| `bin/verify --changed [BASE]` | the unit test files the change reaches | by default while working |
| `bin/verify --changed [BASE] --live` | the same, plus the acceptance modules the change reaches, on the live range | a range-facing change, before it is pushed |
| `CR_FINAL_CHECK=1 bin/verify --fast` | every unit test | the final check, after a review round found nothing; CI runs it on every push to `dev` |
| `CR_FINAL_CHECK=1 bin/acceptance --only <group>` | one group of acceptance modules on the live range | the final check before gate 2, as the `release` skill's step 4 runs it: every group under an hour, together naming every module of `test/` |

The final check before `main` is the `release` skill's step 4; follow it there.
Without `CR_FINAL_CHECK=1`, `bin/verify --fast`, the full `bin/verify` and
`bin/acceptance` without `--only` refuse to start. `.githooks/pre-push` runs
`bin/verify --changed` on the merge of `origin/dev` and a commit pushed to
`dev`, and refuses the push when it is red, keeping the run's whole output in
`~/.cache/fsl-work/pre-push/` and naming the failing tests; it also refuses a push to `dev`
or `main` that is not a fast-forward, and a push to `main` without a released
`v*` tag.
A push's output, in this session and in every brief that pushes, is kept whole:
never pipe `git push` through `tail` or `head`. On 2026-12-19 a `git push origin
HEAD:dev 2>&1 | tail -5` dropped the hook's failure lines (user-orders #240); the
hook's last line names the log file, so read that file when a push is refused.

The live modes run where the `cr-platform` container was brought up from the
same checkout (the platform VM's `/opt/cr`), refuse while a session is open,
restart the platform, and prune only the sessions the run made.

`BASE` is the merge-base with `origin/dev` by default (with local `dev` only
when there is no `origin/dev`), so commits made on `dev` itself and not pushed
are still the change, plus uncommitted and untracked files; `A..B` takes only the commits between. `bin/select-tests [BASE]` prints
the selection without running it. A test file is selected when it imports a
changed module (directly or through others, with `platform/` or `test/` as the
working directory), requests a URL whose view module reaches it, or names or
globs the changed file; reading a Python file as text does not pull in what it
imports. Docs (`*.md`, `docs/`, `.claude/`) select nothing.
The unit `conftest.py` and `__init__.py`, `pytest.ini`, `pyproject.toml`,
`uv.lock` and `cr/settings.py` run the whole unit suite, and so does any
changed file no test reaches. A range-facing change (`platform/` outside
`tests/` and `console/`, `wargames/`, `deploy/`, `test/` but
`test/durations.json`, `compose.yaml`, `bin/acceptance`) that no acceptance
test names needs all of acceptance. Because `api/views.py` imports
most of `platform/`, a change there still selects most of the API tests; a
change to `bin/`, `deploy/`, a template or a test selects a handful.

## The substrate seams

Each is the only file allowed to know its thing; keeping them the only ones is
what lets a piece be swapped without touching the rest.

The list of seams and their owners is in `CLAUDE.md` ("What must not break")
and in the 격리 경계 table of `docs/ARCHITECTURE.md`; it is not copied here,
so it cannot drift.

Known exceptions in code today are listed in `CLAUDE.md` and in the isolation
seams table of `docs/ARCHITECTURE.md`, which also has the declaration/substrate
seam. `platform/tests/seams/test_isolation_seams.py` scans `platform/`, `front/src`, `bots/`, `test/` and `bin/` for each
seam's marker strings and fails on a file outside the owner and its listed
exceptions; the wiring read has no row there.
The `expect`/`corroborated` rule is in `CLAUDE.md` ("How the score works");
it is not copied here, so it cannot drift.
