# fsl-project-mvp

A training range for club members about to run the club's servers, which AI
agents and bots attack all the time: an AI agent attacks a web app, the
learner defends it with Suricata and ModSecurity while normal customers keep
using it, and the platform marks, for each objective, whether the attacker
took it. The marks are feedback for the learner, not an
evaluation: there is no pass or fail. The learners are newcomers who have
finished the club's lessons and play attack and defence here as in real
operation; existing members write problems, read results and play the other
side. A learner may take the attack seat; the centre is defence. The range
covers web attacks.

This repo is the product: submitted to FSL as a finished version, run stably
for a year, then moved to a private repository. Scale: 1 person at once at the
submission, about 10 after it. AI writes the code, so what was built wrong
must stay quick to replace: build it, measure it, keep what survives, write
down what did not.

## How work runs here

The session orchestrates: the user states a goal, the session scopes it, runs
it (the `orchestrate` skill) and reports. Two review gates stop the run:

1. Before building: a short plan, and wait for approval.
2. Before a version goes to `main`: what changed, as a table or diagram, with
   the verification evidence, and wait for approval.

Between them the session works on its own and never asks "continue?"; it stops
only for a real blocker or a decision that changes what the product does, and
asks about a real ambiguity in the user's own order. Deploys, test scope,
internal names, doc tidying, slot cleanup and test accounts are decided and
reported. A decision that is the user's goes to the chat as a choice
(AskUserQuestion): at most three questions, each saying what is decided and
its effect, the recommended option first with its basis. "The user decides"
in an agent's report or a summary is a claim: open the setting, the code and
the user's own words first, and what they settle is done and reported, not
asked. Work that does not wait on the answer keeps running. An Esc refuses one
action, not the work: what it killed is started again unless the user said to
stop.

Commits, branches, tags and pushes to `dev` need no gate. `dev` moves only as
a fast-forward that passes `bin/verify`; `main` holds only the best
version, a tag that passed the `release` skill, moved as a fast-forward after
gate 2. Never force-push `dev` or `main`. Before a tag every known defect is
fixed or carries the user's own deferral, quoted in the `docs/STATE.md`
backlog; a wording finding goes to the backlog and does not hold a review.

Each fact has one place: open work is a row of
`~/.cache/fsl-work/user-orders.md` ("user-orders #n"; done rows move to
`user-orders-archive.md` beside it), the current state `docs/state/now.md`,
past deploys `docs/STATE.md`, the rules in force the top of
`docs/DECISIONS.md` and the reasons in its entries below.

Replies are short: the result and the reason. State only what was checked. An
earlier ruling is a trade-off with its reason, not a filter. Use
practitioners' words, quote a primary source for a term, and name a version by
its tag, never by a commit SHA.

Work that the tests pass can still be wrong for the person who uses it. Before
it is called done (the user, 2026-12-27: "왜 자꾸 이런일들이 벌어지는거냐"):

- A change that shortens or replaces something lists what the old one did, each
  as kept or gone, and holds the gone ones against the rules in force. What is
  gone is told to the user in the reply, not only written in a document.
- The product and its documents need nothing that only our own setup has: the
  cr-dev VM, its keys, files under `~/.cache/fsl-work`.
- A document with steps is done when an agent that has only that document has
  carried them out, on the cloud when they need one. Its writer's own check
  does not count, nor does a reading against the code.

The hooks in `.githooks/` and `.claude/hooks/` each refuse one narrow thing
and say why; `docs/DECISIONS.md` "Process" lists them.

## Working language

Reply to the user in Korean. Before writing, changing or judging Korean a
person reads (strings, problem and wargame texts, bot prompts, docs, pages, a
long report, a reply that explains a decision), load the `korean-slop` skill; a
short reply or a progress sentence follows the output style alone. Every
delegation that touches such text names the skill. Korean is written from the meaning, in Korean security
practitioners' usage. Repo files may be Korean or English.

The product is Korean-only. The console's Korean is in `strings/console.json`
(the API sends English codes, the front end maps them) and
`strings/server.json`. Problem and wargame texts live only in database rows
written through the staff API; the two example wargames are export documents
(`wargames/w<n>/wargame.json`) that `bin/cloud up` and the database tests
(`example_wargames`) import. Test fixtures are English placeholders.

## The score

For each objective the result shows one fact, 탈취: O when the attacker took
it, with the time the data left, and X when not, with no points and no sum. It
is decided by the target's own judge files, never by the platform's belief
about an attack; a WAF that stops the attack before it takes the objective
shows as the objective kept. There is no detection mark (the user, 2026-12-23:
"탐지 빼라 했을텐데") and no response mark (the user, 2026-12-21). `expect` is
read by a wargame version's check and by `test/`, never by the score.
A human defender's WAF version that refuses a customer counts a mistake and is
put back; the third ends the round as `defender_failed`, and every objective
not yet lost is a `penalty` loss, shown as the platform's rule. The rules in
full are "Scoring" and "Defence" at the top of `docs/DECISIONS.md`.

## What must not break

- `test/` stays green: attack cases draw alerts that survive `expect`, and
  the customers' requests draw none.
- The example wargames keep their `benign_requests`
  (`test_every_example_wargame_keeps_its_benign_cases`); without them a rule
  that blocks everything counts no mistake.
- The target decides whether it was beaten; the `defender_failed` penalty is
  the one exception, recorded with `penalty` set.
- Tests and benign cases are read-only: a change that seems to need one
  weakened is a finding to report, not a step to take.
- The isolation seams hold: each outside system is known by one file, so
  one part can be replaced the same day. The owners and the closed list of
  exceptions are the 격리 경계 table of `docs/ARCHITECTURE.md`, which
  `platform/tests/seams/test_isolation_seams.py` reads; add no exception.
  Nothing in the platform reads the WAF's access or error log
  (`platform/tests/seams/test_waf_log_unread.py`).
- The dependency graph holds (`platform/tests/seams/test_imports.py`); a new
  module under `platform/` is given a layer there.
- Fixed by the user: OpenStack, Docker, Suricata, nginx, Elasticsearch.
  Everything else may be replaced if it shrinks the project without breaking
  the above.
- Every UI action is a REST API first: one attack API and one defence API in
  `openapi/schema.yaml`, called by operationId through `bots/rest.py` or the
  front's generated types, and a bot player reaches exactly what a human
  reaches under the same permission class. `front/`,
  `bots/`, `test/` and `bin/` never import `platform/`, except that
  `bin/platform-rebuild` loads `platform/sandbox/cloud_config.py` by its path
  (`PLATFORM_LOADS_ALLOWED` in `platform/tests/seams/test_imports.py`).

## Verifying

`bin/verify` is one command with no modes: the schema, every unit and API test
and the front, or only the tests that read documents when nothing but
documents changed since `origin/dev`. While working, run the test files the
change touches with pytest; run `bin/verify` once before a push and commit
first, since only a clean tree that passed is remembered and the pre-push hook
runs the same minutes again for a tree it does not know. The live tests are
`bin/acceptance --only <modules>`, for a change that reaches the range; a small
change never runs them all. Without `--only` it refuses to start unless
`CR_FINAL_CHECK=1`, set by hand only after a review round found nothing. The
final check is the `release` skill's step 4. A run past an hour stops and
prints "1시간 초과: 오류로 보고 원인을 찾을 것".

## Gotchas

- `platform/` is not a package (`platform` is a stdlib name); never add
  `platform/__init__.py`. Run Python with `platform/` as the working
  directory (same for `test/`).
- No comments or docstrings in code under `platform/`, `front/src`, `bots/`,
  `bin/`, `test/`, `deploy/` and `wargames/`: an AI reading a comment
  guesses the logic from it instead of reading the code. Exceptions:
  `deploy/suricata/rules/`, Django's migration header, a shebang, YAML
  comments (`platform/tests/seams/test_no_comments.py`).
- `platform/domain/` is the pure core: the game rules as functions over
  frozen dataclasses, tested with no Django in the process. Services raise
  `cr/errors.py` errors; `cr/handler.py` maps them to the one error shape.
- The target has no public address. Attack cases go from the attacker box,
  benign cases from the customers' program on the infra VM; a learner reaches
  the target only through the round's kali (the console's terminal), and that
  traffic counts as the attacker's.
- The product runs only on OpenStack: one Heat stack per allocation
  (`cr-slot-<n>`: kali, waf, infra, target), built when a learner presses a
  problem whose wargame has no ready range; a wargame's `ready_ranges` (1 by default, 0
  allowed) keeps that many ready. The platform VM runs `compose.yaml`; its one
  `platform` process holds every timer. Deploying is the `deploy` skill, the
  cloud `docs/OPENSTACK.md`, the layout `docs/ARCHITECTURE.md`. Local
  development runs the unit tests, not the range.
- The secret files under `/opt/cr` on the platform VM belong to uid 10001; a
  chown there stops the platform reading them.
- Stop a process by its PID, never by `pgrep -f`, `pkill -f` or its name:
  other sessions' processes share this host.
- A running workflow's agents take no SendMessage (a copy starts and races
  the first); to change one, stop the workflow and run it again.
