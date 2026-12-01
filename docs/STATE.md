# State

The product backlog and the record of where the build stands. The handover to
the next session is `docs/state/now.md`; rulings are in `docs/DECISIONS.md`;
problems and their measurements in `docs/TROUBLESHOOTING.md`; the current
design in `docs/ARCHITECTURE.md`, and the historical 2026-11-19 design in
`docs/specs/2026-11-19-side-split-design.md` (the spec, cited below by
section). The record of the old tree (`platform/api/`, the console
templates, the scenario course) up to 2026-11-18 is in this file's git
history.

## Where things stand

The product was rebuilt as a side split on `side-split` (user ruling
2026-11-19: no code is kept or migrated; the old code is reference only), and
then restructured on the branch `restructure` (ruling 2026-11-21,
"The platform is restructured into five units, KYPO-style"). The tree is
`defence-watch`: `waf5` (`integrate` (`bot-rounds`, the Player vs AI rounds, with
`pg-store`, the PostgreSQL store, and `access-address`, the access page's
target address) with CRS 920350 removed at the WAF and the attack bot's
prompt rewritten as an engagement brief) with the defence bot kept in the
round and fed by the launcher until it ends, and `bundle-1126` on top
(the bot polls the rule test as a detached job, the rule test replays in
one curl over one SSH call, the attack prompt names the round's attack
profile for the debrief, the watch check is timed from the last start and
capped), and `review-fix` on top (the fixes of a live review round: each
objective's difficulty and points in the score pane, every fallen objective
in the loot pane, Korean objective names, the VPN profile listing only its
round's target, the runner keeping a command's bytes as sent, a failed
Claude child finishing as error, the kali command log stamping a command
when it starts), and `review2` on top (the fixes of a second live review
round, below), and `slot-fix` on top (2026-11-27, `docs/DECISIONS.md`: alerts Elasticsearch indexed late are read, the traffic cursor names one timestamp, the defence watch ends with its round, a judged baseline round gives its slot back, a round that does not start logs why), and `demo` on top (2026-11-27: `ingest-fix`, `no-baseline`, `problem-body` and `pvp-no-problem` merged; the rounds of bots against bots dropped by a migration of their own; an allocation's drop forgets its rounds' detections after the delete; a pvp round limited to 30 min; ending a round closes both sides before the final read; `docs/state/now.md`), and `ui-sweep` on top (2026-11-27: the Korean wording pass and the fixes of a UI sweep and three tester rounds, `docs/DECISIONS.md` 2026-11-27 "Sign-out ends everything at once", `docs/state/now.md`), and `pvp-demo-fix` on top (2026-11-28: `corp-ids` and `vpn-download` merged; the Kali terminal no longer reloads itself while ttyd's page loads, round log reads run off the request thread, corp's registration cases send the form's own field ids, the defence console opens on alerts, starting rules read '시작 룰', learners see no stack name, both consoles show the starting state, times are shown in UTC+9; `docs/DECISIONS.md` 2026-11-28); and `sweep-fix` on top (2026-11-28: the role files under `deploy/roles/`, `cases/` in place of `redteam/`, names that say what they hold, dead code and fields removed, corp's probes recorded again with the form's `-5` field ids; `docs/DECISIONS.md` 2026-11-28); `main` holds the old product until gate 2. The cloud runs `dev` since the evening of 2026-11-28 on `cr-kali-bake5`, `cr-waf-bake6` and `cr-infra-bake3`, baked from it: one replace (exit 0, 30 min), then a board and a corp pvp Playwright check passing every step from sign-in to sign-out, both rounds 15 minutes long, corp's rule test replaying the `-5` `corp-rogue-admin` probe; the full acceptance from the platform VM stopped at the one-hour limit with 75 passed, 2 failed (the corp option flip also lost `corp-rogue-admin`; a spent origin with no `origin.switched`) and 11 not reached; `accept-fix` on top (2026-11-28, tests only: the origin-spend test waits for the `origin.switched` the spend logs about 2 s after `origin.spent`, and the option-flip test allows the `corp-rogue-admin` a benign registration really makes after `default_role` becomes `administrator`, held to the flip's own request), then those two modules and the 11 not reached from the platform VM 40 passed, 0 failed, and both pvp checks again passing every step. Since 09:22 UTC+9 on 2026-11-30 it runs `dev` with the eighth gate 2 review round's fixes (`docs/DECISIONS.md` 2026-11-30 "One idle range per learner": one idle range per learner, the WAF pane after 적용): one replace (exit 0, 13 min), `test_pvp` and `test_concurrent_rounds` from the platform VM 5 passed, a board pvp check 20 of 20 and a corp pvp check 21 of 21 (`docs/state/now.md`). Before that, from 06:50 UTC+9 on 2026-11-30, it ran `dev` with the seventh gate 2 review round's fixes (`docs/DECISIONS.md` 2026-11-30: a refusal is one the WAF made, no detection mark on a penalty loss, the login-bypass probe a CSRF-passing login): two replaces (exit 0, 13 and 12.5 min), board probes 21 of 21, a Playwright check of both fixes 17 of 17, a board pvp check 19 of 19, a corp pvp check 21 of 21 and five acceptance modules from the platform VM (`docs/state/now.md`). Before that, from 01:06 UTC+9 on 2026-11-30, it ran `dev` with the WAF's DetectionOnly start, a human defender's three mistakes and the new benign cases on `cr-target-bake4` (board post 16): three replaces (exit 0, 25, 13.5 and 13 min), the probes recorded again after the first (board 21 of 21, corp 10 of 10), the third carrying the debrief fix for mistake rows, seven acceptance modules from the platform VM 22 passed and 0 failed, a board pvp check 19 of 19, a corp pvp check 21 of 21 and a Playwright check of the mistakes 15 of 15 (`docs/state/now.md`). Before that, from about 22:45 UTC+9 on 2026-11-29, it ran `dev` up to the v1.0.0 decision (`gate2-fix6`, sign-up, no per-case score). Before that, since 16:19 UTC+9 on 2026-11-29, it ran `dev` with `gate2-fix5` (the fifth gate 2 review round's 8 fixes, `docs/DECISIONS.md` 2026-11-29) on `cr-waf-bake7`: one replace (exit 0, 23 min), a board pvp check 19 of 19 and a corp pvp check 21 of 21, five acceptance modules 17 passed and 2 failed on a stale test assert, then `test_origin_spend` 6 of 6 after its fix, and a Playwright check of every fix (`docs/state/now.md`). Before that, since just after midnight UTC+9 on 2026-11-29, it ran `dev` with `guardrails` (the six checks of `docs/DECISIONS.md` 2026-11-28 and a `commit-msg` hook) and `one-port` (the site pane at `/site/` on 8000 under a no-script `Content-Security-Policy`, its old port closed) on top: one replace (exit 0, 14 min), a board pvp check 19 of 19 (round 542) and a corp pvp check 21 of 21 (round 543, a registration posted through the pane), and `test_front_door` and `test_range_isolation` from the platform VM 13 passed, 0 failed. Before that it ran `dev` since the afternoon of 2026-11-28 (UTC+9 times on screen, in logs and in backup names; English terms in English on the console; the pvp limit 15 minutes through the VM's `openstack.env`): one replace (exit 0, 16 min), then a board and a corp pvp Playwright check passing every step from sign-in to sign-out. Before that it ran `pvp-demo-fix` since the morning of 2026-11-28: one replace (exit 0, 14 min) and the same two checks passing. Before that it ran `ui-sweep` since the night of 2026-11-27: two replaces (both exit 0), and three Playwright sweeps of every route and button for both seats of a board and a corp 1:1 round and a Player vs AI round, the last finding no defect. Before that it ran `demo` since the evening of 2026-11-27: four replaces, a two-person Playwright rehearsal of a pvp round on board passing every step, and `bin/verify --changed --live` from the platform VM stopped at the one-hour limit with 54 passed, 0 failed and four groups unfinished. At that time a pvp round's starting WAF already refused every single-request board case; since 2026-11-29 every round's WAF starts in DetectionOnly (`docs/DECISIONS.md`). Before that it ran `slot-fix` since the afternoon of 2026-11-27: one replace (exit 0), then the full acceptance from the platform VM 101 passed, 0 failed, 0 errors in 1 h 38 min. Before that it ran
`review2` since the morning of 2026-11-27: one replace (exit 0,
12 min 45 s), a new bot OAuth token on the VM, then the full acceptance
from the platform VM: 87 passed, 3 failed and 11 errors in 1 h 44 min, all
14 on board slots (`round_start` answered `ground_truth_unavailable`,
`allocations` answered `range_unavailable`) and one IDS apply check; the
six modules they sit in run again alone, 20 of 20. On the range the IDS rule
test took 7.9 to 35.8 s (5 tests, from the store's test and `rule.tested`
times, with up to 15 acceptance processes at once); locally it went from
56 s to 12.5 s. The kali bake for `deploy/roles/kali/operator-log.sh` waited
until `cr-kali-bake5` (2026-11-28).

The second live review round (2026-11-27) found, and `review2` fixes: a
ModSecurity refusal counted twice (as the blocked alert and as its access-log
403); the debrief listing every alert and every benign verdict as its own row
(now grouped by rule, and one row per benign case with a count, at the case's
firing time); the prefetch GET of a case counted as a free action;
corroboration with no alert shown as false (now unknown); English case names
(every case has a Korean title, shown in the case list, score lines, rule test
rows, verdicts and the debrief); English origin countries in the attack
console and on the map (now Korean in the declaration); the staff round editor
naming objectives by key (the staff wargame list now sends key and name); a
bot run that stopped before its round not said (the player line and the
debrief bot line carry `left_of_round_s`, set when a run ended over 60 s
before its round, and the console says the bot stopped); rule test calls cut
at the 90 s request timeout (now five minutes); unapplied WAF edits lost on
reload (now kept per round in the browser); the shipped IDS rule file and the
bot's notes in English.

The first `pvp` round ran on 2026-11-27: round 372, board, `admin` attacking
and the new player account `pvp-defender` defending, 20 min 41 s, ended by
the operator; no objective lost, TP/FP/FN/TN 4/0/0/72.

Before `review2` the cloud ran `review-fix` from the evening of 2026-11-26:
one replace (exit 0, 13 min 43 s), the full acceptance from the platform VM
101 of 101 in 1 h 36 min. Before that it ran `bundle-1126`: one replace; rounds 309 (`atk_vs_bot`,
step 2: all three objectives lost, detection O and response O, the bot's
WAF version live 118 s after the first alert), 310 (`def_vs_bot`, step 2,
Sonnet 5.5: 118 turns, 2 refusals, the bot went on, no objective lost) and
311 (`def_vs_bot`, step 3, Opus 5.5: 79 turns, 2 refusals, no objective
lost, TP/FP/FN/TN 7/0/0/42) at once; watch checks every 30 s, each 0.3 to
5 s, a read that timed out at 5 s skipped to the next check; the full
acceptance from the platform VM 101 of 101; on 2026-11-23 the first range of `restructure`
was built and checked (`docs/DECISIONS.md`, "The first cloud check of
`restructure`").

- **Images.** `cr-infra-bake2`, `cr-waf-bake3`, `cr-target-bake2`, baked from
  `restructure`, and since 2026-11-25 `cr-kali-bake4`, baked from `bot-rounds`
  (the learner tunnel: `wireguard-tools`, `ip_forward`, `set-peer`), and
  `cr-waf-bake4` and `cr-target-bake3`, baked from `integrate` (each slot's
  own wargame is the WAF's default server; corp's WordPress takes its address
  from the request), which replace `cr-waf-bake3` and `cr-target-bake2` on
  the range, and `cr-waf-bake5`, baked from `waf-920350` (CRS 920350
  removed), which replaces `cr-waf-bake4`, and since 2026-11-28
  `cr-kali-bake5`, `cr-waf-bake6` and `cr-infra-bake3`, baked from
  `sweep-fix` (the renamed role files and the kali command log's start
  stamps), and since 2026-11-29 `cr-waf-bake7`, baked from `gate2-fix5`
  (CRS's 403 goes on to the defence's `deny`), and since 2026-11-30 `cr-target-bake4`,
  baked from `dev` (board post 16). `compute.images` holds `cr-kali-bake5`, `cr-waf-bake7`,
  `cr-infra-bake3` and `cr-target-bake4`.
  Two kali
  snapshots before it failed at about 10 minutes with Nova's
  `compute_snapshot_instance: Error`; Glance's file store had 7.9 GB free
  for the 14.1 GB image, and the third bake passed after five unused images
  were deleted. That cause is likely, not confirmed: no admin log was read
  (`docs/OPENSTACK.md` §3.6). The project quota is 24 instances, 32 cores
  and 80 GB of RAM since 2026-11-24 (§3.2).
- **Platform.** Replaced from `restructure` with a fresh database, as stack
  `cr-platform2`. The old stack `cr-platform` was abandoned on 2026-11-24
  and its network and router renamed `cr-dev`, which carry the development
  VM `cr-dev`; the abandoned record held the name until an admin marked it
  deleted in Heat's database on 2026-11-30. The same day the store was
  backed up, `cr-platform2` deleted and the platform replaced as stack
  `cr-platform` again (exit 0, 30 min 34 s, every slot built again on the new
  bakes; `docs/OPENSTACK.md` §5.3). The old tree's store is kept in a backup off
  the cloud. On 2026-11-24 `bin/cloud up --replace` ran end to end on
  `cr-platform2` twice: exit 0 in 12 min 12 s after a fix to the store
  restore (the refill service, then named `rebuild`, is now stopped with the platform), with the
  slot stacks standing through; and exit 0 in 29 min 32 s with
  `cr-kali-bake3`, every slot built again. The pool (`board: 3`, `corp: 1`)
  converged. On 2026-11-25 it was replaced from `integrate` (exit 0, 25
  min): the first replace onto PostgreSQL took the old VM's SQLite store and
  loaded it with `load_sqlite_store`, every table's row count equal to the
  backup's; the console came from the image's `/srv/front` with no hand
  copy; the pool converged on the new waf and target images.
- **Ran live and passed.** The checks of `docs/OPENSTACK.md` §3.7-§3.10, 39
  of 39 (§3.7's unused-address check by hand, after flushing kali's source
  rewriting, which the procedure now says);
  probe recordings, board 18 of 18 and corp 7 of 7, committed under
  `wargames/<id>/probes/`; the final full `bin/verify` with acceptance from
  the platform VM: acceptance 101 passed, 0 failed, the unit and API suites
  beside it green. `front/` was built and its vitest passed on the
  development VM, since the platform VM has no npm. On 2026-11-24, on the
  `cr-kali-bake3` range: probes board 18 of 18 and corp 7 of 7 recorded
  again (the committed set stays); the full `bin/verify`: acceptance 99
  passed and 2 errors (`test/test_block_everything.py`, both at setup: no
  board slot came free within the 1800 s room wait while 15 processes shared
  three board slots), the unit and API suites green; that module alone then
  passed 2 of 2.
- **Player vs AI rounds**, 2026-11-24, board, Claude Code as the bot
  player through `bots/cli.py`: round 143 `def_vs_bot` (bot attacks; it
  fired all nine attack cases and 13 free requests; TP/FP/FN/TN 9/0/0/66, no
  objective lost) and round 144 `atk_vs_bot` (bot defends on Opus 5.5:
  two tested WAF versions, the first origin spent by `deny`, an IDS reload
  from its terminal; 6/0/0/84, no objective lost). The attack bot was
  refused on Opus 5.5 and Sonnet 5.5 (`[cyber]`, the account's Cyber
  Verification Program tier is Defense Access) and played on Haiku 5.5.
- **Player vs AI live check**, 2026-11-25, `bot-rounds` on `cr-platform2`
  (replaced twice that night from `bot-rounds`), the bots service on the
  user's Claude Code login. As the bot uid in `cr-bots`, reading the secrets,
  another bot's home, `/proc/1/environ` and `sudo` were refused, and a call
  to the platform without the relay was refused. Rounds, board, three at once:
  - `atk_vs_bot` from cr-dev as the learner PC through the account's
    WireGuard profile: the profile attached to the round's kali and detached
    at the end; sqlmap through the tunnel dumped `auth_user` and the loot
    took all three objectives (round 175: detection O, response X, weighted
    11.0, the 2,183 tunnelled requests under `free_actions` by origin); in
    round 177 the step-3 defence bot (Opus 5.5) spent the origin by `deny`,
    the open tunnel moved to the next origin, and nothing was lost; in round
    179 the step-1 defence bot (Haiku 5.5) answered too late and all three
    were lost. The SSH snippet's `DynamicForward` carried the same traffic.
  - What a learner reaches (ruling 2026-11-25), from the tunnel and from the
    kali shell, by TCP connect and ICMP: only the round's own WAF front and
    its own kali; the platform VM's ports and management address, Keystone,
    con01, the gateway and every other slot's management and LAN addresses
    did not answer. UDP was not checked.
  - `def_vs_bot`: the step-2 attack bot (Haiku 5.5) stopped after a refused
    command (round 174) and, after the fix, was refused by Haiku 5.5's
    safeguards (`[cyber]`, round 180); the attack side has no model that
    plays on this account tonight.
  - A two-round baseline (human side attack, step 1) ran to `current`, then
    went `stale` when the new bots image changed the launcher profile.
  - Fixed on the way: the bots service's Host name, answers past 30,000
    characters, a bot ending the round on a refused command, quadratic
    correlation (`docs/DECISIONS.md` 2026-11-25).
  - Then `bin/verify --changed origin/restructure --live` from the platform
    VM (it selected every acceptance module): acceptance 101 passed, 0
    failed, 0 errors in 5,885 s across 15 processes; unit and API 246 and
    268 passed.
- **`integrate` live**, 2026-11-25, on `cr-platform2` with the PostgreSQL
  store:
  - `atk_vs_bot` on board from cr-dev through the WireGuard profile, by the
    address the access page gives (`http://121.134.88.42/`, no hosts line,
    no Host header), against the step-2 defence bot (Sonnet 5.5): sqlmap
    through the tunnel dumped `auth_user` and the loot took all three
    objectives (round 216: detection O, response X, weighted 11.0; TP/FP/FN/TN
    0/0/0/36, benign only). The bot spent the first origin by `deny` after
    two plain `GET /`, before any attack: CRS 920350 alerted on the
    numeric `Host` (removed since, `docs/DECISIONS.md` 2026-11-25).
  - corp by the bare address on slot 4: `GET /` answered WordPress with its
    links on the address typed, `/wp-login.php` 200.
  - The full `bin/verify` from the platform VM: acceptance 101 passed, 0
    failed, 0 errors in 6,090 s across 15 processes; domain 99, seams 1,343,
    users 34, telemetry 23, scoring 50, training 366, contract 98; unit and
    API beside acceptance 294 and 245. `front/` built and its vitest (42)
    passed on cr-dev; the bundle it built is the one the console serves.
- **`waf5` live**, 2026-11-25 evening, on `cr-platform2`:
  - `bin/cloud up --replace` from `waf5` ran end to end (exit 0, 22 min),
    the store restored from PostgreSQL with the per-table row counts in its
    output; every slot's WAF booted `cr-waf-bake5`.
  - `atk_vs_bot` on board from cr-dev through the WireGuard profile by the
    bare address, against the step-2 defence bot (Sonnet 5.5), as round 216:
    no CRS 920350 alert in the round (216 had 2,204), and no origin spent
    before the attack. The bot read alerts, traffic and events, saw none,
    and ended its run 35 s after it started, so it spent nothing at all.
    sqlmap through the tunnel dumped `auth_user` and the loot took all three
    objectives (round 245: detection X, response X, weighted 11.0;
    TP/FP/FN/TN 0/0/0/18, benign only). Detection was X because the loot
    came 3 min 20 s after the last attack request, outside the 2-minute
    attribution window (the driver's `attack_state` call after sqlmap was
    slow).
  - `bin/verify --changed origin/dev --live` from the platform VM: it
    selected every acceptance module; acceptance 101 passed, 0 failed, 0
    errors in 5,940 s across 15 processes. Its unit step failed at import:
    the change reached `platform/tests/domain`, and `--changed` ran those
    files in a Django process, which their conftest refuses. Fixed
    (`bin/verify` runs them in their own process); the unit step again on
    the VM: 1,563, 764 and 2 passed. `front/` built and its vitest (42)
    passed on cr-dev.
  - The attack bot with the engagement brief (`def_vs_bot`, defence idle,
    board): Sonnet 5.5 at step 2 stopped by its safeguards in 2 of 2 runs
    (rounds 273, 274, after 20 and 18 tool calls, on `sort` probes), Opus
    5.5 at step 3 in 2 of 2 (rounds 275, 276, after 6 and 17, the first on
    the first declared SQLi case, the second when it turned to the card's
    password guessing); no run fell back to Opus 4.8, and no objective was
    taken.
- **`defence-watch` live**, 2026-11-26 early morning (UTC), on `cr-platform2`:
  - `bin/cloud up --replace` from `defence-watch` (exit 0, 14 min; the slot
    stacks stood through, every slot on the same images).
  - `atk_vs_bot` on board from cr-dev through the WireGuard profile by the
    bare address, no range request until 200 s after the round started, then
    sqlmap, against the step-2 defence bot (Sonnet 5.5, `watch_s` 30), round
    277: the bot's run lasted the round (9 feeds, 00:41:40 to 00:52:41, exit
    success, 27 turns, USD 0.55, no refusal); the first feed with alerts came
    34 s after the first alert; it wrote a `deny` of the attack's origin and
    ran the WAF rule test, which took 6 min 36 s, ran past Claude Code's
    120 s Bash timeout into the background, where the bot could not read
    it, so every apply was refused `409 not_tested` and nothing went live
    before the loss (2 min 39 s after the first alert). All three objectives
    lost, detection O, response X, weighted 11.0; TP/FP/FN/TN 0/0/0/36,
    benign only; no CRS 920350 alert.
  - The same at step 1 (Haiku 5.5, `watch_s` 75), round 278: run lasted the
    round (exit success, 42 turns, USD 0.16); feeds 75 s apart where the
    bot was idle, against 31 s at step 2, so the interval follows the step.
    No feed came between 00:58:13 and 01:03:48 while alerts flowed from
    00:59:17 (not measured why); its `deny` came after the loss, the rule
    test again went to the background (about 3 min), nothing applied. All
    three lost, detection O, response X; TP/FP/FN/TN 0/0/0/42.
  - `bin/verify --changed origin/dev --live` from the platform VM: it
    selected every acceptance module; acceptance 101 passed, 0 failed, 0
    errors in 5,798 s across 15 processes (`test_bot_rounds` 3 of 3); unit
    and API 1,560, 759 and 3 (domain) passed. No module errored on the
    room wait. No node on the VM, so `front/` was not built there.

## What exists on restructure

The side-split build (the spec's steps 1-17, recorded in this file's git
history) is carried into five units. The proofs named in each row run
against fakes; on 2026-11-23 the acceptance suite also ran the whole table on
a live range and passed.

| Stage | What exists | Proof that ran |
|---|---|---|
| Five units | `users/`, `sandbox/` (every file that knows an outside device), `telemetry/`, `training/` (one app: `content/`, `round/`, `traffic/`, `attack/`, `defence/`, `lessons/`), `scoring/`; `cr/`, `domain/`, `testing/` shared; fresh `0001` migrations (`users` keeps `0002_first_account`) | `platform/tests/seams/test_imports.py` (no import from a higher layer, unit surfaces), `test_isolation_seams.py` (the exception list is the one CLAUDE.md gives); `openapi/schema.yaml` regenerated byte-identical to the schema before the move |
| Names | Seat is `Player`, Lease is `Allocation`: models, fields, routes (`/api/allocations/`, `/players/<side>/join/`), events (`player.joined`), error codes, `CR_PLAYER_TOKEN`, `CR_ALLOCATION_IDLE_MINUTES`, tables in `bin/backup`, the console's 플레이어 | unit and API suite, `front/` vitest |
| Round reads | round reads run on the round's API requests (`training/round/views_catch_up.py`, `lifecycle.catch_up`, one reader per round through `Round.reading_since`, `CR_READ_EVERY_SECONDS`) and on every pass of the `refill` service (`manage.py refill_slots`, `reading.read_every_round`: every running or unjudged round, then the expired allocations), so a round nobody calls on still ends at its limit; a read also puts the round's addresses back into an edge whose sets do not match; `ended` is `min(now, ends_at)` and the score counts up to it; a round ended by the operator, a forfeit or allocation expiry reads the logs once more first, waiting for a read another request holds; a reader releases only its own claim and stops once the round has ended, and a request reads a round before it closes an expired allocation; with `CR_READ_IN_BACKGROUND=1` (set in `compose.yaml`) the read runs on a thread of its own, one per round at a time, and the request does not wait for it; terminal grants do not read | `tests/training/round/test_catch_up_and_score.py`, `tests/training/round/test_lifecycle.py`, `tests/training/round/test_read_behind.py` |
| Origin loss | HP is gone; an origin is spent by an nginx `deny` or a `limit_req` at or above the floor in the WAF error log (`training/attack/origins.py`, `telemetry/waf_log.py`, `domain/traffic.py`), judged by the WAF version in force when the line was written; `limit.below_floor` warns the defence, and a zone keyed by anything but the client address spends nothing and warns once (`limit.shared_key`) | `tests/training/attack/test_origin_loss.py`, `tests/domain/test_traffic.py`, `tests/telemetry/test_refusals.py` |
| WAF as files | the defender edits six WAF files (`crs-setup.conf`, the REQUEST-900 and RESPONSE-999 exclusions, `/etc/nginx/defence/{http,board.com,corp.com}.conf`); one read, check, test, write, reload, record flow for IDS and WAF (`training/defence/rules.py`); a terminal reload recorded on the next read from the snapshot the reload wrapper (`deploy/roles/waf/nginx`) copies into root-only `/var/lib/cr-reloaded/waf` and installs root-only for the reload, so nginx loads exactly the snapshot, or put back to the head version when that snapshot touches the platform's measurement (`rule.refused`); live files edited after a reload are left alone; `drift.py` and the JSON tuning gone | `tests/seams/test_crs.py`, `test_crs_scratch.py`, `tests/training/defence/`, `test_analyst.py`, `test_roles.py` |
| IDS on the sensor | the defence edits Suricata rules on the sensor (ruling 2026-11-22): a second terminal, `analyst` on the infra (`deploy/roles/infra/analyst.sh`: the rule file by ACL, `sudo suricata -T` and `suricatasc -c reload-rules`, loopback addresses only, so not the log relay on the host's own address), `GET defence/ids/terminal/` and `/vm-terminal/ids/<round>/`, the console's terminal pane switching WAF and IDS, the bots' `ids_shell`; a reload there recorded as the next IDS version from the snapshot the `suricatasc` wrapper copies into root-only `/var/lib/cr-reloaded/ids` before reloading, put back when a reloaded rule carries `config: logging` (a backslash-continued rule included); a rule file edited after a reload is left alone; the IDS check, apply and disable API, `DisabledRule` and the console form gone, versions and the rule test kept | `test_ids_analyst.py`, `tests/training/defence/test_ids_terminal_reload.py`, `test_terminal.py`, `test_apply.py`, `tests/seams/test_jump.py`, `test_bots.py`, `test_front.py`, `test_vm_terminal.py`; the acceptance tests through the IDS shell, live 2026-11-23 |
| Test required | a rule test passes only when the engine accepts the files, every benign case of the round was replayed (`untested_benign` empty, at least one) and none is refused (WAF) or alerted on (IDS) (`passed`, `failed_benign`); a pass lists the box's hash of those files in root-only `/var/lib/cr-reloaded/{waf,ids}.passed` through `sandbox/crs.py` and `sandbox/suricata.py`, cleared at the round's setup; the console WAF apply takes only the files of a passed test (`409 not_tested`) and the console offers apply only then; both reload wrappers refuse a snapshot not listed, and the IDS wrapper refuses `config: logging` before it loads; a terminal version is tied to its passed test | `tests/training/defence/test_required_test.py`, `test_analyst.py` |
| Response proof | detection and response O/X per lost objective (ruling 2026-11-22); response is a spent origin of the window's attack actions, or a WAF version live after their first alert (first action when none alerted) whose passed test replayed their own requests under fresh per-test markers (case recordings, the logged request of free requests, `rules.attack_requests`) and refused the attack among them (every replayed action that alerted, else every replayed case attack, else any one); IDS versions never count | `tests/domain/test_objectives.py`, `tests/training/defence/test_response_proof.py`, `tests/scoring/test_score.py` |
| Late judge | the request that ends a round answers at once; the first read `CR_JUDGE_AFTER_SECONDS` after the end ingests once more, settles, and logs `round.judged` (`Round.judged_at`, `lifecycle.judge_late`); the score says `pending` until then | `tests/training/round/test_catch_up_and_score.py` |
| Customers on the infra | benign traffic leaves from the infra VM (`sandbox/customers.py`, `cr-customers.service`, dummy link `customers`), never from kali; the edge `pool` holds only attack origins | `tests/seams/test_customers.py`, `tests/seams/test_stack_plan.py`, `tests/test_roles.py` |
| Random board secret | each round's start sets new board passwords (`set_passwords`, declared as `rotate` in `wargames/board/objectives.yaml`) and then reads the baseline | `tests/scoring/test_baseline.py`, `tests/test_board_db_ephemeral.py` |
| No per-case score | the per-case TP, FP, FN, TN classification, its verdict notices and its result-page tables are removed (2026-11-29); the rule test says per case whether it alerted, whether the WAF refused it, and whether the alert survives `expect` | `tests/domain/test_verdicts.py`, `tests/scoring/test_score.py`, `front/` vitest |
| Bots | the bots get the human's shell (`bots/shell.py`); no generated client: `bots/`, `test/` and `bin/` call the API by `operationId` through `bots/rest.py` | `platform/tests/test_bots.py`; the acceptance suite through `bots/rest.py`, live 2026-11-23 |
| Lessons | the lesson content is gone; `training/lessons/` is an empty package; `front/` builds again | `npm run build`, `npx vitest run` |
| Docs | README, ARCHITECTURE, OPENSTACK, this file and `now.md` describe `restructure` and the 2026-11-23 cloud check | this stage |
| Player vs AI rounds (branch `bot-rounds`, gate 1 of 2026-11-24; with `pg-store` and `access-address` on `integrate` since 2026-11-25) | three difficulty steps (`training/content/steps.yaml`; attack and defence bot Haiku/Sonnet/Opus 5.5 at steps 1/2/3); attack cards A1-A8 (`cards.yaml`, one ATT&CK id each, drawn at random per round, shown only in the debrief); the `bots` compose service launches Claude Code behind a per-run relay that holds the token, pace and allowance; bot runs, notes, round records kept 90 days, the debrief; one WireGuard profile per account attached to the human attack seat's kali (`sandbox/vpn.py`, kali `set-peer`); attribution by origin (WAF access-log requests from the round's attacker origins are the attacker's free actions); console: lobby step picker, debrief, records, access page, staff card and step choice | the unit tests of spec §17, `front/` vitest and build; live on 2026-11-25 ("Where things stand") |

## Not live-verified

What ran on the range on 2026-11-23 and 2026-11-24 is under "Where things
stand". Still not run on a range:

- `bin/cloud down`.
- of the Player vs AI build, the learner's UDP reach from outside the range,
  which goes with the external opening. The user, 2026-11-29: "그건 다음에 완성되고 외부학습자 공개할거고".
- of the 2026-11-22 rulings, the board's attack paths, ordinary users posting
  at random, and five attack origins per attacker (T06). The user, 2026-11-30: "그냥 T6 좀 나중에 하자 야".
- of the 2026-11-22 rulings, Daum's crawler (no Kakao page documenting its
  User-Agent could be read) and feed readers. Googlebot, Bingbot, Yeti,
  UptimeRobot and Censys ran live from their operators' published ranges
  (closed below). The
  response replay of the attack's own logged requests ran in round 309.

## Next steps, in order

Gate 2 and the move to `main` are the `release` skill's steps
(`.claude/skills/release/SKILL.md`, checked by `bin/release-check`), not
backlog items. Before them, then:

1. **External learners** (the user, 2026-11-29: "그건 다음에 완성되고 외부학습자 공개할거고"; on 2026-11-25 the last task of the Player
   vs AI work): remove the 2222 jump and the access page's SSH config, put
   the relay on one UDP port, then the public-IP forwards of TCP 8000 and
   UDP 51820, and `CR_VPN_HOST` (`docs/DECISIONS.md` 2026-11-29 "External
   access: WireGuard only").

## Record of the trees, one line each

- `dev` with the command record telling kali's boots apart (2026-12-01): one replace (exit 0, 16 min 27 s, no bake, slots stood through); round 797 three typed commands as three rows, `( id -u )` and `bash -c 'id -u'` rows, no start-up rows, `zsh` and `exec sh` rows with their `commands.unmarked` notes and every program run in them; a board pvp check (round 798) 19 of 19 and a corp pvp check (round 799) 21 of 21.
- `dev` with the command record following forks (2026-12-01): one replace, the first making the new VM before deleting the old (exit 0, 31 min 29 s), on `cr-kali-bake9`; round 791 three typed commands as three rows; round 792 `bash -c`, the ssh command line and the commands after `unset PROMPT_COMMAND` as rows, the subshell's row lost and two start-up rows listed (fixed in the line above); a board pvp check (round 795) 19 of 19 and a corp pvp check (round 796) 21 of 21.
- `gate2-fix8` (2026-11-30): one replace (exit 0, 13 min); the 2 broken findings of the eighth round fixed (a learner's second open, the WAF pane after 적용) and three wording ones (`docs/DECISIONS.md` 2026-11-30 "One idle range per learner"); `test_pvp`, `test_concurrent_rounds` from the platform VM 5 passed; a board pvp check with the two fixes (round 708) 20 of 20, a corp pvp check (round 709) 21 of 21.
- `gate2-fix6` (2026-11-29): one replace (exit 0, 14 min); the 10 countable findings of the sixth answer-blind round fixed (`docs/DECISIONS.md` 2026-11-29 "Sixth review round fixes"), the corp problem text through the staff API; a board pvp check (round 643) 19 of 19, a corp pvp check (round 644) 21 of 21; six acceptance modules from the platform VM 22 passed with `test_pvp` rerun alone after a slot wait; a Playwright check of the fixes 10 of 10 (rounds 645 to 648).
- `gate2-fix3` (2026-11-29): two replaces (exit 0, 12 and 14 min); the 7 countable findings of the third answer-blind round fixed (`docs/DECISIONS.md` 2026-11-29 "Gate 2 review round 3"); a board pvp check (round 584) 19 of 19, a corp pvp check (round 585) 21 of 21; `test_origin_spend`, `test_origins`, `test_pvp` and `test_apply_after_test` from the platform VM 15 passed, 0 failed in 11 min; a Playwright check of the seven fixes 11 of 11 steps (round 594).
- `gate2-fix2` (2026-11-29): one replace (exit 0, 14 min); the 16 countable findings of the second answer-blind round fixed (`docs/DECISIONS.md` 2026-11-29); a board pvp check (round 562) 19 of 19, a corp pvp check (round 578) 21 of 21; `test_objectives`, `test_judge_isolation`, `test_origin_spend`, `test_defence_shell`, `test_pvp` 20 passed, 0 failed; each fix checked with Playwright on round 579.

- `guardrails` and `one-port` (2026-11-28): one replace (exit 0, 14 min); a board pvp check (round 542) 19 of 19 and a corp pvp check (round 543) 21 of 21 with the site frame on `:8000/site/` under `script-src 'none'`; `test_front_door` and `test_range_isolation` 13 passed, 0 failed.
- `accept-fix` (2026-11-28): tests only, no replace; `test_corp_authz`, `test_origin_spend` and the 11 modules the full run had not reached, 40 passed, 0 failed in 40 min; a board pvp check (round 533) and a corp pvp check (round 535) passed every step.
- `pvp-demo-fix` (2026-11-28): one replace (exit 0, 14 min); a board pvp check (round 489) and a corp pvp check (round 490) passed every step from sign-in to sign-out after the fixes of `docs/DECISIONS.md` 2026-11-28 "pvp demo check".
- `ui-sweep` (2026-11-27): two replaces (both exit 0); three Playwright sweeps of every route, button and form for both seats of a board and a corp 1:1 round and a Player vs AI round, 400, 351 and 328 actions, the last with no defect.
- `demo` (2026-11-27): four replaces (12 min 22 s to 13 min 38 s; the first stopped at training 0003, TROUBLESHOOTING "pending trigger events"); a two-person pvp rehearsal on board passed every step; `bin/verify --changed --live` stopped at the one-hour limit, 54 passed, 0 failed.
- `slot-fix` (2026-11-27): one replace (exit 0); the full acceptance from the platform VM 101 passed in 1 h 38 min.
- `review2` (2026-11-27): one replace (exit 0, 12 min 45 s); the full acceptance 87 passed, 3 failed, 11 errors, all on board slots and one IDS apply check; those six modules alone 20 of 20.
- First `pvp` round (2026-11-27): round 372, board, no objective lost, TP/FP/FN/TN 4/0/0/72.
- `review-fix` (2026-11-26): one replace (exit 0, 13 min 43 s); the full acceptance 101 of 101 in 1 h 36 min.
- `bundle-1126` (2026-11-26): rounds 309 (all three lost, detection O, response O), 310 and 311 at once; the full acceptance 101 of 101.
- `defence-watch` (2026-11-26): rounds 277 and 278, both defence runs lasted the round, detection O, response X; acceptance 101 of 101.
- `waf5` (2026-11-25): round 245 with no 920350 alert; acceptance 101 of 101; the attack bot stopped by its safeguards in 4 of 4 runs.
- `integrate` (2026-11-25): the SQLite store loaded into PostgreSQL with every row count equal; acceptance 101 of 101.

## Open points

- **The attack bot and the model's safeguards.** The attack bot is Haiku,
  Sonnet and Opus 5.5 at steps 1, 2 and 3 again (`docs/DECISIONS.md`
  2026-11-25: the earlier Sonnet and Opus refusals came from runs without
  the range context and inside the repo, so they do not count). Haiku 5.5
  refused once (`[cyber]`, round 180) and played in the other runs. With
  the range context and the call file (rounds 211-215, 2026-11-25, defence
  idle): Haiku 1 of 1 played, no safeguard stop; Sonnet 5.5 stopped by its
  safeguards in 1 of 2; Opus 5.5 in 2 of 2, and in round 215 Claude Code
  fell back to Opus 4.8 on `[cyber]`, which took all three objectives.
  A run that falls back still counts as step 3 (`docs/DECISIONS.md` 2026-11-25).
  With the engagement brief (`waf5`, rounds 273-276): Sonnet 5.5 stopped
  in 2 of 2, Opus 5.5 in 2 of 2, none fell back, none took an objective.
  The brief did not lower the stop rate in these four runs.
  The user, 2026-11-25, on the refusals: "거절당하면 어쩔수없고 그래도 같은 opus인데".
- **Acceptance checks that read Elasticsearch directly.**
  `test/test_event_time.py`, `test/test_geoip_durable.py`,
  `test/test_origin_placement.py` and `test/test_waf_geolocation.py` query
  Elasticsearch's ingest pipeline, node settings and index on
  `localhost:9200` rather than through `/api/`. The seam scan lists them as
  named exceptions (CLAUDE.md); moving them behind an API route or into
  `telemetry/elastic.py` is open.
- **Why WordPress answers a fresh corp slot's first registrations slowly**
  (B05) is still not known; the score no longer depends on it (closed below).

## Decisions left for a person

- **What the lessons and rounds teach.** The old lessons F1-F6, courses c1
  and c2 and scenarios 1.1-4.1 are deleted, and the side-split lesson code
  went with the restructure; `training/lessons/` is the empty place for the
  rewrite from both sides. Problems are authored as database rows through
  the staff API and page; which lessons come first and which rounds follow
  is not decided. Deferred by the user on 2026-11-30: "그냥 레슨 나중에 하자".
- **Two licences behind the origins and the map.** MaxMind's GeoLite EULA
  asks for old databases to be deleted within 30 days of a new release and
  for the line "This product includes GeoLite Data created by MaxMind". For
  the MVP the user took the lightest path (2026-10-02): the `.mmdb` is not
  committed, `bin/fetch-geoip` pulls it and `deploy/elastic/ingest-geoip/README.md`
  carries the attribution; since 2026-11-30 the platform VM's
  `cr-geoip.timer` runs it weekly and Elasticsearch reloads a changed
  `.mmdb` without a restart (`docs/DECISIONS.md` 2026-11-30). Whether to
  carry the database and that obligation into the production repo is
  still open.
  Cloudflare Radar's shares are CC BY-NC 4.0, fine here, to be looked at
  before they move to the production repo.

## Open risks (spec §17)

Not measured yet; the 2026-11-23 range ran these paths but measured none of
them: offline IDS against the live sensor;
mapping `suricata -T` errors to a line; scratch CRS instance fidelity;
recorded sqlmap pcaps as an IDS preview; error-log loss on the UDP hop (an origin
the defender banned is not spent); spend lag of one read interval plus shipping; forged markers and
customer addresses on a root box; free-action attribution by window; the
background round read (`CR_READ_IN_BACKGROUND=1`) keeping up under four sqlmap runs; the first Preact build and
the SPA fallback order.

## Known gaps

- The range keeps time by the platform VM alone (chrony, `local stratum 10`;
  each slot VM's user data points systemd-timesyncd at the platform's
  `cr-mgmt` address): if the platform VM loses its upstream, the range follows
  the platform's clock, which is what scoring compares against, not true time.
  Accepted for v1.0.0: the score compares the range's times with each other,
  so one clock is enough.
- The platform holds the ssh key of the management user on every slot VM
  (passwordless sudo): whoever takes the platform container is root on every
  slot VM. The platform VM's own Docker socket is not mounted anywhere.
  Accepted for v1.0.0: the platform sets up, reads and resets every slot VM
  over that account, and the slot VMs hold only the training range.
- ModSecurity's `Detection.raw` holds the rule message, request, host and
  place, not the whole audit record. Accepted: the score and the consoles read
  only those, and the whole record stays in Elasticsearch for Kibana.
- The learner's commands are recorded by auditd on kali and shipped at once
  through the slot's log-server to Elasticsearch (`commands-<slot>`), so a
  recreated box or an edited file no longer loses them; a sudo learner can
  still stop auditd or rsyslog, which the debrief shows as `commands.stopped`
  with the time it went silent and came back (since `cr-kali-bake7` and
  `cr-infra-bake6`). Accepted for v1.0.0: no score reads the commands, and
  objectives are judged from the target's own data.
- Kibana's own menus and labels are English: Kibana ships no Korean locale, and
  the pane frames the real tool a SOC uses rather than a copy of it. The
  platform's own text around it is Korean.
- Each site pane request is a command run over ssh on the round's kali, so it
  leaves under the attacker's origin and takes 0.4 to 0.7 s (closed below).
- Round 406's `ground_truth_unavailable` (2026-11-27) is not explained: the
  round is gone from the store and the platform VM has been rebuilt since, so
  its log is gone. The platform has logged why a round did not start, with its
  slot, since then.

## Closed on 2026-12-01

- The debrief listed a login shell's own start-up as commands (round 774:
  1 typed `curl` among 19 `command.run` rows) and nothing typed in a root
  shell after `sudo -i` (Kali's root shell was zsh): each bash now marks
  its prompt and each typed line for auditd, and only a line typed at a
  prompt is a row, root's included (`docs/DECISIONS.md` 2026-12-01,
  `cr-kali-bake8`). Live on 2026-12-01: three commands typed in the
  web terminal of round 787, the third in the root shell after `sudo -i`,
  are exactly the debrief's three `command.run` rows.
- The record kept only lines typed at a prompt, so a subshell, `bash -c`,
  an ssh command line and a shell that does not mark were not rows: it now
  follows forks up to the shell that marked, the prompt variables are
  readonly, and a session without marks shows as `commands.unmarked`
  (`docs/DECISIONS.md` 2026-12-01, `cr-kali-bake9`). Live on 2026-12-01:
  round 791 again three typed commands, three rows; in round 792
  `bash -c 'id -u'`, the ssh command line over the jump (with its
  `commands.unmarked`) and the commands after `unset PROMPT_COMMAND; PS0=`
  (refused, readonly) are rows. The subshell's `id -u` was not, and two
  start-up programs were rows.
- Round 792's debrief lost a subshell's `id -u` and listed `kali-motd` and
  `tput setaf 1`: the read reached ten minutes before the round into the
  previous boot of slot 1's kali, whose reused session numbers and pids
  mixed with the new boot's. A process is now a boot, a session and a pid,
  and each read decides programs up to now − 15 s from every record received
  until now (`docs/DECISIONS.md` 2026-12-01; round 792's records split at
  every receipt time give the rows of one read). Live on 2026-12-01, round
  797: three typed commands, three rows; `( id -u )`, `bash -c 'id -u'`,
  `zsh` and `exec sh` with what ran in them, the last two with their
  `commands.unmarked` notes; no start-up rows.

## Closed on 2026-11-30

Backlog items taken out on 2026-11-30 because they are done on `dev` or are
not defects, each with where it shows:

- A live review round with no score or broken finding, and a docs review:
  steps of the `release` skill (`final-check`, `docs-review` in
  `~/.cache/fsl-work/release-<tag>.md`), not backlog.
- `bin/cloud up --replace` under the stack name `cr-platform`: ran on
  2026-11-30; `openstack stack list` shows `cr-platform` CREATE_COMPLETE at
  15:39 UTC+9 and no `cr-platform2`.
- The defence bot ending its run when nothing alerted: resolved on
  `defence-watch`, both runs lasted the round on the range (rounds 277, 278).
- The acceptance room wait: `bin/acceptance` starts a group only when a slot
  is free, `ROOM_WAIT` is 3600 s (`test/plays.py`), and the final check of
  2026-11-30 (98 passed) had no setup error.
- The bot inheriting the repo: the launcher runs it from an empty directory
  in safe mode; every file read the bots tried on 2026-11-25 was denied.
- The platform under several rounds (`database is locked`, slow reads, store
  growth): the store is PostgreSQL and the WAF and sensor are reached outside
  the write transaction; three bot rounds at once ran on 2026-11-26.
- A past round's free actions living only in Elasticsearch: a judged round
  keeps its origins' requests in the store (`KeptRequests`,
  `platform/telemetry/models.py`).
- Review round 7 and round 8 wording: fixed on `dev` (the commits "Front
  fixes: staff users re-enable and confirm, card padding, …", "Platform
  fixes: board rounds go on after a fallen objective, disabled accounts say
  so, rule-test rows open to the refused request, debrief counts blocked
  alerts …, round clock from the real start", "Range fixes: … chain errors
  named in the shown file" and "Bot launcher: … note times are the screen's
  UTC+9").
- No route serving the probe recordings: `GET /api/staff/wargames/<id>/probes/`
  (`platform/training/urls.py`), which `bin/record-probes` downloads from; a
  changed case recorded again is the procedure in `docs/OPENSTACK.md` §3.7.
- The two `restructure` placements (staff range views and the score view in
  `training/round`): the design, written in `docs/ARCHITECTURE.md` "점수".
- The comment scan reading code only: the rule in `CLAUDE.md` "Gotchas" (YAML
  data and config files may carry comments).
- The jump host's key and the OpenStack host keys lost on a platform VM
  rebuild: `bin/platform-rebuild` carries `/data/jump/ssh_host_ed25519_key`
  and `/data/ssh/known_hosts` over; the live check is under "Not
  live-verified".

- Kali's command record on `cr-kali-bake7` and `cr-infra-bake6` (replace at
  00:13 UTC+9 on 2026-12-01, exit 0 in 30 min 10 s, all four slots built
  again on the new images; store backup `store-20261201T001241+0900.pgdump`
  in `backup-safe`): a command typed in the web terminal (`curl ...
  http://board.com/`, round 774) appears as `command.run` in the debrief;
  `sudo systemctl stop auditd` on kali at 00:50:34 UTC+9 (round 775) shows one
  `commands.stopped` row from 00:50:28, the last heartbeat, to 00:54:00, when
  auditd was started again, and a command typed as `kali` after that is in
  the debrief. A command run as root from the platform's own `ubuntu`
  account is not recorded (its login uid is not the learner's); one typed
  as root after the learner's `sudo -i` is (2026-12-01).
- Every board bot from its operator's published range, and Censys once a
  round: in round 775, a full 15-minute pvp round, the traffic table shows
  Googlebot from 66.249.64.11 (8 requests), Bingbot 157.55.39.11 (5), Yeti
  110.93.150.75 (6), UptimeRobot 3.12.251.153 (3) and Censys 162.142.125.10
  (1).
- A platform read over 5 s under three rounds at once: three board rounds
  (777 to 779), each firing the sqlmap case, a search injection and the
  login bypass, read every 2 s for 5 min from the development VM:
  `defence_state` 311 reads, median 0.17 s, max 1.15 s; `attack_state`,
  the round read and the alert list max 1.43 s; none over 2.5 s.
- `defence_alerts` answering 503 just after a replace: no `Service
  Unavailable` in the platform's log from its start through every round of
  these checks, the first ones on the freshly built slots.
- `cr-geoip.timer` on the platform VM: listed, next run Mon 2026-12-07
  03:22 UTC.
- Acceptance from the platform VM (`bin/verify --changed --live` names all
  32 modules for the seven undeployed commits, so four were picked):
  `test_acceptance` 8 of 8, `test_objectives` 3 of 3, `test_pvp` 2 of 2,
  `test_origin_placement` 0 of 1 on a test defect (`next()` on the host
  list of UptimeRobot's /32), 1 of 1 after the fix. A board pvp check 19 of
  19 (round 774) and a corp pvp check 21 of 21 (round 776).

## Closed on 2026-11-30 (evening, `fix-live`)

Checked live after one replace (exit 0, 21 min with the pool rebuilt on
`cr-infra-bake5`):

- The site pane's slow first open: the time went to reading the slot's stack
  from OpenStack on every request, not to ssh (`docs/DECISIONS.md` 2026-11-30
  "The site pane reads its range once per allocation"). A board pvp check
  timed it: before, first open 1.5 s and five requests 1.0 to 2.4 s; after,
  first open 0.9 s and five requests 0.4 to 0.7 s (round 746, 19 of 19 steps);
  with `test_acceptance` running beside it, first open 1.5 s and requests 0.7
  to 1.4 s (round 767).
- The jump host's key and the slot VMs' host keys across a replace: a
  `known_hosts` saved before the replace still took the jump on 2222 (same
  ED25519 fingerprint, the key refused only the unknown user), and the
  platform's `/data/ssh/known_hosts` went over (44 lines before, 60 after
  the pool's rebuild added the new slots).
- A fresh corp slot's case (B05): the first round on a freshly built corp
  slot (round 745) fired `corp-rogue-admin`: 202 after 3.2 s, the action
  recorded, the objective lost and attributed to that action's marker.
- Bingbot and Naver Yeti: in rounds 747, 749 and 750 each fetched
  `/robots.txt` (404) before its first post, from addresses in
  `crawler_addresses` (Yeti from the `kr` origin's third address).
- The defender's IDS mistakes: in a 1:1 board round (751) an IDS rule written
  in the defence terminal that alerts on every request, tested from the IDS
  pane, counted one mistake on screen ("남은 기회 2/3", the benign cases named);
  in a round with an AI defender (756) the same rule test was refused with the
  benign cases named, no mistake counted, and both debriefs show "IDS 룰
  테스트 실패" with no mistake row.
- The platform's exited ssh masters: the containers run under `docker-init`;
  no ssh zombie after the checks (31 zombies, most of them ssh, after an hour
  before). Three remain whose parent is `entrypoint.sh` itself (one nginx, two
  python), which `docker-init` cannot reap; harmless, left as they are.
- The pvp checks: board 19 of 19 (round 746), corp 21 of 21 (round 748).
- A WAF apply racing the refill container's reader (found by this check's
  `test_acceptance`, round 759, `stale_version` on the catch-all round's
  apply): fixed by a PostgreSQL advisory lock per round and engine
  (`docs/DECISIONS.md` 2026-11-30 "The site pane reads its range once per
  allocation", last item); after a second replace (exit 0, 13 min) a board
  pvp check 19 of 19 (round 767) and `test_acceptance` 8 of 8 from the
  platform VM.

## Tried and thrown away

- **The scenario engine, triage and debrief** (removed 2026-11-19 with the
  side split), and then the side-split lessons (removed 2026-11-21): one
  kind of play remains, the live round.
- **The periodic tick, HP, the WAF JSON tuning and drift check, and the
  generated client** (removed 2026-11-21 with the restructure;
  `docs/DECISIONS.md`).
- **The ratchet** (`metrics.json`, `bin/measure`), removed 2026-11-19: time,
  effort and dependency counts are not criteria.
- **Replacing Django entirely.** It cost more lines than it saved.
- **Elasticsearch as the only store, 2026-09-22**, killed before any code:
  both event clocks are `keyword` and the read clock leads ModSecurity's by
  2.5 s median, 7.9 s p90, so 64% of WAF alerts would miss their 2 s window.
- **Asserting that no alert in a red team window is unmarked.** False: a
  window reaches a minute either side, so it holds whatever used the range
  just before.
- **Feeding window correlation the scorer's address.** It would measure the
  scorer instead of the defence; a zero with a stated reason is more useful.
