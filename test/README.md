# test

These tests check the acceptance criteria against the live range. They talk to
the platform only through `bots/rest.py`, which sends each operation by its
`operationId` in `openapi/schema.yaml`, and never import platform code, so an
operation that is gone from the schema fails at its first call. Elasticsearch is read directly where a
test checks the ingest pipeline itself.

The range must be up before you run them. Run the suite on the OpenStack
platform VM, against that VM's own platform and its running range
(`docs/OPENSTACK.md` §7), with the checkout's `.venv`.

```bash
ssh ubuntu@<address> 'cd /opt/cr && CR_PLATFORM_URL=http://<address>:8000 .venv/bin/python bin/acceptance --only <modules>'
```

`bin/acceptance` is the only way to these tests; `bin/verify` runs none of them.
Without `--only` it runs every module and refuses to start unless
`CR_FINAL_CHECK=1` is set. The code it tests is what the platform already runs:
it restarts nothing, so deploy the change first (the `deploy` skill).

`CR_PLATFORM_URL` is the platform's address (default `http://localhost:8000`).
The suite signs in as `CR_ADMIN_USER` / `CR_ADMIN_PASSWORD`, a staff account.

`bin/acceptance` also runs from another host that reaches the platform and the
ranges' terminals. The suite calls `docker exec` on the platform's container and
reads `localhost:9200`, so forward the platform VM's Docker socket and that port
over ssh and name the socket in `DOCKER_HOST`:

```bash
ssh -N -L /tmp/cr-docker.sock:/var/run/docker.sock -L 127.0.0.1:9200:127.0.0.1:9200 ubuntu@<address> &
DOCKER_HOST=unix:///tmp/cr-docker.sock CR_PLATFORM_URL=http://<address>:8000 bin/acceptance --only <modules>
```

From there the platform takes 41 sign-ins at once and then five a minute
(`platform/nginx.conf`; its own host has no limit). `bin/acceptance` and each of
its processes sign in once or twice, so sign in nowhere else in the minute before a run;
a refused one answers `429 too_many`.

If the range is down, these tests fail. They do not skip, because a skipped
acceptance check reads as "passed".

## How a test plays a round

`plays.py` holds every call the suite makes:

1. It writes one staff problem per wargame, `Acceptance <wargame>`,
   through the staff API on first use: a round problem whose posture is the
   wargame's starting rules (`ids_rules` in `wargames/<id>/wargame.json`) and a CRS
   exclusion file that detects without blocking
   `/search/`, and every objective of the wargame. After a green run
   `bin/acceptance` prunes the allocations the run closed, since a round keeps
   its problem from being deleted, and deletes the problems the run played; a
   red run keeps both, so its rounds can be read.
   One it could not delete is named on its line, and the next run that plays it
   tries again. A bare `pytest test/` deletes none.
2. `plays.play(wargame)` opens an allocation (`POST /api/allocations/`), creates a
   `def_vs_bot` round on it and starts it. The attack player is a bot whose token
   `plays` keeps; the defence player is the signed-in operator. With no ready
   range of the wargame the platform builds one and the allocation opens with
   `ready: false`; `play` waits for `ready`, sending heartbeats. A full range
   answers `503 range_quota_full` (`range_not_free_yet` while a range nobody
   holds is being deleted or built, `range_unavailable` for a short failure), and
   `play` waits and opens again.
3. The attack bot fires declared cases through `POST cases/`, sends free
   requests through `POST requests/` and runs tools through `POST tools/`.
   Every answer carries the action's marker, and `plays.drawn_by` finds the
   alerts of `GET defence/alerts/` that marker drew, by `request_id` or, for a
   token the test put into a URL itself, by the URL; `plays.signatures` gives
   their signatures.
4. The customers fire the benign cases, once a minute, so benign traffic
   comes from the customers' program, never from the attack player. A WAF
   reload in the terminal goes live, and the platform replays the round's
   benign cases against that version in the background; the replay decides only
   whether the version counts a mistake. The one
   refusal for what the files would block is a `limit_req` below the
   wargame's floor, refused before it goes live; apart from it the wrappers
   refuse a change that would blind the platform's records (the Defence rules
   at the top of `docs/DECISIONS.md`). An IDS reload goes live with no test.
5. The score is read as the operator (`GET /api/rounds/<id>/score/`): the lost
   and the kept objectives, and the free actions by origin. `plays.score` reads
   an ended round's score until the judge has run and fails naming the round when
   it is still pending after `plays.JUDGE_WAIT`; `plays.lost_in` gives the marker
   of the attack each lost objective is put down to. There is no per-case TP, FP,
   FN, TN, and the score says nothing of alerts: a test that needs to know whether
   a case was detected compares the case's `expect` with `plays.signatures`.
6. `plays.close` ends the round and closes the allocation, which deletes the slot's
   stack; the platform builds a new one only for a wargame short of its
   `ready_ranges` (1 by default). It stops the allocation's heartbeat whatever the
   answer; `plays.Round` fails naming the allocation when the close is refused,
   and the run's last teardown (`the_run_leaves_no_allocation_open` in
   `conftest.py`) closes what is still open and fails once naming every
   allocation that would not close.

A test that needs another problem passes a `plays.Setup` (its own title
and posture) to `plays.play` or
`plays.Round`, with `matchup="atk_vs_bot"` when the defence player is the bot.
`played.attack` and `played.defence` are the clients of the two players: a bot's
player token, or the signed-in operator. A `pvp` round passes `humans=`, a
second account per side from `plays.human_account`, a context manager (signed up and approved;
deleted at teardown, or disabled when its round still runs and the delete is refused). `plays.in_shell` runs one command in a
terminal (`attack`, `defence` for the WAF, `ids` for the sensor) over the SSH
grant a human's terminal uses (`bots/shell.py`); `plays.apply_ids` writes the
sensor's rule file there, runs `sudo suricata -T` and the topology's reload,
puts the old file back when either is refused, and waits for the next IDS
version. WAF postures are file edits: `plays.waf_files` reads the recorded
files of the newest version, and `plays.tune_waf(played, base, added)` writes
those files with the added lines in the WAF terminal, reloads nginx, puts the
old files back when the reload is refused, and waits for the next WAF version.

## The rounds

Opening an allocation is the slow part of the suite: a close deletes its slot's
stack, and the next allocation of a wargame with no ready range waits while the
platform builds one. Tests whose claims hold on the same traffic therefore share
one round, and a new check goes into a round that is played anyway. Each fixture
plays its round, does every write the tests need and gives the tests the
recorded answers; no test body writes into a round, except in
`test_range_isolation`, whose last test closes the range.

| Allocation | Rounds on it | Modules |
|---|---|---|
| `full_run` in `shared_rounds.py`, session-scoped, w1 | two: every case of `attack_requests` with no `tool`, one sqlmap run (`board-sqli-orderby-sqlmap`), a case and a terminal request before and after a move to the next origin, a tool after it, the loot; then one with a 120 s limit, in which the last round's loot is submitted again and nothing else is done: it is read only once its end and then its judging are due, so the platform's timers must do both by themselves | `test_w1_alerts`, `test_origins`, `test_objectives` |
| `test_rule_changes`, w1 | one, `atk_vs_bot`: the sensor starts on the problem's rules, then the defence Agent's terminal changes the IDS rules and the WAF files | itself |
| `test_reload_mistakes`, w1 | one: a human defender denies an attack origin, then makes three mistakes | itself |
| `test_range_isolation`, w1 | one: probes from kali, the WAF and the board container, then the close | itself |
| `test_concurrent_rounds`, two of w2 | one on each, side by side, the second `pvp` | itself |

`test_wargame_try` opens the staff's writing range of w2, which has no round. It
closes one it finds open, so see first that no author is working on w2.
`test_origin_placement` opens nothing: it asks Elasticsearch's ingest pipeline.

## Running in parallel

`bin/acceptance` starts several pytest processes over separate sets of modules
and prints one summary line with the totals of all of them.

- `bin/acceptance --plan` prints the split without running it.
- `--workers N` sets the number of slots to fill; by default it is the number
  of slots `GET /api/staff/range/` lists.
- `--only test_a,test_b` limits the run to those modules;
  `test/test_a.py` names the same module, and a name that is no module under
  `test/` is refused before anything runs.
- Any other argument goes to pytest.

The split follows these rules:

- **No slot.** `NO_ALLOCATION` in `bin/acceptance` (`test_origin_placement`)
  reads only Elasticsearch and repo files and runs in a process of its own from
  the start.
- **Groups.** For N > 1, the modules that share a session-scoped fixture of
  `shared_rounds.py` are one group and run in one process. Every other module is
  a group of its own.
- **Queue.** A group that holds two allocations at once (`TWO_ALLOCATIONS`:
  `test_concurrent_rounds`) takes two slots; every other group takes one.
  Two-slot groups go first, then the rest heaviest first by the seconds in
  `durations.json`, which `--save-durations` writes.

## How the suite reaches the range's hosts

- `range.py` runs a role's command through the platform container's own range
  adapter (`manage.py run_on_role --allocation <id>`), which reaches the slot that
  allocation holds; a call may name a slot instead (`run(role, argv, slot=N)`), for
  a host read after the allocation closed. The `scorer` role runs on the platform
  container itself.
- It runs the attacker's command in a login shell, as the terminal runs it.
- `range.run_side_by_side(role, {key: argv})` starts several commands in one
  shell on one host; the containment checks send each host's probes in one call.
