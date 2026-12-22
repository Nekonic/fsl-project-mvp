# test

These tests check the acceptance criteria against the live range. They talk to
the platform only through `bots/rest.py`, which sends each operation by its
`operationId` in `openapi/schema.yaml`, and never import platform code, so an
operation that is gone from the schema fails at its first call. Elasticsearch is read directly where a
test checks the ingest pipeline itself.

The range must be up before you run them. Run the suite on the OpenStack
platform VM, against that VM's own platform and its running range
(`docs/OPENSTACK.md` §7). `bin/verify` needs the checkout's `.venv`.

```bash
ssh ubuntu@<address> 'cd /opt/cr && CR_FINAL_CHECK=1 CR_PLATFORM_URL=http://<address>:8000 bin/verify'
```

`bin/verify` regenerates the clients, runs the unit suite, and then the
acceptance suite through `bin/acceptance`, which runs `python -m pytest test/`.
Before the acceptance suite it opens one allocation, starts a round on it, has that
round's sensors check the starting rules (`ids_rules`) of `wargames/w1/wargame.json`, and closes the
allocation.

`CR_PLATFORM_URL` is the platform's address (default `http://localhost:8000`).
The suite signs in as `CR_ADMIN_USER` / `CR_ADMIN_PASSWORD`, a staff account.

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
   answers `503 range_quota_full` (or `range_unavailable` for a short failure),
   and `play` waits and opens again.
3. The attack bot fires declared cases through `POST cases/`, sends free
   requests through `POST requests/` and runs tools through `POST tools/`.
   Every answer carries the action's marker, and `plays.marked` ties the alerts
   in `GET defence/alerts/` to it by `request_id`.
4. The customers fire the benign cases, once a minute, so benign traffic
   comes from the customers' program, never from the attack player. A WAF
   reload in the terminal goes live and prints only nginx's own output
   (`plays.nginx_said_only`); the platform replays the round's benign cases
   against that version in the background, and the replay decides only
   whether the version counts a mistake. The one
   refusal for what the files would block is a `limit_req` below the
   wargame's floor, refused before it goes live; apart from it the wrappers
   refuse a change that would blind the platform's records (the Defence rules
   at the top of `docs/DECISIONS.md`). An IDS reload goes live with no test
   (`plays.said_nothing_more`).
5. The score is read as the operator (`GET /api/rounds/<id>/score/`): the lost
   objectives with their detection marks, and the free actions by
   origin. A running round's score stays `pending` until the judge, so
   `plays.live_score` reads it once and `plays.score_when_ready` reads it once a
   turn until its condition holds; `plays.score` reads an ended round's score
   until the judge has run and fails naming the round when it is still pending
   after `plays.JUDGE_WAIT`. There is no per-case TP, FP, FN, TN; a test that needs to know
   whether a case was detected reads the alerts by marker (`plays.marked`,
   `plays.naming` for the case's `expect`, `plays.silent_cases` for the fired
   cases whose alerts do not name it).
6. `plays.close` ends the round and closes the allocation, which deletes the slot's
   stack; the platform builds a new one only for a wargame short of its
   `compute.pool` count (0 by default). It stops the allocation's heartbeat whatever the
   answer; `plays.Round` fails naming the allocation when the close is refused,
   and the run's last teardown fails once naming every allocation that would not
   close (`plays.unclosed`).

A test that needs another problem passes a `plays.Setup` (its own title,
posture and learner seat `side`) to `plays.play` or
`plays.Round`, with `matchup="atk_vs_bot"` when the defence player is the bot.
`played.attack` and `played.defence` are the clients of the two players: a bot's
player token, or the signed-in operator. A `pvp` round passes `humans=`, a
second account per side from `plays.human_account`, a context manager (signed up and approved;
deleted at teardown, or disabled when its round still runs and the delete is refused). `plays.in_shell` runs one command in a
terminal (`attack`, `defence` for the WAF, `ids` for the sensor) over the SSH
grant a human's terminal uses (`bots/shell.py`); `plays.apply_ids` writes the
sensor's rule file there, runs `sudo suricata -T` and the topology's reload,
and waits for the next IDS version (`plays.ids_reloaded` only reloads and
returns the shell's answer). WAF
postures are file edits: `plays.appended` adds lines to the recorded WAF file
(`plays.paranoia`, `plays.RULE_ENGINE_OFF` for `crs-setup.conf`) and
`plays.tune_waf` writes the changed files in the WAF terminal, reloads nginx,
puts the old files back when the reload is refused, and waits for the next WAF
version.

## Shared rounds

Opening an allocation is the slow part of the suite: a close deletes its slot's
stack, and the next allocation of a wargame with no ready range waits while the
platform builds one. Tests whose
claims hold on the same traffic therefore share one round. `shared_rounds.py`
holds these as session-scoped fixtures; each one plays its round, does every
write the tests need and every live read, closes the allocation, and gives the tests
the recorded answers. No test body writes into a shared round, so the tests
pass in any order.

| Fixture | Tests it serves |
|---|---|
| `full_run` (every malicious case, one sqlmap run; it waits until every fired case's alerts name its `expect`) | `test_acceptance`, `test_w1_alerts`, `test_objectives`, `test_topology` |
| `w1_round` | loot (one digest changed, the round's own, then the previous round's in the next), objectives and the score kept from a player while the round runs; a tested WAF rule refusing the SQLi goes live before the loot, and the lost objectives carry no response mark (`test_score_reveal`); after it a request the WAF answers and, a second later, the SQLi case it refuses, so each breach is credited to the answered request: the platform counts an action started within 100 ms after a loss as before it (`CLOCK_SKEW`), and the second keeps the refused case out of that allowance |
| `origins_round` | origins (the next origin's traffic arrives from it) and the tool case |
| `rules_round` | three rounds, each on its own allocation: the invalid and the buffer-less rule; the noisy and the ported rule, where benign alerts show where benign traffic comes from and the reload of the noisy rule prints nothing more; the catch-all rule of `test_indiscriminate_defence` with the WAF's rule engine off, then an IDS reload of it that prints nothing about the normal requests |
| `terminal_round` | the attacker box, the command feed and the front door |
| `terminal_windows` | `test_window_correlation` (a free tool attributed by source and time) |
| `rogue_admin_round`, `option_flip_round` | `test_w2_authz`, two w2 allocations side by side; `rogue_admin_round` also serves `test_score_reveal` (the objective score, a detected loss with no response mark) |

The red-team run fires every attack request of w1 (`attack_requests` in
`wargames/w1/wargame.json`)
except the sqlmap variants other than `board-sqli-orderby-sqlmap`.
`CR_SQLMAP_VARIANTS=1` fires them all.

## Running in parallel

`bin/acceptance` starts several pytest processes over separate sets of modules
and prints one summary line with the totals of all of them.

- `bin/acceptance --plan` prints the split without running it.
- `--workers N` sets the number of slots to fill; by default it is the number
  of slots `GET /api/staff/range/` lists.
- `--only test_a,test_b` limits the run to those modules (`bin/verify --changed --live`);
  `test/test_a.py` names the same module, and a name that is no module under
  `test/` is refused before anything runs.
- Any other argument goes to pytest.

The split follows these rules:

- **No slot.** `test_geoip_durable`, `test_origin_placement` and
  `test_waf_geolocation` read only Elasticsearch and repo files and run in a
  process of their own from the start.
- **Groups.** For N > 1, the modules that share a session-scoped fixture are
  one group and run in one process. Every other module is a group of its own.
- **Queue.** A group that holds two allocations at once (`TWO_ALLOCATIONS`:
  `test_concurrent_rounds`, `test_w2_authz`) takes two slots; every other
  group takes one. Two-slot groups go first, then the rest heaviest first by
  the seconds in `durations.json`.
- **Standing stack.** Some modules need a slot but play no round of their own
  (`STANDING_STACK` in `bin/acceptance`). Beside another process they share one
  allocation the group holds; `range.py` sends a call that names no allocation to it. The
  last containment test writes a file on that allocation's WAF, closes the allocation and
  checks that the slot's WAF is a new VM without the file.

## How the suite reaches the range's hosts

- `range.py` runs a role's command through the platform container's own range
  adapter (`manage.py run_on_role --allocation <id>`), which reaches the slot that
  allocation holds; a call may name a slot instead (`run(role, argv, slot=N)`), for
  a host read after the allocation closed. The `scorer` role runs on the platform
  container itself.
- It runs the attacker's command in a login shell, as the terminal runs it.
- `range.run_side_by_side(role, {key: argv})` starts several commands in one
  shell on one host; the containment checks send each host's probes in one call.
