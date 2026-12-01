# Now

The handover to the next session, kept short. The build record, one line per
tree, and the backlog are in `docs/STATE.md`; rulings in `docs/DECISIONS.md`;
problems in `docs/TROUBLESHOOTING.md`; the current design in
`docs/ARCHITECTURE.md`, the historical 2026-11-19 design in
`docs/specs/2026-11-19-side-split-design.md`; detail in `git log`.

Updated: 2026-12-01 (UTC+9, about 13:20).

## What the cloud runs

Since 13:02 UTC+9 on 2026-12-01, `dev` with the command record telling
kali's boots apart and deciding each row only once every record that could
change it has arrived (`docs/DECISIONS.md` 2026-12-01), on the same images
(`cr-kali-bake9`, `cr-infra-bake6`, `cr-waf-bake8`, `cr-target-bake4`; no
bake). One replace (exit 0, 16 min 27 s, every slot stack stood through),
store backups `store-20261201T122434+0900.pgdump` and
`store-20261201T124734+0900.pgdump` in `backup-safe`, `arm.sh` after.
Checked in round 797: `curl`, `sudo -i` and `id -u` in the root shell are
three rows; `( id -u )` gives its `id -u` and `bash -c 'id -u'` both rows;
no start-up line of a shell that marks its prompt; `zsh` is a row with a
`commands.unmarked` note at its start, and everything it ran (its own
`tput setaf 1` and `dircolors -b`, then `uname -m`) is recorded; `exec sh`
is a row `sh` with its note, then `id -u` and `hostname` typed in `sh` are
rows; the ssh command line over the jump is its own session with its note.
A board pvp check 19 of 19 (round 798) and a corp pvp check 21 of 21
(round 799), each on its first run.

Before that, since 11:21 UTC+9 on 2026-12-01, `dev` with Kali's command record following
every program a learner's session runs, only each shell's start-up left out
(`docs/DECISIONS.md` 2026-12-01), on `cr-kali-bake9` (baked for it),
`cr-infra-bake6`, `cr-waf-bake8` and `cr-target-bake4`. One replace, the
first that makes the new VM before it deletes the old (exit 0, 31 min 29 s,
the platform down 11 min, every slot built again; `docs/OPENSTACK.md` §5.3),
store backups `store-20261201T110857+0900.pgdump` and
`store-20261201T111030+0900.pgdump` in `backup-safe`, `arm.sh` after.
Checked: round 791, `curl`, `sudo -i` and `id -u` in the root shell are
exactly the debrief's three `command.run` rows; round 792, `( id -u )`,
`bash -c 'id -u'`, `unset PROMPT_COMMAND; PS0=` (refused: both are
readonly, so the shell kept its marks and the debrief has no unmarked note
for it), `uname -m` and `hostname` typed, then `ssh kali@<kali> 'id -u'`
over the jump: `bash -c 'id -u'` with its `id -u`, `uname -m`, `hostname`
and the ssh command line (its own session, with a `commands.unmarked` note)
are rows, but the debrief lost the subshell's `id -u` and gained
`/usr/bin/kali-motd` and `tput setaf 1` from shell start-ups: the read
reached into the previous boot of the slot's kali (fixed since, above). A
board pvp check 19 of 19 (round
795) and a corp pvp check 21 of 21 (round 796), each on its second run: the
first runs (rounds 793, 794) timed out filling the WAF editor while the
development VM's load average was 6 on 4 cores, and passed with it under 1.

Before that, since 03:43 UTC+9 on 2026-12-01, `dev` with Kali's command record kept to
the lines typed at a prompt (each bash marks its prompt and each typed line
for auditd; root's shell is bash; `docs/DECISIONS.md` 2026-12-01) on
`cr-kali-bake8` (baked for it after deleting the unused `cr-kali-bake6`),
`cr-infra-bake6`, `cr-waf-bake8` and `cr-target-bake4`. One replace (exit 0,
31 min, every slot built again), store backup
`store-20261201T031044+0900.pgdump` in `backup-safe`, `arm.sh` after.
Checked: round 787, three commands typed in the Kali web terminal
(`curl ... http://board.com/`, `sudo -i`, `id -u` as root) are exactly the
debrief's three `command.run` rows; a board pvp check 19 of 19 (round 788,
its one `curl` the only row) and a corp pvp check 21 of 21 (round 789).

Before that, since 00:43 UTC+9 on 2026-12-01, `dev` with Kali's command record (auditd on
kali, shipped through the infra router's 514/tcp to Elasticsearch, gaps shown
in the debrief), every board bot from its operator's published addresses and
Censys once a round, on `cr-kali-bake7`, `cr-infra-bake6` (baked for it after
deleting `cr-slot-3` for room on com01), `cr-waf-bake8` and `cr-target-bake4`.
One replace (exit 0, 30 min 10 s, every slot built again on the new images),
store backup `store-20261201T001241+0900.pgdump` in `backup-safe`, `arm.sh`
after. Checked: a command typed in the web terminal and a stopped auditd in
the debrief (rounds 774, 775), the five bots from their published ranges and
Censys once in a full round (775), three board rounds at once with every read
under 1.5 s (777 to 779), no `defence_alerts` 503, `cr-geoip.timer` listed,
`test_acceptance` 8 of 8, `test_objectives` 3 of 3, `test_pvp` 2 of 2 and
`test_origin_placement` 1 of 1 after a test fix, a board pvp check 19 of 19
and a corp pvp check 21 of 21 (`docs/STATE.md` "Closed on 2026-11-30").
The debrief then listed the terminal's login-shell start-up as about 16
`command.run` rows, fixed since (above).

Before that, since 19:35 UTC+9 on 2026-11-30, `dev` with `fix-live` (the site pane reads
its range once per allocation, the platform and refill containers under
`init`, Bingbot, Yeti and a Censys banner grab in the board's traffic, a WAF
or IDS apply held across processes by a PostgreSQL advisory lock;
`docs/DECISIONS.md` 2026-11-30 "The site pane reads its range once per
allocation") on `cr-infra-bake5`, `cr-kali-bake6`, `cr-waf-bake8` and
`cr-target-bake4`. Two replaces: 17:39 (exit 0, 21 min, every slot built
again because the `kr` origin gained an address) and 19:21 for the lock (exit
0, 13 min), each with its store backup in `backup-safe`
(`store-20261130T174013+0900.pgdump`, `store-20261130T192235+0900.pgdump`)
and `arm.sh` after. Checked after the first, from the development VM: B05 on
the freshly built corp slot (round 745), a board pvp check 19 of 19 with the
site pane timed (round 746), a corp pvp check 21 of 21 (round 748), three
board rounds at once read every 2 s for 7 min (`defence_state` 4 of 329 reads
over 5 s, max 6.5 s), an IDS mistake for a human (round 751) and none for an
AI defender (round 756), Bingbot and Yeti in the traffic of rounds 747, 749
and 750; from the platform VM `bin/acceptance --only
test_corp_authz,test_objectives,test_pvp,test_acceptance` 14 passed and 2
errors, the `test_acceptance` catch-all round's apply answering
`stale_version` (the race the lock fixes). After the second: a board pvp
check 19 of 19 (round 767, the WAF apply in 5.2 s) and `test_acceptance` from
the platform VM 8 of 8. A first `test_acceptance` right after the second
replace errored twice on `elastic_unavailable`: Elasticsearch refused a search
of a sensors data stream whose first index had just been made ("missing
shards"); the rerun ten minutes later passed. No benign case changed, so no
probes were recorded.

Before that, since 16:10 UTC+9 on 2026-11-30, `dev` on stack `cr-platform` again
(`docs/OPENSTACK.md` §5.3): the store backed up
(`store-20261130T153631+0900.pgdump`, in `backup-safe`), `cr-platform2`
deleted, then `bin/cloud up --replace --ref dev` exit 0 in 30 min 34 s, the
store restored (29 users, 543 round records, 0 rounds before and after), all
four slots built again on `cr-kali-bake6`, `cr-waf-bake8`, `cr-infra-bake4`
and `cr-target-bake4`, `arm.sh` run. A board pvp check (round 742) 19 of 19
and a corp pvp check (round 743) 20 of 20. Googlebot's address (73.0.0.44)
shows in round 742's traffic table with its `/robots.txt` 404 and one post
(B02); UptimeRobot did not read in the round's 2.5 min of traffic. B05 is
not fixed but its cause is seen: on the freshly built corp slot the first
registrations took 10.4 s (benign), 19 s (site pane) and over 15 s (the
`corp-rogue-admin` case), later ones 1.5 to 2.8 s; the case's curl
`--max-time` of 15 s (`REQUEST_TIMEOUT` in `training/attack/cases.py`) ran
out (WAF 499 after 15.0 s), the platform answered 503 and kept no action,
while WordPress had already made the account, so the lost objective was
attributed to the access-log line, a free action. No benign case changed
since the last probe recordings, so none were recorded.

Before that, `dev` on `cr-platform2` with the eighth gate 2 review round's fixes
(`docs/DECISIONS.md` 2026-11-30 "One idle range per learner": a learner's
second open returns the range held, one open in flight, the WAF pane waits for
its fresh read after 적용), replaced at 09:22 UTC+9 (exit 0, 13 min), on top of
the seventh round's (a refusal is one the WAF made, no detection mark on a
penalty loss), on `cr-target-bake4`, `cr-waf-bake7`,
`cr-kali-bake5` and `cr-infra-bake3` (no bake: the scratch WAF's
`X-Upstream-Status` line is written by `sandbox/crs.py`). On 2026-11-30
(UTC+9): a replace at 05:52 (exit 0, 13 min), `bin/record-probes board`
(21 of 21; `board-sqli-login-bypass` now a CSRF-passing login answered 200),
the probes committed and a second replace at 06:37 (exit 0, 12.5 min) so the
platform's clone carries them; rule tests read the probes from
`/opt/cr/wargames`, so new recordings reach a round only through a replace.
Problems 16, 17, 19 and 20 no longer describe the per-case score (staff API).
Before that, from 01:06 it ran `dev` with the WAF's DetectionOnly start, a
human defender's three mistakes and board post 16. The store backups of the
replaces are in `~/.cache/fsl-work/backup-safe/`.
Live with it:

- One port. The site pane is `/site/<round>/<host>/` on 8000 under
  `Content-Security-Policy: sandbox allow-forms allow-same-origin; script-src 'none'; object-src 'none'; base-uri 'none'`
  (`docs/DECISIONS.md` 2026-11-28 "One port"). The old site port is gone from compose
  and from the `cr-platform` group, which now opens 22, 2222, 8000 and
  udp 51820-51919. The user forwards 8000, 2222 and udp 51820-51919.
- The guardrails (`docs/DECISIONS.md` 2026-11-28 "Six checks"), with a
  `commit-msg` hook and a CI step refusing attribution lines. Each clone
  turns the hooks on once: `git config core.hooksPath .githooks`.
- The terminals run with `TZ='<+09>-9'`, so `date` shows `+09`.

Sign-up needs an email and is accepted only from `CR_SIGNUP_FROM` internal ranges (`docs/DECISIONS.md` 2026-11-29 "Sign-up only from inside").

The pvp time limit is 15 minutes, the code default. `main` holds the old
product until gate 2.

## Checked live today

- After the round-8 fixes (2026-11-30, UTC+9): from the platform VM,
  `bin/acceptance --only test_pvp,test_concurrent_rounds` 5 passed, 0 failed
  in 4.5 min. A board pvp check with the two fixes (round 708,
  `~/.cache/fsl-work/pvp-check/r8/`) 20 of 20: a double click on 범위 열기
  sent one POST and made one range; after 적용 the WAF pane showed the
  reading line for 3.5 s and then the On notice, with no sample (6 in the
  first second, 15 in all) showing the new version beside DetectionOnly or
  `수정함`; a learner's double click made one range, a second open of corp
  answered 200 with it and an open of board 409 `range_held`. A corp pvp check
  (round 709) 21 of 21 on the third run: the first stopped at the site-pane
  registration (503 on a fresh slot, as in r7), the second waited out a corp
  refill.

- After the round-7 fixes (2026-11-30, UTC+9), on the second replace: a
  Playwright check (round 692, `~/.cache/fsl-work/pvp-check/r7/`) 17 of 17.
  With the WAF in DetectionOnly and a site file holding only a comment, the
  rule test read 차단한 공격 0/6, `board-sqli-login-bypass` 통과 with 942100
  and 949110 alerts, and neither replayed attack action refused; after
  `SecRuleEngine On` its test refused 2 of 2 replayed actions, so the WAF's
  own 403 still counts with the upstream-status signal. The three penalty
  losses show — under 탐지 on both result pages. A board pvp check 19 of 19
  and a corp pvp check 21 of 21 (the first corp run stopped at the site-pane
  registration, 503, while the benign registrations of the same fresh slot
  timed out; the rerun passed). From the platform VM,
  `bin/acceptance --only test_rule_test_isolation,test_block_everything,test_apply_after_test,test_rule_changes,test_score_reveal`:
  16 passed, 1 failed in 40.6 min; the failure was
  `test_rule_changes` criterion 4, whose noisy IDS rule still keyed on the
  `release notes` search the 2026-11-29 fairness review replaced with
  `모니터 암`; fixed in the test, then `test_rule_changes` alone from a copy of the clone 2 passed in 8.7 min.

- After the DetectionOnly start and the mistakes (2026-11-30, UTC+9), on the
  second replace: from the platform VM, `bin/acceptance --only test_rule_test_isolation,test_block_everything,test_concurrent_rounds,test_score_reveal,test_board_loot,test_objectives,test_pvp`:
  22 passed, 0 failed in 33.5 min (4, 2, 3, 5, 3, 3 and 2). A board pvp
  check (round 672) 19 of 19 and a corp pvp check 21 of 21, each turning
  the WAF from DetectionOnly to On before its rule. A Playwright check of
  the mistakes (round 675, `~/.cache/fsl-work/pvp-check/mistakes/`) 15 of
  15: the DetectionOnly notice and `rule_engine` DetectionOnly at the start,
  On after a passed test and apply, a rule refusing
  `board-normal-comment-orm-order` counted once (남은 기회 2/3, named by its
  title), a `deny` of a customer address counted once (1/3, the address
  named), a third mistake ending the round as 방어 실패, and the three kept
  objectives lost with `penalty`, no response and no attribution, marked
  방어 실패로 잃음 with the penalty note on both result pages. A test whose
  file nginx refused (`invalid parameter`) counted nothing. The debrief
  printed the mistake rows as raw codes (`benign_refused`); fixed (the event
  body names it `mistake`) and deployed by the third replace; the same
  check again (round 676) 15 of 15, the debrief now reading `실수: 정상 고객 IP deny ·
  남은 기회 1`.

- After the round-6 fixes: a board pvp check (round 643) 19 of
  19 steps and a corp pvp check (round 644) 21 of 21. From the platform VM,
  `bin/acceptance --only test_bot_rounds,test_origin_spend,test_score_reveal,test_apply_after_test,test_rule_changes,test_pvp`:
  20 passed, 2 errors in 41 min; the two were `test_pvp` waiting 30 min
  for a board slot while six groups shared three, and `test_pvp` alone then
  passed 2 of 2. `bin/select-tests` named all 88 acceptance tests (the
  change reaches `training/models.py`), past the hour, so these modules,
  the ones that hold the changed behaviour, ran instead. A Playwright check
  of the fixes (rounds 645 to 648) passed 10 of 10 steps: the probes card's
  lead and confirm, 내 자리 listing a held range, the sidebar's 적용 기록 0.7 s
  after a WAF apply, 잃은 IP on both consoles, an IDS terminal reload
  recorded in 13 s with no page load, the deny version before the spend in
  the debrief, no Hangul WordPress in problem text. A Player vs AI round
  (642): the bot's notes and closing were Korean with no gloss; the attack
  bot ended its own run after 3 minutes, following a safeguard refusal,
  and its closing is a mid-round status rather than an intent note (open
  point below).
- After the round-5 fixes: a board pvp check (round 607) passed 19 of 19
  steps and a corp pvp check 21 of 21. From the platform VM,
  `CR_PLATFORM_URL=http://192.168.2.247:8000 uv run bin/acceptance --only test_tool_cases,test_origin_spend,test_bot_rounds,test_score_reveal,test_objectives`:
  17 passed, 2 failed in 35 min; the two were `test_origin_spend` asserting
  the `origin.spent` body without its `spent_at`, fixed in the test, and
  `test_origin_spend` again: 6 passed. On a fresh platform VM `bin/acceptance`
  needs `uv run` (the system python has no pytest). A Playwright check
  (rounds 619 and 622, `~/.cache/fsl-work/pvp-check/fixes-r5/`): the staff
  probes card shows 있음 with 18/18 and 7/7; the IDS test shows `pcap 재생`
  with its explanation; a live `deny` spent its origin 10 to 12 s after
  apply on a request CRS refused, with no request passing CRS; a sqlmap
  tamper run from the next origin stopped with `origin_spent`, exit 143, and
  its output grew 0 bytes in the next 60 s; the case badge reads
  `IP를 잃어 플랫폼이 중지` and the debrief `도구 중지 · 출발지 IP를 잃어 플랫폼이 멈춤`;
  with the corp slot held, range 열기 shows `빈 range를 기다리는 중` and
  그만 기다리기 clears it. A `def_vs_bot` round (623, step 2, Sonnet 5.5, ended by the operator after 8 min) left a closing in Korean prose on the first ask, naming what the bot aimed at and why; no English bot text reached the timeline.

- After the round-3 fixes: a board pvp check (round 584) passed 19 of 19
  steps and a corp pvp check (round 585) 21 of 21. From the platform VM,
  `CR_PLATFORM_URL=http://192.168.2.247:8000 bin/acceptance --only test_origin_spend,test_origins,test_pvp,test_apply_after_test`:
  15 passed, 0 failed in 11 min. Without `CR_PLATFORM_URL` the run reaches
  no platform: 8000 listens only on the VM's own address, and Django
  refuses that address as a host. A Playwright check of the fixes (rounds
  588 on the first replace, 594 on the second, 11 of 11 steps each; `~/.cache/fsl-work/pvp-check/fixes-r3/`): the attack
  console before the start shows no server error (state 200, cases 409
  `round_not_started`) and lists the cases once the round starts; a WAF
  test that refuses every request names the benign cases by title; deny of
  the attacker's address spends the origin, and the debrief reads
  `출발지 5.188.10.10 소진 · 블루팀 deny로 차단` and 플랫폼 정상 트래픽; after
  the end the IDS and WAF test buttons are off with a notice; 다시 발급 and
  폐기 arm on the first press and send nothing; 공유 네트워크 shows
  `있음: cr-mgmt` on load, and a build reports that nothing needed creating.
  A kept bot record (round 582) shows the closing once and no `kept`.
  Seen in passing: one `GET defence/traffic/` 503 during a rule test.

- After the round-2 fixes: a board pvp check (round 562) passed 19 of 19
  steps and a corp pvp check (round 578) 21 of 21. From the platform VM,
  `bin/acceptance --only test_objectives,test_judge_isolation,test_origin_spend,test_defence_shell,test_pvp`:
  20 passed, 0 failed in 32 min. A Playwright check of the fixes (round
  579, `~/.cache/fsl-work/findings-r2/`): the jump key stays the same across
  the console's open and reload and the access page; Discover's nginx
  error-log rows carry source_ip and the error line; Kibana after the end
  says 끝난 라운드입니다. and loads no Kibana page; the defence console reads
  공격자 달성 0 / 3; an unsettled loss reads 탐지 판정 중; a round past its
  limit reads 끝내는 중 with no 기권; rule-test and score rows carry
  `expect`; the debrief tells 출발지 포기 apart and says 3회 실행 on folded
  benign rows; 시작 stays disabled while a seat is empty; the home hero says
  6 like its tiles; pool 채우기 left the three ready free slots idle.

- After the one-port replace: a board pvp check (round 542) passed 19 of 19
  steps and a corp pvp check (round 543) 21 of 21. Both checks now require
  the site frame on `:8000/site/` with the policy above. On corp a
  registration posted through the pane (302, one POST row), and the
  browser logged `Blocked script execution` for the target's scripts.
  `bin/acceptance --only test_front_door,test_range_isolation` from the
  platform VM: 13 passed, 0 failed in 7.5 min. `bin/select-tests` named all
  88 acceptance tests for the change (the Heat template and `cr/config.py`
  are named by no test), past the one-hour limit, so these two modules, the
  ones that check what reaches the platform VM, ran instead.
- Before the one-port change, on the tree before it:
  both pvp wargames passed every step from sign-in to
  sign-out (rounds 499 board, 500 corp; `~/.cache/fsl-work/pvp-check/`):
  on corp the attack takes the objective, IDS sid 9000201 alerts, the
  defender's WAF rule passes its test, goes live and the same attack gets
  403; on board the search SQLi is refused by CRS and then by the
  defender's rule. Both rounds ran 15 minutes from start to `ends_at`.
- corp's WAF rule test replays the re-recorded `corp-rogue-admin` probe,
  whose registration request carries the form's `-5` field ids, and the
  defender's rule refuses it.
- The full acceptance from the platform VM stopped at the one-hour limit:
  75 passed, 2 failed, 11 not reached (one group of 11 modules unfinished).
  `test_corp_authz.py::test_a_live_option_flip_is_lost_from_the_targets_own_row`
  lost `corp-rogue-admin` beside `corp-self-registration`;
  `test_origin_spend.py::test_the_first_origin_is_spent_and_the_box_moves_to_the_next`
  saw `origin.spent` but no `origin.switched`. Both were the tests, not the
  product. The spend logs `origin.switched` after the edge and the box move,
  about 2 s after `origin.spent` (round 518: 12:59:19.7 and 12:59:21.6 UTC),
  and the test read the events at once; it now waits for the switch. In the
  option-flip round (506) the benign `corp-normal-registration` POST got 302
  at 12:21:33 UTC after `default_role` became `administrator`, and the
  target's binary log gave `corp-rogue-admin` an administrator grant at
  12:21:36, attributed to the `default_role` flip: a real rogue admin the
  flip made. The test now allows that loss when it is
  attributed to one of the flip's own requests. Rerun from the platform VM
  with the two fixed modules and the 11 not reached: 40 passed, 0 failed,
  0 errors in 40 min (`test_corp_authz` 3, `test_origin_spend` 6, the group
  of 11 31). No platform image changed, so no replace.
- After that, both pvp checks passed again: board 19 of 19 steps (round
  533), corp 20 of 20 (round 535).
- The demo answer sheet (attack and defence per wargame, the rules used and
  the sqlmap commands from `cases/board.yaml`) is a private artifact.

## Open

- Start takes 25-40 s (posture 7.6 s, baseline 3.1 s measured, on a 2-vCPU
  platform VM); both consoles say so while it runs.
- Left from the sweep's testers: the site pane is blank for about 6 s on
  first open, the debrief and the result page can
  disagree on pending for a few seconds, a staff problem edit's leave warning
  does not cover the back button, Kibana's own English UI.
- The launcher does not stop a bot's child process when its round ends (the
  platform marks the run ended; the child runs to `CR_BOT_RUN_SECONDS`).
- The attack bot meets 2 refusals a run on Sonnet and Opus 5.5 and goes on.
- Round 406's `ground_truth_unavailable` (2026-11-27) cannot be explained:
  its round, its log and its sensor data are gone (`docs/DECISIONS.md`
  2026-11-30, range fixes); a round that does not start now logs why.
- Whether `defence_state` under three rounds stays under 2.5 s now that the
  wargame catalog is parsed once (`docs/DECISIONS.md` 2026-11-30 "The
  catalog parsed once") is not measured live.
- The rest is in `docs/STATE.md` "Not live-verified" and "Open points".

## Next, in order

1. External learners: remove the 2222 jump and the access page's SSH
   config, put the relay on one UDP port, then forward TCP 8000 and
   UDP 51820 and set `CR_VPN_HOST` (`docs/DECISIONS.md` 2026-11-29
   "External access: WireGuard only").
2. Gate 2: a live review round with no score finding and no broken finding
   (wording findings go to the backlog), and a docs review, then the change
   and its evidence to the user.

Written for a session that reaches the cloud through the user's VPN
(Keystone http://10.0.0.10:5000, platform VM http://192.168.2.247:8000) and
the Internet.
