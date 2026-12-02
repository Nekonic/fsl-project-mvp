# State

The build record. What the cloud runs now and what was checked on it is
`docs/state/now.md`; open work, each item once, is the order list
`~/.cache/fsl-work/user-orders.md` (each backlog line below names its row as
"user-orders #n"); rulings are in `docs/DECISIONS.md`, the rules in force at
its top; problems and their measurements in `docs/TROUBLESHOOTING.md`; the
current design in `docs/ARCHITECTURE.md`, and the historical 2026-11-19 design
in `docs/specs/2026-11-19-side-split-design.md` (the spec, cited below by
section). The record of the old tree (`platform/api/`, the console
templates, the scenario course) up to 2026-11-18 is in this file's git
history.

The product was rebuilt as a side split on 2026-11-19 (no code kept or
migrated), then restructured into five units on 2026-11-21; every tree since
is a branch merged into `dev`. `main` holds the old product until gate 2.

## Past deploys

One row per deploy to the cloud, newest first; the one running now is in
`docs/state/now.md`. A replace is `bin/cloud up --replace`; a pvp check is the
Playwright walk of a pvp round from sign-in to sign-out, counted in steps,
with its round number in brackets.

| Date (UTC+9) | What | Result |
|---|---|---|
| 2026-12-02 10:17 | `dev`: review round 14 fixes (ended rule panes read the round's own version, tool lines name tool and case, a block in the go-live second counts with that version, bot pace hold and restart after a refusal, next round keeps both players, a spent range offers its return, return feedback, pcap note and step labels) | replace exit 0, 17.5 min; the nine findings and the go-live block checked once on rounds 880 to 884 (allocations 877, 878), the go-live block by unit tests only; a step 1 bot round with 0 refusals and a closing (880); acceptance `test_bot_rounds`, `test_apply_after_test`, `test_rule_test_isolation`, `test_tool_cases` 13 passed on the platform VM; left: pre-deploy debriefs keep old tool lines, the step 1 bot's loot refused |
| 2026-12-02 07:15 | `dev`: review round 13 fixes (round-start rules, bot call.json and screen times, traffic re-read, ended rule panes, engine refusal, next round link, debrief split at go-live, points note, import refusal, counter labels) | replace exit 0, 16 min; the eleven findings checked once on rounds 864 to 867 (allocation 866); acceptance `test_rule_changes`, `test_apply_after_test`, `test_defence_shell`, `test_rule_test_isolation` 14 passed on the platform VM; left: one block in the go-live second counted before it, defender seat not carried, 2 bot refusals of unknown command |
| 2026-12-02 04:27 | `dev`: the site pane passes a response whole up to 4 MiB (the requests API keeps its 256 KiB cut) | replace exit 0, 17 min; corp round 857, the defence site pane: three theme images decode, Inter `.woff2` 326,628 bytes and both Cardo files loaded, no OTS error; acceptance `test_attacker_box` 2 passed, run on the platform VM in `/opt/cr` with `CR_PLATFORM_URL=http://192.168.2.247:8000` |
| 2026-12-02 03:15 | `dev`: review round 12 fixes (site pane bytes, settled traffic read, both mistake kinds named, IDS notice after a failed test, Suricata errors per line, ending shown on reload, defence bot told whose traffic it is) | replace exit 0, 17 min (the first attempt stopped at once: the images for the new commit were not yet published); the seven findings checked once on rounds 847 to 850; Inter's font still cut at 256 KiB; acceptance `test_pvp`, `test_bot_rounds`, `test_block_everything` 7 passed, `test_attacker_box` not run from the development host |
| 2026-12-01 19:54 | `dev`: slot VMs restart timesyncd after cloud-init and sync to the platform; the bot's closing survives a folded end turn; `GET ids/rules/` names the last test; an import lands unpublished; IDS, free-action and weight wording | replace exit 0, 26 min, every slot built again; all 16 slot VMs synchronized to the platform (offsets under 7 ms, 16 `chronyc` clients); corp `corp-rogue-admin` 탐지 O with its marker (829, 831); bot closing 75 s after the forfeit with turns and cost (830); pvp checks board 19 of 19 (828), corp 21 of 21 on the third run (831; the first timed out filling the WAF editor, the second met the corp slot being rebuilt) |
| 2026-12-01 17:40 | `dev`: a round start reaches its slot through one adapter; slot VMs skip the login motd; a copied action marker no longer hides a request | replace exit 0, 26 min; board pvp starts 14.1, 15.0 and 13.0 s by the API (817 to 819); pvp checks board 19 of 19 (821), corp 21 of 21 on the third run (822; the first timed out filling the WAF editor, the second met the corp slot being rebuilt) |
| 2026-12-01 15:51 | `bin/cloud down`, then `bin/cloud up --ref dev` from nothing; `dev` with corp's database not waiting on the disk (`cr-target-bake5`), Daum's crawler, the slot's connections opened at once at a round start | `down` exit 0, 2 min 39 s, everything but `cr-dev`, the reserved address, the keypairs and the images gone; `up` exit 0, 21 min 46 s, the store restored (601 round records, as before); a corp registration 0.196 s (round 800); Daum from 211.249.246.99 (801); round starts 15.3 to 21.1 s by the API, 18.8 and 18.2 s corp pvp, 31.9 s board pvp; spec §17 measurements (801, 802, 805); pvp checks board 19 of 19 (803), corp 21 of 21 on the second run (806; the first, 804, stopped at a 30 s timeout filling the WAF editor) |
| 2026-12-01 11:21 | `dev`: the command record follows forks; the replace makes the new VM before it deletes the old; `cr-kali-bake9` | replace exit 0, 31 min 29 s, platform down 11 min, every slot built again; round 791 three typed commands as three rows; round 792 lost a subshell's `id -u` and listed two start-up programs (fixed in the next deploy); pvp checks board 19 of 19 (795), corp 21 of 21 (796) |
| 2026-12-01 03:43 | `dev`: the command record kept to lines typed at a prompt, root's shell bash; `cr-kali-bake8` | replace exit 0, 31 min; round 787 three typed commands, the third as root, as three rows; pvp checks 19 of 19 (788), 21 of 21 (789) |
| 2026-12-01 00:43 | `dev`: the auditd command record shipped off kali; every board bot from its operator's published addresses; Censys once a round; `cr-kali-bake7`, `cr-infra-bake6` | replace exit 0, 30 min 10 s; a typed command and a stopped auditd in the debrief (774, 775); three board rounds at once, every read under 1.5 s (777 to 779); `test_acceptance` 8 of 8, `test_objectives` 3 of 3, `test_pvp` 2 of 2, `test_origin_placement` 1 of 1 after a test fix; pvp checks 19 of 19, 21 of 21; the debrief listed about 16 start-up rows (fixed at 03:43) |
| 2026-11-30 17:39, 19:21 | `fix-live`: the site pane reads its range once per allocation, containers under `init`, Bingbot, Yeti and a Censys banner grab, a PostgreSQL advisory lock per WAF or IDS apply; `cr-infra-bake5`, `cr-kali-bake6`, `cr-waf-bake8` | two replaces, exit 0, 21 and 13 min; pvp checks 19 of 19 (746, 767) and 21 of 21 (748); three board rounds read every 2 s for 7 min, `defence_state` 4 of 329 reads over 5 s; acceptance 14 passed and 2 errors (`stale_version`, the race the lock fixes), then `test_acceptance` 8 of 8 |
| 2026-11-30 16:10 | `dev` on stack `cr-platform` again, `cr-platform2` deleted (`docs/OPENSTACK.md` §5.3) | replace exit 0, 30 min 34 s, the store restored (29 users, 543 round records), every slot built again; pvp checks 19 of 19 (742), 20 of 20 (743); B05's slow first registrations seen (10.4 to 19 s) |
| 2026-11-30 09:22 | `gate2-fix8`: one idle range per learner, the WAF pane waits for its fresh read after 적용 | replace exit 0, 13 min; `test_pvp` and `test_concurrent_rounds` 5 passed; pvp checks 20 of 20 (708), 21 of 21 (709) |
| 2026-11-30 05:52, 06:37 | the seventh review round's fixes: a refusal is one the WAF made, no detection mark on a penalty loss, the login-bypass probe a CSRF-passing login | two replaces, exit 0, 13 and 12.5 min; board probes 21 of 21; a Playwright check of both fixes 17 of 17; pvp checks 19 of 19, 21 of 21; five acceptance modules passed |
| 2026-11-30 01:06 | the WAF starts in DetectionOnly, a human defender's three mistakes, new benign cases, board post 16; `cr-target-bake4` | three replaces, exit 0, 25, 13.5 and 13 min; probes board 21 of 21, corp 10 of 10; seven acceptance modules 22 passed, 0 failed; pvp checks 19 of 19, 21 of 21; a Playwright check of the mistakes 15 of 15 |
| 2026-11-29 22:45 | `dev` up to the v1.0.0 decision: sign-up from inside with an email, the per-case score removed | acceptance 34 of 34 in 41 min |
| 2026-11-29 | `gate2-fix6`: the sixth review round's 10 findings | replace exit 0, 14 min; pvp checks 19 of 19 (643), 21 of 21 (644); six acceptance modules 22 passed; a Playwright check of the fixes 10 of 10 |
| 2026-11-29 16:19 | `gate2-fix5`: the fifth review round's 8 fixes; `cr-waf-bake7` (CRS's 403 goes on to the defence's `deny`) | replace exit 0, 23 min; pvp checks 19 of 19, 21 of 21; five acceptance modules 17 passed, 2 failed on a stale test assert, then `test_origin_spend` 6 of 6 |
| 2026-11-29 | `gate2-fix3`: the third review round's 7 findings | two replaces, exit 0, 12 and 14 min; pvp checks 19 of 19 (584), 21 of 21 (585); four acceptance modules 15 passed in 11 min; a Playwright check 11 of 11 |
| 2026-11-29 | `gate2-fix2`: the second review round's 16 findings | replace exit 0, 14 min; pvp checks 19 of 19 (562), 21 of 21 (578); five acceptance modules 20 passed, 0 failed |
| 2026-11-29 just after midnight | `guardrails` (the six checks and the `commit-msg` hook) and `one-port` (the site pane at `/site/` on 8000 under `script-src 'none'`) | replace exit 0, 14 min; pvp checks 19 of 19 (542), 21 of 21 (543, a registration through the pane); `test_front_door` and `test_range_isolation` 13 passed |
| 2026-11-28 night | `accept-fix`, tests only, no replace | `test_corp_authz`, `test_origin_spend` and the 11 modules the full run had not reached, 40 passed, 0 failed in 40 min; pvp checks passed (533, 535) |
| 2026-11-28 evening | `sweep-fix`: role files under `deploy/roles/`, `cases/` in place of `redteam/`, names that say what they hold; `cr-kali-bake5`, `cr-waf-bake6`, `cr-infra-bake3` | replace exit 0, 30 min; pvp checks passed every step, both rounds 15 min; the full acceptance stopped at the one-hour limit, 75 passed, 2 failed, 11 not reached |
| 2026-11-28 afternoon | `dev`: times in UTC+9, English terms in English, the pvp limit 15 min | replace exit 0, 16 min; pvp checks passed every step |
| 2026-11-28 morning | `pvp-demo-fix`: the Kali terminal no longer reloads, log reads off the request thread, corp's registration field ids, the IDS starting rules per wargame | replace exit 0, 14 min; pvp checks passed every step (489, 490) |
| 2026-11-27 night | `ui-sweep`: the Korean wording pass, sign-out fixed | two replaces, exit 0; three Playwright sweeps of every route and button, 400, 351 and 328 actions, the last with no defect |
| 2026-11-27 evening | `demo`: no rounds of bots against bots, a pvp round without a problem, a pvp limit of 30 min | four replaces (12 min 22 s to 13 min 38 s; the first stopped at training 0003, `docs/TROUBLESHOOTING.md`); a two-person pvp rehearsal passed every step; `bin/verify --changed --live` stopped at the one-hour limit, 54 passed, 0 failed |
| 2026-11-27 afternoon | `slot-fix`: late-indexed alerts read, the defence watch ends with its round | replace exit 0; the full acceptance 101 passed in 1 h 38 min |
| 2026-11-27 morning | `review2`: the second live review round's fixes | replace exit 0, 12 min 45 s; the full acceptance 87 passed, 3 failed, 11 errors, all on board slots and one IDS apply check; those six modules alone 20 of 20; the first pvp round (372) the same day |
| 2026-11-26 evening | `review-fix`: the first live review round's fixes | replace exit 0, 13 min 43 s; the full acceptance 101 of 101 in 1 h 36 min |
| 2026-11-26 | `bundle-1126`: the bot polls the rule test, the rule test in one curl over one SSH call | replace; rounds 309 (all three objectives lost, detection O, response O), 310 and 311 at once; the full acceptance 101 of 101 |
| 2026-11-26 morning | `defence-watch`: the defence bot stays in the round | replace exit 0, 14 min; rounds 277 and 278, both defence runs lasted the round, but the rule test ran past Claude Code's 120 s Bash limit, so nothing was applied; acceptance 101 of 101 |
| 2026-11-25 evening | `waf5`: CRS 920350 removed (`cr-waf-bake5`) | replace exit 0, 22 min; round 245 with no 920350 alert; acceptance 101 of 101; the attack bot stopped by its safeguards in 4 of 4 runs |
| 2026-11-25 | `integrate`: the PostgreSQL store, the access page's target address | replace exit 0, 25 min; the SQLite store loaded with every row count equal; acceptance 101 of 101 |
| 2026-11-25 | `bot-rounds`: Player vs AI rounds, learner access by WireGuard | two replaces; rounds 174 to 180 through the tunnel and against bots; from the tunnel only the round's WAF front and kali answered (UDP not checked); acceptance 101 passed in 5,885 s |
| 2026-11-24 | `restructure` on stack `cr-platform2`, `cr-kali-bake3` | two replaces, exit 0, 12 min 12 s and 29 min 32 s; probes board 18 of 18, corp 7 of 7; acceptance 99 passed, 2 errors on the 1,800 s slot wait, that module alone 2 of 2; Player vs AI rounds 143 and 144 |
| 2026-11-23 | the first range of `restructure` | `docs/OPENSTACK.md` §3.7 to §3.10 39 of 39; probes board 18 of 18, corp 7 of 7; acceptance 101 passed, 0 failed |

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

- The learner's UDP reach from outside the range, with the external opening: user-orders #27. The user, 2026-11-29: "그건 다음에 완성되고 외부학습자 공개할거고".
- The 2026-11-22 board attack paths, ordinary users posting at random and five attack origins per attacker (T06): user-orders #44. The user, 2026-11-30: "그냥 T6 좀 나중에 하자 야".

## Next steps, in order

Gate 2 and the move to `main` are the `release` skill's steps
(`.claude/skills/release/SKILL.md`, checked by `bin/release-check`; the order
list tracks them as user-orders #28), not backlog items here. Before them, then:

1. **External learners**, user-orders #27. The user, 2026-11-29: "그건 다음에 완성되고 외부학습자 공개할거고".

## Open points

- The attack bot and the model's safeguards: user-orders #47. The user, 2026-11-25, on the refusals: "거절당하면 어쩔수없고 그래도 같은 opus인데".
- An operating-system foothold, privilege escalation and persistence as attack paths: user-orders #73. The user, 2026-12-01: "3은 나중에" (after v1.0.0).

## Decisions left for a person

- What the lessons and rounds teach: user-orders #53. Deferred by the user on 2026-11-30: "그냥 레슨 나중에 하자".

## Open risks (spec §17)

Measured on 2026-12-01 (rounds 801, 802 and 805 on one board slot; 813 to 816 on all four slots), user-orders #64:

| §17 risk | Measured | Result |
|---|---|---|
| 1. Offline IDS vs the live sensor | five single-request cases fired live, then the rule test of the live rules on the same cases | the same Suricata sids for 5 of 5 (`9000001` twice, `9000003`, `9000004`, none for the login bypass) |
| 2. `suricata -T` error lines | a malformed rule at line 15, at line 3, and two at 15 and 16 | each reported at its own line; Suricata's two summary lines carry no line |
| 3. Scratch CRS vs the live CRS | the same five cases, live alerts against the WAF rule test | the same CRS rule ids for 5 of 5 and neither refused (the problem's posture detects only). Response-phase rules and redacted responses not exercised |
| 4. A recorded sqlmap pcap as an IDS preview | `board-sqli-orderby-sqlmap` live, then its recorded run in the IDS rule test | the same sids (`9000001` 2,094 live and 2,085 offline, `9000003` 1 and 1, `9000004` 1 and 1) |
| 5. Log loss on the UDP hop | one sqlmap run (181.6 s, 2,216 requests) | WAF `access.json` 2,216 lines, Elasticsearch 2,216 access documents and 2,216 ModSecurity documents: none lost, with one slot busy |
| 6. Spend lag | an nginx `deny` of the first origin, then one `curl` from kali's terminal | the API showed the origin spent 9.3 s after the `curl` was sent |
| 7. Forged markers and customer addresses on a root box | round 813: a root `curl` on kali from the second origin with the `X-Request-ID` of a case fired from the first; a `curl --interface` from a customer address added to kali, then again with kali's origin SNAT bypassed | the forged marker hid that request and its two alerts from `free_actions` (2 of 3 requests, 4 of 6 alerts shown): fixed, a marked request stays the attacker's unless its action was sent from the same address. A customer address cannot be used: kali's SNAT sent it from the current origin, and with the SNAT bypassed the connection timed out and reached no log |
| 9. Free-action attribution by time window | round 815 (corp): `sqlmap` and `nikto` run at once from one origin | `free_actions` counted 6,734 alerts for that origin and the alert list held 6,734 distinct alerts from it: an alert in the overlap counts once per origin |
| 10. Background reads under four sqlmap runs | rounds 813, 814, 816 (`board-sqli-orderby-sqlmap` each) and 815 (a corp `sqlmap` tool run) at once, four reads every 2 s per round for 240 s | 235 of each read; medians 0.27 to 0.49 s, the slowest 2.45 s, 9 of 940 over 1.5 s, none over 5 s |
| 11. The front end's first build and the SPA fallback around sign-in rate limiting | `docker build --no-cache --pull` of `platform/Dockerfile`; eight sign-in posts at once; SPA, API and asset paths that do not exist | the build passed in 273 s with `/srv/front/index.html`; the sign-ins past the burst got 429 with the JSON `too_many`, not the page; `/rounds/123` gave `index.html`, `/api/no-such-thing/` a JSON 404, `/assets/no-such.js` a 404 |

## Known gaps

- Round 406's `ground_truth_unavailable` is not explained: user-orders #70.

## Closed on 2026-12-01

- A board pvp round start took 31.9 s (#71, round 803). A start timed step by
  step on the platform (rounds 807, 808): five fresh slot adapters each read
  Nova's server list, about 2 s apiece, and a slot VM's first SSH login
  waited up to 11 s on `landscape-sysinfo`, which `pam_motd` runs when its
  one-minute cache is old. The start now reaches the slot through the
  allocation's one adapter, and every node's cloud-init `bootcmd` drops
  `pam_motd` from sshd's PAM stack. After the deploy, three board pvp starts
  through the API took 14.1, 15.0 and 13.0 s (rounds 817 to 819).
- A request stamped with another origin's action marker vanished from
  `free_actions` with its alerts (#64, §17 item 7, round 813): fixed, see
  "Open risks".
- `bin/cloud down` on the OpenStack range (#60): exit 0 in 2 min 39 s with
  no allocation open; it backed up the store and left only `cr-dev`, the
  reserved floating IP, the keypairs, the `cr-bake` group and the images
  (`docs/OPENSTACK.md` §5.2). The `up` after it restored that backup: 601
  round records and 33 users, as before.
- A corp registration was slow on its database commits (#59): on a freshly
  built corp slot (`cr-target-bake5`), round 800, the attack's `POST
  /register/` took 0.196 s by the WAF access log's `request_time` (9 to 19 s
  before); the objective fell and the score tied it to the fired action's
  marker.
- Daum's crawler on the board (#61): round 801's WAF access log holds
  `GET /robots.txt` from 211.249.246.99, in Kakao's published 211.249.246.98/31.
- Not defects, closed in the order list on 2026-11-30: the acceptance
  checks that read Elasticsearch directly (#62) are test exceptions listed
  in `CLAUDE.md`, outside the product and the score; the range keeping the
  platform VM's clock (#65) is the right set-up, a slot has no Internet and
  follows the platform's chrony (`deploy/openstack/platform.yaml`,
  `platform/sandbox/stack_plan.py`), but #65 was reopened on 2026-12-01: no
  slot had ever synced, because timesyncd started before cloud-init wrote its
  drop-in; fixed the same day, all 16 slot VMs synced (`docs/DECISIONS.md`
  2026-12-01 "Slot VMs sync to the platform clock"); the platform holding every slot VM's
  management key (#66) is how it sets up, reads and resets a slot, like any
  configuration management; ModSecurity's `Detection.raw` (#67) is the
  platform's summary, the whole audit record is in Elasticsearch through
  rsyslog; Kibana's English menus (#69): the user, 2026-11-30, "현업에서
  키바나 메뉴가 영어라고 따지는사람이 누가있냐".
- A sudo learner can stop or change the command record (#68): not a defect. The
  command record is for the debrief only; objectives are judged from the
  target's data and the loot submitted. The user, 2026-12-01: "애초에 그냥 기록
  용도고 공격자가 굳이 그걸 할 이유도 없고 이미 서버에서 다 받고 증명은 덤프된거
  제출인데".
- What the ui-sweep testers left (#72): the debrief and the result page now read
  the same judged flag at the same time (on `dev`); the site pane's first open
  was fixed on 2026-11-30 (1.4 s, round 767); the browser back button already
  asks before leaving unsaved problem edits (`docs/DECISIONS.md` 2026-12-01).
- The GeoLite and Cloudflare Radar licences (#63): decided by the user on
  2026-12-01, "이거 애초에 상업 목적으로 하는거 아니야 … 서비스할게 아닌
  오픈소스잖아": a non-commercial training project keeps CC BY-NC and the
  GeoLite terms (attribution, weekly update) as it does now.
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
  and `/data/ssh/known_hosts` over; checked live in the `fix-live` replace
  (below).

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
