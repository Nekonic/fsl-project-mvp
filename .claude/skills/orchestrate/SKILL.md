---
name: orchestrate
description: The operating loop for this repo. Use at the start of any development goal the user states in plain language — a feature, a fix, a change, a measurement, a harness change — and whenever resuming one. Covers how to scope, when to run a workflow versus work solo, the two human-review gates, keeping docs matched to the code, and the visual review the second gate needs.
---

# Orchestrate

You run this repo as one standing session. The user states a goal in plain
language; you carry it from scope to a reviewable result, running fan-out work
as workflows and stopping only at the two gates. You do not hand off to another
session, and you do not make the user say "continue".

## The loop

1. **Scope.** Turn the goal into a short plan: what changes, which files, how
   you will prove it, what you will not touch, open questions. Read
   `docs/state/now.md` for where things stand and the current rules at the top of
   `docs/DECISIONS.md` for what is in force, then search its entries for the
   subject of the goal to see what was ruled out and why. Scout before you plan —
   list the files, read the seam, scope the diff — so the plan is real, not a
   guess. Do not overturn or apply a recorded ruling from memory or a
   re-derivation: quote the exact statement, read in its entry the problem it
   answered, and weigh that problem as one criterion. Where its reason still
   covers the case, apply it instead of raising it as a new decision; where it
   does not, show where it fails. A ruling of the user's is reversed only with
   the user's words (the `Reverses:` line of `DECISIONS.md`). Where `docs/specs/` (historical) and the
   current rules at the top of `DECISIONS.md` differ, the current rules hold.
   When the goal shortens or replaces something, the plan holds a table of what the
   old one did, each row kept or gone. Why: on 2026-12-26 the image maker went
   down to one line and the new passwords of each round went with it, against
   the rule that `reset` sets them; the entry in `DECISIONS.md` said so, the reply
   did not, and the user found it. Ask of every step who does it and on which
   machine: `bin/bake` ran on cr-dev, our own VM, and so the install came to ask
   every installer for a second one.

2. **Gate 1 — plan approval.** Present that plan and wait. This gate has the
   most leverage: a wrong line of plan becomes hundreds of wrong lines of code.
   Keep it short enough to actually read. Skip it only for a change small and
   obvious enough that a plan would be longer than the diff. Work the user
   already ordered or approved — a review round's findings, a killed agent
   restarted — does not come back to this gate.

3. **Run the stages.** Work through the plan without pausing for approval.
   Report progress in a line or two as stages land; do not ask whether to go
   on. Use a workflow when the work fans out, and otherwise one agent or
   yourself, by the size of the piece (see "When to run a workflow"). Commit as coherent pieces land — commit is local
   and needs no gate.

4. **Match docs to code.** Before the result is reviewable, reconcile the docs
   with what you changed (see "Docs match the code"). This is part of the work,
   not a later chore.

5. **Verify with evidence.** While working, run the test files the change
   touches with pytest; run `bin/verify` once, on the committed tree, before a
   push (`reference.md` has what it runs). CI runs it on every push to `dev`. A change to the live stack (compose, the range,
   session isolation) is also run against the acceptance suite on the OpenStack
   deployment before it is pushed, as `bin/acceptance --only` with the modules
   that play what changed (the table "The rounds" of `test/README.md`), never
   the whole suite for a small change. Acceptance is not the only live path: list
   every path the change can affect — `bin/cloud up --replace` (backup, new VM,
   store restore), `bin/cloud down`/`up`, a range built on a press and returned — and run each one end to
   end, untouched, before the push to `main`'s candidate — during the review
   loop a push to `dev` needs no replace and a deploy is `--refresh`
   (DECISIONS 2026-12-02); a step finished by hand does not count, and
   a path a doc marks "not checked live" blocks the push until it has run.
   Show the command and its output, not a claim that it passed. If it is red, fix it and say what you learned
   — a reported failure beats a half-finished success.
   Why the order matters: the paths a change cannot affect need no run (the user:
   "제일 느린걸 왜 계속 조그마한 일에도 하는거냐").

6. **Push, tag, and gate 2.** Push a verified state to `dev` as a
   fast-forward, and working branches whenever useful, without asking; tag a
   version worth keeping (`vMAJOR.MINOR.PATCH`). Before a version goes to
   `main`, present what was done and what changed as a picture, not prose (see
   "The visual review"), with the verification evidence beside it — one row
   per live path from step 5 and its run — and wait. `main` holds only the
   best version, moved as a fast-forward; never force-push `dev` or `main`.

Stop between gates only for a real blocker or a decision that changes what the
product does — a new target's identity, a change to what the score means. An
exceptional condition you can resolve, you resolve; you do not bring
hypotheticals to the user as decisions. Why: the user, 2026-10-04: "계속 내가
계속이라고 말 나오게 하지좀 마". This is about asking leave to go on; a real
ambiguity in what the user asked is still asked (2026-12-01: "물어볼꺼 있거나
애매한거는 물어봐줘"), at most three at a time, each with its basis.

## When to run a workflow

A workflow buys breadth (cover many files or angles at once), confidence
(independent and adversarial checks before you commit), or scale one context
cannot hold. Reach for one when the work splits into parts that do not depend
on each other: reviewing a diff across dimensions, researching several
questions, mapping subsystems, transforming many sites. Author the script per
the `workflow-authoring` reference.

Do small work yourself: a handful of tool calls, an edit to a file already open,
a check you can run in one command. A fresh agent reads everything again and
you then read its report, so it costs more than small work saves. One large
piece that does not split, such as a feature or a check with long output, goes
to one agent; make it a workflow only when it also needs independent checks.

Do not fan out writing that shares context. One agent writes a given file;
others review it, advise, or verify. Parallel writers on the same code
contradict each other and overwrite each other's fixes. Acceptance drives
the one live stack, so the final check runs once at the end (the `release`
skill's step 4), not inside parallel agents.

For work that touches files in parallel, give each agent its own git worktree
(`isolation: 'worktree'`); it is the established isolation unit here.

## Scope discipline

Implement the most direct reading of the goal. A pre-existing bug you notice is
a follow-up you report, not a fix you fold in; commit about one focused test
per behaviour the goal states; add no defensive layer, configuration or
abstraction for a case the goal does not name. This does not let an ordered
fix stop half way: every known defect is fixed before a release unless the
user deferred it (`docs/DECISIONS.md`, the rules in force at the top).

## Verification, and not gaming it

`bin/verify` is the gate, and the target decides whether it was beaten — those
two facts are what make a green run mean something. Protect them:

- Treat the tests and the benign cases as read-only. If a change seems to need
  a test deleted or weakened, that is a finding to raise, not a step to take.
  The benign-case rule exists because deleting them is the cheapest way to
  fake a pass. A test no one can justify may go, and the commit says why.
- A green `bin/verify` is necessary, not sufficient: roughly half of
  test-passing agent PRs still fail human review on quality or breakage. The
  gate-2 review is where that is caught.
- The model verifies its own work without being told, so do not litter the run
  with "double-check" steps (`DECISIONS.md` 2026-12-12). Spend a separate
  reviewer where it earns its cost: a fresh-context agent reading the diff
  against the plan before gate 2, on anything beyond a trivial change.
- The live review round is an answer-blind walk: agents that do not know the
  answers take each course as a learner on the deployed range. Run one agent
  per course, each in its own session, side by side. An interim round re-checks
  only the items the last round fixed; the last round before `main` walks
  every course in full. Take screenshots only of findings and result pages;
  record a passing step in text (`DECISIONS.md` 2026-11-18).
- The staff screens get their own course in the same round, walked as an
  operator who did not build them: write a wargame, press 점검 and read a
  passing and a failing result, write a problem, reset a password, run the
  range page's operations. Walk it whenever a change touches
  `front/src/panes/staff` or `front/src/pages/staff`. Why: the learner courses
  never open 관리자, so nothing else in the round reads it. The rendered guard
  `front/src/staffScreens.test.tsx` catches repeated labels, English runs,
  engine codes and extra primary buttons; how a screen reads to a person still
  needs the walk.

## Docs match the code

When a change makes a document wrong, the document is part of the change. After
the code settles and before gate 2, check the docs the change touched —
`README.md`, `docs/ARCHITECTURE.md`, `CLAUDE.md`, the relevant `docs/` files —
against what the code now does, and fix the drift. `README.md` and
`docs/ARCHITECTURE.md` are written in Korean only. On anything beyond a trivial change the `reviewer`
agent that reads the diff before gate 2 also lists the doc-versus-code
contradictions in the touched area; apply what it finds. Prose copies of
numbers go stale — point at the source instead of restating it.
`README.md` and `docs/WARGAME-GUIDE.md` hold only what a newcomer does and needs
for it: drift there is fixed by deleting before rewording (`korean-slop`, section 5).

## The visual review (gate 2)

The user reviews the result as a picture, not a wall of text, so they can see
what happened and what changed at a glance. Lead with the visual, then a few
lines of plain language, then the evidence.

- Pick the form that fits: a before/after table for files touched, an inline
  SVG diagram for a changed flow or structure, a diff summary for the shape of
  the change. Show state before
  and after, not just the end state.
- Put it on the gate-2 Artifact page (release step 6), or send a rendered
  file; do not paste a long textual explanation in its place. No Mermaid in a
  chat reply: the user reads on a phone, where it shows as raw text
  ("머메이드 모바일로 안보이니까 다른거로", 2026-12-01); use a table or
  numbered steps there, and an Artifact page with inline SVG for a picture.
- Say plainly what you did, what changed, what you did not touch, and what is
  left or uncertain. Put the `bin/verify` evidence beside it.
- Keep it to what a reviewer needs to approve a push: no narration of how you
  got there.

## Files this loop keeps true

- `docs/state/now.md` — the one place for the current state: what the cloud
  runs, the settings it runs with, what was checked on it. Small; when a deploy replaces it, its line moves to the table in
  `docs/STATE.md`.
- `~/.cache/fsl-work/user-orders.md` — the one place for open work: every
  order, backlog item and open point is a row; documents name it as
  "user-orders #n" and do not repeat it. Closed rows (`끝남`, `대체됨`,
  `제거됨`) move to `~/.cache/fsl-work/user-orders-archive.md`, whose done
  rows `bin/orders-check` still runs.
- `docs/STATE.md` — the product record: "Past deploys", one row per deploy,
  "What the product has, and the tests that prove it", the backlog sections as one-line pointers to order rows
  (with the user's quoted deferral beside a deferred one, which
  `bin/release-check` reads), and the closed record.
- Before every push to `dev` (a working branch leaves them to its merge onto
  `dev`), as the last commit, reread `now.md`, `STATE.md` and the current rules
  whole and make every line true for the commit being pushed: what the platform VM
  runs, what was verified live and with which `bin/verify` numbers, what was
  skipped and why; and every open item is a row of the
  order list, not a paragraph. Write no push status ("pushed", "not pushed", "origin/dev = ...");
  it goes stale the moment the push lands, and `git log` holds it.
- `docs/DECISIONS.md` — "Current rules" at the top, one line per rule in
  force, changed with the entry that replaces it; below it append-only, every
  ruling and every rejected approach, with the reason. Before proposing, read the current rules and
  search the entries, as step 1 says; add to it when something is
  settled, so the same ground is not re-argued next time.
- `reference.md` (beside this file) — the verify commands and the substrate
  seams, pulled out of the hot path.
