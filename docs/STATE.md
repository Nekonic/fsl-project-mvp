# State: the build record

This file answers three questions: what was deployed to the cloud and when,
what the product has and which tests prove it, and what is still open.

Other facts live elsewhere, each in one place:

| You want | Read |
|---|---|
| What the cloud runs right now | `docs/state/now.md` |
| Open work, one row per item | `~/.cache/fsl-work/user-orders.md` (documents call a row "user-orders #n") |
| Rules in force and why they were made | `docs/DECISIONS.md` (rules in force at the top) |
| How the product is built | `docs/ARCHITECTURE.md` |
| Problems and their measurements | `docs/TROUBLESHOOTING.md` |
| The design of 2026-11-19 (cited as "spec §n") | `docs/specs/2026-11-19-side-split-design.md` |
| The old product before 2026-11-18 | this file's git history |

## Words used below

- **range**: the four VMs (kali, waf, infra, target) given to one learner, or
  to the two players of a 1:1 round. One range is one OpenStack Heat stack.
- **slot**: a range built in advance and kept ready. "Slot 1" is the first
  one.
- **allocation**: one learner's hold on a slot, from opening a range to
  returning it.
- **round**: one game on a range. Rounds are numbered across the whole
  platform; "round 880" is one game.
- **role image**: the disk image a range VM boots from, such as
  `cr-kali-bake9`. A new image takes effect only after a replace.
- **replace**: `bin/cloud up --replace`. It builds a new platform VM and
  carries the store over. A slot is rebuilt only when its template, role
  images or flavors changed. In the table below it took 12 to 31 minutes.
- **refresh**: `bin/cloud up --refresh`. It moves the platform VM to a new
  commit, pulls that commit's images and recreates its containers. The VM,
  the store and the slots stay.
- **pvp check**: a Playwright script that plays a 1:1 round from sign-in to
  sign-out. "19 of 19 (742)" means all 19 steps passed in round 742.
- **review round**: agents use the product as learners and list defects.
  Up to round 36 one round both found and fixed defects. From round 37 an
  odd-numbered round finds defects and the next even-numbered round fixes
  them. "Round 14 fixes" means the fixes made in review round 14.
- **acceptance**: the tests in `test/` that run against the live cloud.

## Past deploys

One row per deploy, newest first. A few rows hold two or three deploys on
the same day whose results were recorded together.

| Date (UTC+9) | What changed | How deployed | What was checked |
|---|---|---|---|
| 2026-12-07 19:42 | The WAF's audit record leaves out the response body and drops a request body over 32 KiB, so a CRS alert on a large page (WordPress search, 71 KB) fits rsyslog's 64 KiB line and reaches Elasticsearch (user-orders #172). Also since the 15:44 deploy: the consoles lose the right column and the problem text is a memo; the red memo lists missions; a sandbox round has one console for both seats. New role image `cr-waf-bake13`. | Bake on `cr-dev` with `cr-bake`, pool standing (`install.sh` 22.5 min, snapshot 3 min, exit 0); replace 19:19-19:42, exit 0, every slot rebuilt | `bin/facts`: 0 commits not deployed, slots 1-3 w1 and slot 4 w2 free, refill idle, secret owners as expected. Every slot's WAF runs `cr-waf-bake13` (`openstack server list`). On the builder: `nginx -t` passing, `SecAuditLogParts ABCFHJZ`. No round or acceptance run. |
| 2026-12-07 15:44 | Wargames are numbered (`board` is w1, `corp` is w2) and a range serves one site, `w<n>.range.fsl.aps.or.kr`: the WAF has one `default_server`, one upstream and one defence file `server.conf`; apps live in `apps/`; attack cards name apps (user-orders #166). New role images `cr-kali-bake11`, `cr-waf-bake12`, `cr-target-bake6`; pool `w1: 3`, `w2: 1`. | Bake on `cr-dev` with the pool emptied first (`staff_pool_empty`, no allocation open); replace 15:13-15:44, exit 0, every slot rebuilt | `bin/facts`: 0 commits not deployed, slots 1-3 w1 and slot 4 w2 free, secret owners as expected. Slot 1: the WAF's `server_name w1.range.fsl.aps.or.kr` with the target's 8000 as upstream, only `http.conf` and `server.conf` in `/etc/nginx/defence`, `nginx -t` passing; kali's `/etc/hosts` names only `w1.range.fsl.aps.or.kr` (121.134.88.42); board and board-db healthy. Slot 4: `server_name w2.range.fsl.aps.or.kr`, a request with that `Host` answered 200, corp-wp and corp-db healthy. No round or acceptance run; probes not yet recorded again. |
| 2026-12-07 01:35 | The sites are `board.fsl.aps.or.kr` and `corp.fsl.aps.or.kr`, delivered through the slot's cloud-init with no bake (user-orders #163); a probe capture runs tcpdump in immediate mode and answers once tcpdump listens; the probes recorded again under the new names; problems 16, 17, 19, 20, 41 and 43 name the new sites (staff API). | refresh 01:36, then `bin/cloud up` to converge the pool (the template changed, so all four slots were rebuilt, ready 01:49); refresh 02:24 and 02:42 (capture fixes), 03:36 (probes) | `bin/facts`: 0 commits not deployed. Board round 1220: kali resolves no `board.com` and `board.fsl.aps.or.kr` to 121.134.88.42, curl 200; the WAF's `server_name` holds the new names and `nginx -t` passes; in Kibana every customer request has `vhost` `board.fsl.aps.or.kr` and none was refused; the site pane's login POST and a comment went through the new name. Corp round 1222: no `corp.com` in the home and register HTML, registration done within a second. Round 1221: the WireGuard profile up in a network namespace on the dev host, `curl http://board.fsl.aps.or.kr/` answered 200 with the title 커뮤니티 게시판. The first recording wrote 24-byte pcaps for every single-request probe (libpcap buffering); fixed and recorded again, every pcap carries the new Host. Acceptance, all 32 modules (`bin/acceptance --only`, two batches): 97 passed, 0 failed (60 in 50 min, 37 in 31 min). Screenshots in `~/.cache/fsl-work/fix-1207/names-live/`. |
| 2026-12-07 00:22 | Origin, customer and crawler addresses are drawn at random inside each declared block at every round start (user-orders #164), a start pressed again keeps its draw, and kali's default route leaves from the origin it wears so `nmap -sS` reads its replies (log shipping keeps the fixed address). Also the other lane's bot-shell `LogLevel=ERROR` and nginx-notice check. | refresh 22:05 (draw), 23:30 (route source), 00:22 (latest `dev`; a first try at 00:20 met another refresh and left `cr-platform` `Created`, the second brought every container up) | `bin/facts`: 0 commits not deployed. As `r49-newcomer`, board sandbox rounds 1170 (slot 1) and 1171 (slot 2): kali's NIC holds the 30 drawn /32s of its round, every WAF access source is in that round's draw and inside its block, no attacker address repeats between the rounds, round 1170's debrief still names 5.188.10.154. Round 1189: `nmap -sS -p 80 board.com` open from 5.188.10.19 and, after 다음 IP로, from 181.8.0.7; command records still reach Elasticsearch. Acceptance, all 32 modules (`bin/acceptance --only`, two batches): 106 passed, 5 failed; `test_range_isolation` (SYN scan) passed after the route fix, and the three reload checks failed on ssh's known-hosts notice and nginx's own notices, fixed on `dev` by the other lane and 9 of 9 passed on the 00:22 deploy. Screenshots in `~/.cache/fsl-work/fix-1206/random-live/`. |
| 2026-12-06 23:29 | The reload wrappers on the WAF (`nginx`) and the infra (`suricatasc`) no longer wait for or print the platform's word on normal requests. New role images `cr-waf-bake11` and `cr-infra-bake9`. | Bake on `cr-dev` with `cr-bake`, pool standing (infra `install.sh` 3.5 min, snapshot 3 min; WAF `install.sh` 24.5 min, snapshot 5 min; both exit 0), then replace after another lane's acceptance run ended, exit 0, 24 min | `bin/verify --changed` green before the push. `bin/facts` after the replace: slots 2 to 4 free with refill idle, slot 1 held by allocation 1138 opened at the end of the replace (still on `cr-waf-bake10` and `cr-infra-bake8`, rebuilt when it closes), the four secret files owned by uid 10001, CI `tests` passed; slots 2 to 4 boot `cr-waf-bake11` and `cr-infra-bake9` (`openstack server show`). Not yet checked in a round. |
| 2026-12-06 20:31 | Round seats in the lobby are picked from the approved account list with 비워 두기 kept, a learner's one human seat in a bot round shows their own name, the staff problem list drops its id numbers, the problem editor drops its separate check button, and the bot run limit comes from `cloud.yaml` (5). | refresh, 101 s | `bin/facts`: 0 commits on dev not deployed. `CR_BOT_RUNS_MAX` is 5 in `cr-bots` (the only service that reads it). As `r49-newcomer` on range 1119: 1:1 대전 with r49-newcomer attacking and r49-joiner defending made round 1169 showing both names; `r49-joiner` saw it on the home page and opened the blue console after 시작; 기권 led to the result page and the range was returned. 공격 봇 상대 방어 and 방어 봇 상대 공격 show `r49-newcomer` in the human seat. As admin the problem list has no numbers, the editor has no 검사 button, and problems 17, 20 and 43 name the terminal reload commands and hold no 참고 자료. Screenshots in `~/.cache/fsl-work/fix-1206/lobby-live/`. |
| 2026-12-06 18:29 | The WAF role image carries the 12-06 terminal fixes: the analyst's rule folder is writable so `sed -i` works, the reload wrapper refuses links, skips the check only for files that cannot refuse and reads `SecRuleEngine` as ModSecurity does, and CRS rules load by name. New role image `cr-waf-bake10`. | Bake on `cr-dev` with `cr-bake`, pool standing (`install.sh` 21.5 min, snapshot 3 min, exit 0), then replace, exit 0, 25.6 min | `bin/facts` after the replace: slots 1 to 4 free with refill idle, the four secret files owned by uid 10001, CI `tests` passed; the VM runs the dev of 18:03, two hook-only commits behind `origin/dev`. All four slot WAF VMs boot `cr-waf-bake10`. |
| 2026-12-06 07:42 | Acceptance only: a player's score is compared as a player sees it (no difficulty, no weighted sum), and the command feed test expects the typed line `cr-kali-bake10` records. | refresh, 60 s | All 32 acceptance modules the 12-06 terminal change reaches ran on the platform VM on the 06:14 deploy (`bin/acceptance --only`, two batches, 21:25-22:38 UTC): every test passed except four that were stale (`test_bot_rounds` two, `test_operator_log`, `test_pvp`); after this fix those three modules passed, 6 of 6. |
| 2026-12-06 06:14 | The analyst account owns its home on the infra role: on `cr-infra-bake7` `/home/analyst` belonged to another uid, so the IDS terminal could not write a capture. New role image `cr-infra-bake8`. | Bake on `cr-dev` with `cr-bake` (`install.sh` 4 min, snapshot 3 min, exit 0), then replace, exit 0, 24.5 min | `bin/verify --changed` green before the push; CI `tests` passed. `bin/facts` after the replace: the VM runs `origin/dev`, 0 commits not deployed, slots 1 to 4 free, the four secret files owned by uid 10001; slot 1 boots `cr-infra-bake8`. Round 1096: a capture with `sudo tcpdump -w` in the analyst's home, `sudo suricata -r` on it, the reload and the new rule's alert in Kibana. |
| 2026-12-06 05:22 | Rules change only in the terminal: the console's rule panes, rule tests and rule API calls go; a WAF reload that can block is checked against the normal requests, an IDS reload only warns. Also since the 12-05 10:56 deploy: a sandbox 1:1 round one learner plays alone, staff delete an account and edit postures at full width, and objective and state marks read as coloured words. New role images `cr-kali-bake10`, `cr-waf-bake9` and `cr-infra-bake7` carry the reload wrappers' check and warning, rsyslog without folding of repeated lines, the WAF access line's millisecond time and the command record's typed line. | Pool emptied (no allocation open), three bakes at once (kali `install.sh` 37.5 min, snapshot 10 min; WAF 22.5 and 3 min; infra 3 and 2.5 min; all exit 0), then replace, exit 0, 31.7 min (new platform VM ready after 12.5 min, the pool's four slots rebuilt on the new images in the rest) | CI `tests` and `images` passed on the commit. `bin/facts` after the replace: the VM runs `origin/dev`, 0 commits not deployed, slots 1 to 4 free with refill idle, the four secret files owned by uid 10001. Slot 1's four VMs boot `cr-kali-bake10`, `cr-waf-bake9`, `cr-infra-bake7` and `cr-target-bake5`. |
| 2026-12-05 10:56 | Review round 56 fixes (findings of round 55). The start counts up from the button press on both seats. A range whose objective fell offers no new round, and says why. The IDS test uses the sensor's rule file as the terminal left it. The terminal holds keystrokes until the shell prompts. Kibana and the site pane count their wait from the first moment. Debrief action rows keep the IP on its own line. A returned range's console keeps no live controls. Each alert is tied to one sent request, so the debrief rows and the rule tests count requests from that one link; the rule tests show deny results and why a request was not replayed. The round read lets either player see `starting_since`. | refresh | `bin/verify --changed` green before the push; CI `tests` passed. Review round 57 runs on this deploy; its first screenshots are from 10:58. |
| 2026-12-05 04:11 | Review round 54 fixes (findings of round 53). Requests that drew alerts are counted once. WAF alert cards count by audit entry. Late IDS alerts sit with the action that caused them. The IDS test names its tool runs once, with a reason. Action rows keep the deny cell. Waits count their seconds. The IP card fits its content. | refresh | `bin/verify --changed` green. Review round 55 ran on this deploy (rounds 1071 to 1079). |
| 2026-12-05 02:47 | Review round 52 fixes (findings of round 51). The WAF and IDS consoles drop the "version applied" sentence. The WAF console waits for the new version before it says a file differs. The debrief shows a counted mistake on its failed rule-test row. Loot reads a table header as a header and refuses a table without username and hash columns. Sign-up keeps its button off until Turnstile gives a token. The terminal counts its seconds while it connects. Rule-test summaries count the groups their tables show. | refresh | `bin/verify --changed` green. Review round 53 ran on this deploy (rounds 1065 to 1070). |
| 2026-12-05 01:32 | Review round 50 fixes (findings of round 49). Code text has no ligatures, so `->` stays two characters. The IDS test shows its counter from the press. The debrief lists at most 20 requests per row. Refused loot reads the same in the loot pane and the debrief. The WAF editor stays in place, read-only, while the applied version is read again. A 1:1 round with an empty seat names the seat it waits for. Returning a range answers once the range is closed. The rsyslog change in the role files (no folding of repeated lines) waits for the next replace. | refresh | `bin/verify --changed` green. Review round 51 ran on this deploy (rounds 1060 to 1064). |
| 2026-12-04 23:59 | Review round 48 fixes (findings of round 47). The console header counts the start's seconds from the press. Code text uses a bundled JetBrains Mono. The IDS and WAF panes drop sentences that repeat the test result. "Next IP" shows the handover at once. A temporary-password change ends on the same page as a normal one. Debrief rows treat the program inside a command substitution as the tool. Round 1053's deny version gets its own reason, and the loot box empties after every submission. | refresh | `bin/verify --changed` green. Review round 49 ran on this deploy (rounds 1054 to 1059). |
| 2026-12-03 00:26 to 2026-12-04 23:15 | Review rounds 15 to 46 fixes. Also on 2026-12-04: sign-up through Cloudflare Turnstile, the public address https://fsl.aps.or.kr through the main web server's nginx, password change and staff reset. What each fix round changed is in `git log` and in the dated entries of `docs/DECISIONS.md`. | 32 refreshes, one after each fix round (the rule of 2026-12-02 in `docs/DECISIONS.md`); the times are in the platform VM's sudo journal (`docker compose ... up -d`) | Each deploy was checked by the next review round. |
| 2026-12-02 10:17 | Review round 14 fixes. Ended rule panes read the round's own version. Tool lines name the tool and the case. A block in the same second a version goes live counts with that version. The bot keeps its pace and restarts after a refusal. "Next round" keeps both players. A spent range offers to be returned. Return feedback, the pcap note and step labels. | replace, exit 0, 17.5 min | The nine findings checked once in rounds 880 to 884; the same-second block by unit tests only. A step-1 bot round with no refusal and a closing note (880). Acceptance `test_bot_rounds`, `test_apply_after_test`, `test_rule_test_isolation`, `test_tool_cases`: 13 passed on the platform VM. Left open: debriefs made before the deploy keep the old tool lines; the step-1 bot's loot was refused. |
| 2026-12-02 07:15 | Review round 13 fixes: round-start rules, the bot's call file and screen times, re-reading traffic, ended rule panes, the engine refusal, the next-round link, the debrief split at go-live, the points note, the import refusal, counter labels. | replace, exit 0, 16 min | The eleven findings checked once in rounds 864 to 867. Acceptance `test_rule_changes`, `test_apply_after_test`, `test_defence_shell`, `test_rule_test_isolation`: 14 passed on the platform VM. Left open (fixed in round 14): a block in the go-live second counted before it, the defender seat not carried over, two bot refusals of an unknown command. |
| 2026-12-02 04:27 | The site pane passes a response whole up to 4 MiB. The requests API keeps its 256 KiB cut. | replace, exit 0, 17 min | Corp round 857, defence site pane: three theme images decode, the Inter font (326,628 bytes) and both Cardo files load, no font error. Acceptance `test_attacker_box` 2 passed on the platform VM. |
| 2026-12-02 03:15 | Review round 12 fixes: site pane bytes, a settled traffic read, both mistake kinds named, the IDS notice after a failed test, Suricata errors per line, the ending shown on reload, the defence bot told whose traffic it sees. | replace, exit 0, 17 min. The first attempt stopped at once because the new commit's images were not yet published. | The seven findings checked once in rounds 847 to 850. Inter was still cut at 256 KiB (fixed at 04:27). Acceptance `test_pvp`, `test_bot_rounds`, `test_block_everything`: 7 passed. |
| 2026-12-01 19:54 | Slot VMs restart timesyncd after cloud-init and sync their clock to the platform. The bot's closing note survives a folded last turn. `GET ids/rules/` names the last test. An import lands unpublished. IDS, free-action and weight wording. | replace, exit 0, 26 min, every slot rebuilt | All 16 slot VMs in sync with the platform (offsets under 7 ms, 16 `chronyc` clients). Corp `corp-rogue-admin` 탐지 O with its marker (829, 831). The bot's closing note 75 s after a forfeit (830). Pvp checks: board 19 of 19 (828); corp 21 of 21 on the third run (831; the first timed out filling the WAF editor, the second met the corp slot being rebuilt). |
| 2026-12-01 17:40 | A round start reaches its slot through one connection object. Slot VMs skip the login message of the day. A copied action marker no longer hides a request. | replace, exit 0, 26 min | Board 1:1 starts took 14.1, 15.0 and 13.0 s through the API (817 to 819). Pvp checks: board 19 of 19 (821); corp 21 of 21 on the third run (822; same two causes as above). |
| 2026-12-01 15:51 | Everything rebuilt from nothing. Corp's database no longer waits on the disk (`cr-target-bake5`). Daum's crawler added. A round start opens the slot's connections at once. | `bin/cloud down` (exit 0, 2 min 39 s; left only `cr-dev`, the reserved address, the keypairs and the images), then `bin/cloud up --ref dev` (exit 0, 21 min 46 s) | The store restored (601 round records, as before). A corp registration took 0.196 s (800). Daum from 211.249.246.99 (801). Round starts 15.3 to 21.1 s; corp 1:1 18.8 and 18.2 s; board 1:1 31.9 s. Spec §17 measurements (801, 802, 805; table below). Pvp checks: board 19 of 19 (803); corp 21 of 21 on the second run (806; the first, 804, timed out at 30 s filling the WAF editor). |
| 2026-12-01 11:21 | The command record follows forks. A replace makes the new VM before it deletes the old one. `cr-kali-bake9`. | replace, exit 0, 31 min 29 s; platform down 11 min; every slot rebuilt | Round 791: three typed commands, three rows. Round 792 lost a subshell's `id -u` and listed two start-up programs (fixed in the next deploy). Pvp checks: board 19 of 19 (795), corp 21 of 21 (796). |
| 2026-12-01 03:43 | The command record keeps only lines typed at a prompt. Root's shell is bash. `cr-kali-bake8`. | replace, exit 0, 31 min | Round 787: three typed commands, the third as root, three rows. Pvp checks 19 of 19 (788), 21 of 21 (789). |
| 2026-12-01 00:43 | The auditd command record is shipped off kali. Every board bot comes from its operator's published addresses. Censys once a round. `cr-kali-bake7`, `cr-infra-bake6`. | replace, exit 0, 30 min 10 s | A typed command and a stopped auditd appear in the debrief (774, 775). Three board rounds at once, every read under 1.5 s (777 to 779). Acceptance `test_acceptance` 8 of 8, `test_objectives` 3 of 3, `test_pvp` 2 of 2, `test_origin_placement` 1 of 1 after a test fix. Pvp checks 19 of 19, 21 of 21. The debrief listed about 16 start-up rows (fixed at 03:43). |
| 2026-11-30 19:21 | A PostgreSQL advisory lock per round and engine for each WAF or IDS apply. | replace, exit 0, 13 min | Board pvp check 19 of 19 (767). `test_acceptance` 8 of 8 from the platform VM. |
| 2026-11-30 17:39 | Branch `fix-live`: the site pane reads its range once per allocation. Containers run under `init`. Bingbot, Yeti and a Censys banner grab. `cr-infra-bake5`, `cr-kali-bake6`, `cr-waf-bake8`. | replace, exit 0, 21 min | Pvp checks 19 of 19 (746), 21 of 21 (748). Three board rounds read every 2 s for 7 min: `defence_state` 4 of 329 reads over 5 s. Acceptance 14 passed, 2 errors (`stale_version`, the race the 19:21 lock fixes). More in "Closed on 2026-11-30 (evening)". |
| 2026-11-30 16:10 | `dev` back on stack `cr-platform`; `cr-platform2` deleted (`docs/OPENSTACK.md` §5.3). | replace, exit 0, 30 min 34 s; every slot rebuilt | The store restored (29 users, 543 round records). Pvp checks 19 of 19 (742), 20 of 20 (743). Corp's slow first registrations seen (10.4 to 19 s; fixed on 2026-12-01). |
| 2026-11-30 09:22 | Branch `gate2-fix8`: one idle range per learner. The WAF pane waits for its fresh read after 적용. | replace, exit 0, 13 min | `test_pvp` and `test_concurrent_rounds` 5 passed. Pvp checks 20 of 20 (708), 21 of 21 (709). |
| 2026-11-30 05:52 and 06:37 | Review round 7 fixes: a refusal is one the WAF made; no detection mark on a penalty loss; the login-bypass probe is a login that passes CSRF. | two replaces, exit 0, 13 and 12.5 min | Board probes 21 of 21. A Playwright check of both fixes 17 of 17. Pvp checks 19 of 19, 21 of 21. Five acceptance modules passed. |
| 2026-11-30 01:06 | The WAF starts in DetectionOnly. A human defender's three mistakes end the round. New benign cases. Board post 16. `cr-target-bake4`. | three replaces, exit 0, 25, 13.5 and 13 min | Probes: board 21 of 21, corp 10 of 10. Seven acceptance modules: 22 passed, 0 failed. Pvp checks 19 of 19, 21 of 21. A Playwright check of the mistakes 15 of 15. |
| 2026-11-29 22:45 | `dev` up to the v1.0.0 decision: sign-up from inside with an email; the per-case score removed. | tests only | Acceptance 34 of 34 in 41 min. |
| 2026-11-29 | Branch `gate2-fix6`: review round 6's 10 findings. | replace, exit 0, 14 min | Pvp checks 19 of 19 (643), 21 of 21 (644). Six acceptance modules: 22 passed. A Playwright check of the fixes 10 of 10. |
| 2026-11-29 16:19 | Branch `gate2-fix5`: review round 5's 8 fixes. `cr-waf-bake7` (CRS's 403 goes on to the defence's `deny`). | replace, exit 0, 23 min | Pvp checks 19 of 19, 21 of 21. Five acceptance modules: 17 passed, 2 failed on a stale test assertion; then `test_origin_spend` 6 of 6. |
| 2026-11-29 | Branch `gate2-fix3`: review round 3's 7 findings. | two replaces, exit 0, 12 and 14 min | Pvp checks 19 of 19 (584), 21 of 21 (585). Four acceptance modules: 15 passed in 11 min. A Playwright check 11 of 11. |
| 2026-11-29 | Branch `gate2-fix2`: review round 2's 16 findings. | replace, exit 0, 14 min | Pvp checks 19 of 19 (562), 21 of 21 (578). Five acceptance modules: 20 passed, 0 failed. |
| 2026-11-29, just after midnight | Branch `guardrails` (six checks and the `commit-msg` hook). Branch `one-port`: the site pane at `/site/` on port 8000 under `script-src 'none'`. | replace, exit 0, 14 min | Pvp checks 19 of 19 (542), 21 of 21 (543, a registration through the pane). `test_front_door` and `test_range_isolation`: 13 passed. |
| 2026-11-28 night | Branch `accept-fix`: tests only. | no deploy | `test_corp_authz`, `test_origin_spend` and the 11 modules the full run had not reached: 40 passed, 0 failed in 40 min. Pvp checks passed (533, 535). |
| 2026-11-28 evening | Branch `sweep-fix`: role files under `deploy/roles/`, `cases/` in place of `redteam/`, names that say what they hold. `cr-kali-bake5`, `cr-waf-bake6`, `cr-infra-bake3`. | replace, exit 0, 30 min | Pvp checks passed every step; both rounds 15 min. The full acceptance stopped at the one-hour limit: 75 passed, 2 failed, 11 not reached. |
| 2026-11-28 afternoon | Times in UTC+9, English terms in English, the 1:1 limit 15 min. | replace, exit 0, 16 min | Pvp checks passed every step. |
| 2026-11-28 morning | Branch `pvp-demo-fix`: the Kali terminal no longer reloads; log reads off the request thread; corp's registration field ids; the IDS starting rules per wargame. | replace, exit 0, 14 min | Pvp checks passed every step (489, 490). |
| 2026-11-27 night | Branch `ui-sweep`: the Korean wording pass; sign-out fixed. | two replaces, exit 0 | Three Playwright sweeps of every route and button (400, 351 and 328 actions); the last found no defect. |
| 2026-11-27 evening | Branch `demo`: no rounds of bots against bots, a 1:1 round without a problem, a 1:1 limit of 30 min. | four replaces, 12 min 22 s to 13 min 38 s (the first stopped at training migration 0003, `docs/TROUBLESHOOTING.md`) | A two-person 1:1 rehearsal passed every step. `bin/verify --changed --live` stopped at the one-hour limit: 54 passed, 0 failed. |
| 2026-11-27 afternoon | Branch `slot-fix`: alerts indexed late are read; the defence watch ends with its round. | replace, exit 0 | Full acceptance 101 passed in 1 h 38 min. |
| 2026-11-27 morning | Branch `review2`: the second live review round's fixes. | replace, exit 0, 12 min 45 s | Full acceptance 87 passed, 3 failed, 11 errors, all on board slots and one IDS apply check; those six modules alone 20 of 20. The first 1:1 round (372) the same day. |
| 2026-11-26 evening | Branch `review-fix`: the first live review round's fixes. | replace, exit 0, 13 min 43 s | Full acceptance 101 of 101 in 1 h 36 min. |
| 2026-11-26 | Branch `bundle-1126`: the bot polls the rule test; the rule test runs as one curl over one SSH call. | replace | Round 309 (all three objectives lost, detection O, response O); 310 and 311 at once. Full acceptance 101 of 101. |
| 2026-11-26 morning | Branch `defence-watch`: the defence bot stays in the round. | replace, exit 0, 14 min | Rounds 277 and 278: both defence runs lasted the round, but the rule test ran past Claude Code's 120 s Bash limit, so nothing was applied. Acceptance 101 of 101. |
| 2026-11-25 evening | Branch `waf5`: CRS rule 920350 removed (`cr-waf-bake5`). | replace, exit 0, 22 min | Round 245 with no 920350 alert. Acceptance 101 of 101. The attack bot stopped by the model's safeguards in 4 of 4 runs. |
| 2026-11-25 | Branch `integrate`: the PostgreSQL store; the access page's target address. | replace, exit 0, 25 min | The SQLite store loaded with every row count equal. Acceptance 101 of 101. |
| 2026-11-25 | Branch `bot-rounds`: Player vs AI rounds; learner access by WireGuard. | two replaces | Rounds 174 to 180 through the tunnel and against bots. From the tunnel only the round's WAF front and kali answered (UDP not checked). Acceptance 101 passed in 5,885 s. |
| 2026-11-24 | Branch `restructure` on stack `cr-platform2`; `cr-kali-bake3`. | two replaces, exit 0, 12 min 12 s and 29 min 32 s | Probes: board 18 of 18, corp 7 of 7. Acceptance 99 passed, 2 errors on the 1,800 s slot wait; that module alone 2 of 2. Player vs AI rounds 143 and 144. |
| 2026-11-23 | The first range of `restructure`. | first build | `docs/OPENSTACK.md` §3.7 to §3.10: 39 of 39. Probes: board 18 of 18, corp 7 of 7. Acceptance 101 passed, 0 failed. |

## What the product has, and the tests that prove it

The product was rebuilt from scratch on 2026-11-19 (no code kept), then split
into five units on 2026-11-21. Since then every change is a branch merged
into `dev`. How each part works is in `docs/ARCHITECTURE.md`; why it works
that way is in `docs/DECISIONS.md`. Test paths are under `platform/tests/`
unless they start with another folder.

| Part | What it does | Proof |
|---|---|---|
| Five units | `users/`, `sandbox/` (every file that talks to an outside system), `telemetry/`, `training/`, `scoring/`, plus the shared `cr/`, `domain/` and `testing/`. | `seams/test_imports.py`, `seams/test_isolation_seams.py` |
| Round reads | Each round's logs are read on its API requests and by the `refill` service, so a round nobody looks at still ends on time. A read runs in the background when `CR_READ_IN_BACKGROUND=1` (set in `compose.yaml`). | `training/round/test_catch_up_and_score.py`, `test_lifecycle.py`, `test_read_behind.py` |
| Lost IPs | There are no hit points. An attacker IP is spent when the WAF error log shows an nginx `deny` or a `limit_req` for it. | `training/attack/test_origin_loss.py`, `domain/test_traffic.py`, `telemetry/test_refusals.py` |
| WAF as files | The defender edits six WAF files. Console and terminal changes go through one flow: read, check, test, write, reload, record. | `seams/test_crs.py`, `seams/test_crs_scratch.py`, `training/defence/`, `test_analyst.py`, `test_roles.py` |
| IDS on the sensor | The defender edits Suricata rules in a terminal on the infra VM as the `analyst` account. A reload there is recorded as a new IDS version. | `test_ids_analyst.py`, `training/defence/test_ids_terminal_reload.py`, `training/defence/test_terminal.py`, `training/defence/test_apply.py`, `seams/test_jump.py`, `test_vm_terminal.py` |
| Rule test before apply | A WAF or IDS change goes live only after a rule test that replays every benign case and blocks (WAF) or alerts on (IDS) none of them. Both reload wrappers refuse files that did not pass. | `training/defence/test_required_test.py`, `test_analyst.py` |
| Response proof | Detection and response are marked O or X for each lost objective, by the rules in `CLAUDE.md` "How the score works". | `domain/test_objectives.py`, `training/defence/test_response_proof.py`, `scoring/test_score.py` |
| Late judge | The score is `pending` until the first read `CR_JUDGE_AFTER_SECONDS` after the round ends. | `training/round/test_catch_up_and_score.py` |
| Customers on the infra VM | Benign traffic leaves from the infra VM, never from kali. | `seams/test_customers.py`, `seams/test_stack_plan.py`, `test_roles.py` |
| New board secret each round | Each round sets new board passwords, then takes the snapshot the loot is compared with. | `scoring/test_baseline.py`, `test_board_db_ephemeral.py` |
| No per-case score | The per-case TP, FP, FN, TN score is gone (2026-11-29). | `domain/test_verdicts.py`, `scoring/test_score.py`, `front/` vitest |
| Bots | Bots use the same shell and the same REST API as a human, called by `operationId` through `bots/rest.py`. | `test_bots.py`; the acceptance suite |
| Player vs AI rounds | Three difficulty steps (`training/content/steps.yaml`), attack cards A1 to A8 drawn at random and shown only in the debrief, one WireGuard profile per account. | the unit tests of spec §17, `front/` vitest and build |
| Lessons | None. `training/lessons/` is an empty package. | `front/` build |

## Spec §17 risks, measured on 2026-12-01

Rounds 801, 802 and 805 on one board slot; 813 to 816 on all four slots
(user-orders #64). Item 8 was not measured.

| Risk | How it was measured | Result |
|---|---|---|
| 1. Offline IDS test vs the live sensor | Five single-request cases fired live, then the rule test of the live rules on the same cases. | The same Suricata sids in 5 of 5 (`9000001` twice, `9000003`, `9000004`, none for the login bypass). |
| 2. `suricata -T` error lines | A bad rule at line 15, at line 3, and two at 15 and 16. | Each error reported at its own line. Suricata's two summary lines carry no line. |
| 3. Scratch CRS vs the live CRS | The same five cases, live alerts against the WAF rule test. | The same CRS rule ids in 5 of 5; neither blocked (the problem's WAF only detects). Response-phase rules not exercised. |
| 4. A recorded sqlmap run as an IDS preview | `board-sqli-orderby-sqlmap` live, then its recording in the IDS rule test. | The same sids (`9000001` 2,094 live and 2,085 offline; `9000003` 1 and 1; `9000004` 1 and 1). |
| 5. Log loss on the UDP hop | One sqlmap run (181.6 s, 2,216 requests). | 2,216 lines in the WAF `access.json`, 2,216 access documents and 2,216 ModSecurity documents in Elasticsearch. None lost. |
| 6. Delay before an IP shows as spent | An nginx `deny` of the first IP, then one `curl` from kali. | The API showed the IP spent 9.3 s after the `curl`. |
| 7. Forged markers and customer addresses from root on kali | Round 813: a root `curl` from the second IP carrying the marker of a case fired from the first; a `curl --interface` from a customer address. | The forged marker hid the request and its alerts. Fixed: a marked request stays the attacker's unless its action was sent from the same address. A customer address cannot be used: kali sent it from its current IP, and with that bypassed the connection timed out and reached no log. |
| 9. Free actions attributed by time window | Round 815 (corp): `sqlmap` and `nikto` at once from one IP. | 6,734 alerts counted and 6,734 distinct alerts listed: an alert in the overlap counts once. |
| 10. Background reads under four sqlmap runs | Rounds 813 to 816 at once, four reads every 2 s per round for 240 s. | Medians 0.27 to 0.49 s, slowest 2.45 s, 9 of 940 reads over 1.5 s, none over 5 s. |
| 11. The front end's first build and the page fallback under sign-in rate limits | `docker build --no-cache --pull`; eight sign-ins at once; paths that do not exist. | The build passed in 273 s. Sign-ins past the limit got 429 with the JSON `too_many`. `/rounds/123` gave `index.html`, `/api/no-such-thing/` a JSON 404, `/assets/no-such.js` a 404. |

## Not live-verified

- Learners reaching kali over UDP (WireGuard) from outside the range: user-orders #27. The user, 2026-11-29: "그건 다음에 완성되고 외부학습자 공개할거고".
- The 2026-11-22 board attack paths, ordinary users posting at random, and five attacker IPs per attacker (T06): user-orders #44. The user, 2026-11-30: "그냥 T6 좀 나중에 하자 야".

## Next steps, in order

Moving a version to `main` follows the `release` skill (user-orders #28).
After that:

1. **Open the platform to outside learners**, user-orders #27. The user, 2026-11-29: "그건 다음에 완성되고 외부학습자 공개할거고".

## Open points

- The attack bot and the model's safeguards: user-orders #47. The user, 2026-11-25, on the refusals: "거절당하면 어쩔수없고 그래도 같은 opus인데".
- Operating-system foothold, privilege escalation and persistence as attack paths: user-orders #73. The user, 2026-12-01: "3은 나중에" (after v1.0.0).

## Decisions left for a person

- What the lessons and rounds teach: user-orders #53. The user, 2026-11-30: "그냥 레슨 나중에 하자".

## Known gaps

- Round 406 ended with `ground_truth_unavailable` and the cause is unknown: user-orders #70.

## Closed on 2026-12-01

| Item | What was wrong | Fix or ruling | Live check |
|---|---|---|---|
| #71 slow 1:1 start | A board 1:1 start took 31.9 s (803). Five fresh slot connections each read Nova's server list (about 2 s each), and a slot VM's first SSH login waited up to 11 s on `landscape-sysinfo`. | The start uses the allocation's one connection; every node's cloud-init drops `pam_motd` from sshd's PAM stack. | Three board 1:1 starts: 14.1, 15.0, 13.0 s (817 to 819). |
| #64 forged marker | A request carrying another IP's action marker vanished from `free_actions` with its alerts (813). | See §17 item 7 above. | |
| #60 `bin/cloud down` | Not yet run on the OpenStack range. | | Exit 0 in 2 min 39 s; left only `cr-dev`, the reserved floating IP, the keypairs, the `cr-bake` group and the images (`docs/OPENSTACK.md` §5.2). The `up` after it restored 601 round records and 33 users. |
| #59 slow corp registration | Corp registrations took 9 to 19 s on database commits. | `cr-target-bake5`. | `POST /register/` 0.196 s by the WAF log (800); the objective fell and was tied to the action's marker. |
| #61 Daum's crawler | Missing from board traffic. | Added. | `GET /robots.txt` from 211.249.246.99, inside Kakao's published 211.249.246.98/31 (801). |
| #65 slot clocks | No slot had ever synced its clock: timesyncd started before cloud-init wrote its settings. | Fixed (`docs/DECISIONS.md` 2026-12-01 "Slot VMs sync to the platform clock"). | All 16 slot VMs in sync. |
| #62, #66, #67, #69 | Not defects. Acceptance checks that read Elasticsearch are test exceptions listed in `CLAUDE.md`. The platform holds every slot VM's management key because it sets up, reads and resets slots. ModSecurity's `Detection.raw` is a summary; the full audit record is in Elasticsearch. Kibana's English menus: the user, 2026-11-30, "현업에서 키바나 메뉴가 영어라고 따지는사람이 누가있냐". | | |
| #68 learner can stop the command record | Not a defect: the record is for the debrief only; objectives are judged from the target's data and the submitted loot. The user, 2026-12-01: "애초에 그냥 기록 용도고 공격자가 굳이 그걸 할 이유도 없고 이미 서버에서 다 받고 증명은 덤프된거 제출인데". | | |
| #72 ui-sweep leftovers | The debrief and the result page read the judged flag at different times. | They read the same flag at the same time. The site pane's first open was fixed on 2026-11-30 (1.4 s, 767). The browser back button already asks before leaving unsaved problem edits (`docs/DECISIONS.md` 2026-12-01). | |
| #63 GeoLite and Cloudflare Radar licences | | The user, 2026-12-01: "이거 애초에 상업 목적으로 하는거 아니야 … 서비스할게 아닌 오픈소스잖아". The project keeps CC BY-NC and the GeoLite terms (attribution, weekly update). | |
| Command record: start-up rows | The debrief listed a login shell's start-up as commands (774: 1 typed `curl` among 19 rows) and nothing typed in a root shell after `sudo -i`. | Each bash marks its prompt and each typed line for auditd; only a line typed at a prompt is a row, root's included (`cr-kali-bake8`). | Round 787: three commands, the third as root, three rows. |
| Command record: subshells | A subshell, `bash -c`, an ssh command line and a shell that does not mark were not rows. | The record follows forks up to the marking shell; the prompt variables are read-only; a session without marks shows `commands.unmarked` (`cr-kali-bake9`). | Round 791: three rows for three commands. Round 792: `bash -c 'id -u'`, the ssh command line and commands after an attempt to clear the prompt variables are rows; a subshell's `id -u` was not, and two start-up programs were. |
| Command record: previous boot | Round 792's read reached into the previous boot of slot 1's kali, whose reused session numbers and pids mixed with the new boot's. | A process is now a boot, a session and a pid; each read decides programs up to now − 15 s from every record received so far. | Round 797: three typed commands, three rows; `( id -u )`, `bash -c 'id -u'`, `zsh` and `exec sh` with what ran in them; no start-up rows. |

Every fix above has its dated entry in `docs/DECISIONS.md`.

## Closed on 2026-11-30

Items done on `dev` or found not to be defects:

| Item | Where it shows |
|---|---|
| A live review round with no score or broken finding, and a docs review | Steps of the `release` skill (`final-check`, `docs-review`), not backlog. |
| `bin/cloud up --replace` under the stack name `cr-platform` | Ran on 2026-11-30; `cr-platform` CREATE_COMPLETE at 15:39 UTC+9, no `cr-platform2`. |
| The defence bot ending its run when nothing alerted | Fixed on `defence-watch`; both runs lasted the round (277, 278). |
| The acceptance wait for a free slot | `bin/acceptance` starts a group only when a slot is free; `ROOM_WAIT` is 3600 s (`test/plays.py`); the final check of 2026-11-30 (98 passed) had no setup error. |
| The bot inheriting the repository | The launcher runs it from an empty directory in safe mode; every file read the bots tried on 2026-11-25 was denied. |
| The platform under several rounds (`database is locked`, slow reads) | The store is PostgreSQL and the WAF and sensor are reached outside the write transaction; three bot rounds at once ran on 2026-11-26. |
| A past round's free actions kept only in Elasticsearch | A judged round keeps its IPs' requests in the store (`KeptRequests`, `platform/telemetry/models.py`). |
| Review rounds 7 and 8 wording | Fixed on `dev`. |
| No route serving the probe recordings | `GET /api/staff/wargames/<id>/probes/`, which `bin/record-probes` downloads from; re-recording a changed case is `docs/OPENSTACK.md` §3.7. |
| Where the staff range views and the score view live | The design, in `docs/ARCHITECTURE.md` "점수". |
| The comment scan reading code only | The rule in `CLAUDE.md` "Gotchas": YAML data and config files may carry comments. |
| The jump host's key and the OpenStack host keys lost on a rebuild | `bin/platform-rebuild` carries `/data/jump/ssh_host_ed25519_key` and `/data/ssh/known_hosts` over; checked in the `fix-live` replace. |
| Kali's command record (`cr-kali-bake7`, `cr-infra-bake6`; store backup `store-20261201T001241+0900.pgdump` in `backup-safe`) | A command typed in the web terminal appears as `command.run` in the debrief (774). Stopping auditd on kali at 00:50:34 UTC+9 (775) shows one `commands.stopped` row from 00:50:28, the last heartbeat, to 00:54:00, when it was started again. A command run as root from the platform's own `ubuntu` account is not recorded; one typed as root after the learner's `sudo -i` is. |
| Board bots from their operators' published ranges, Censys once a round | Round 775 (15 min): Googlebot 66.249.64.11 (8 requests), Bingbot 157.55.39.11 (5), Yeti 110.93.150.75 (6), UptimeRobot 3.12.251.153 (3), Censys 162.142.125.10 (1). |
| A platform read over 5 s under three rounds | Rounds 777 to 779 read every 2 s for 5 min: `defence_state` 311 reads, median 0.17 s, max 1.15 s; other reads max 1.43 s; none over 2.5 s. |
| `defence_alerts` answering 503 just after a replace | No `Service Unavailable` in the platform's log through every round of these checks. |
| `cr-geoip.timer` on the platform VM | Listed, next run Mon 2026-12-07 03:22 UTC. |
| Acceptance from the platform VM | `test_acceptance` 8 of 8, `test_objectives` 3 of 3, `test_pvp` 2 of 2, `test_origin_placement` 1 of 1 after a test fix (`next()` on the host list of UptimeRobot's /32). Pvp checks board 19 of 19 (774), corp 21 of 21 (776). |

## Closed on 2026-11-30 (evening, branch `fix-live`)

Checked after the replaces at 17:39 and 19:21:

| Item | Live check |
|---|---|
| The site pane's slow first open | The time went to reading the slot's stack from OpenStack on every request (`docs/DECISIONS.md` 2026-11-30 "The site pane reads its range once per allocation"). Before: first open 1.5 s, requests 1.0 to 2.4 s. After: first open 0.9 s, requests 0.4 to 0.7 s (746); with `test_acceptance` running beside it, 1.5 s and 0.7 to 1.4 s (767). |
| Host keys across a replace | A `known_hosts` saved before the replace still reached the jump host on port 2222 (same ED25519 fingerprint). The platform's `/data/ssh/known_hosts` carried over (44 lines before, 60 after the new slots). |
| A fresh corp slot's case | The first round on a fresh corp slot (745) fired `corp-rogue-admin`: 202 after 3.2 s, the objective lost and tied to the action's marker. |
| Bingbot and Naver Yeti | In rounds 747, 749 and 750 each fetched `/robots.txt` (404) before its first post, from addresses in `crawler_addresses`. |
| The defender's IDS mistakes | In a 1:1 board round (751) an IDS rule that alerts on every request, tested from the IDS pane, counted one mistake ("남은 기회 2/3", the benign cases named). With an AI defender (756) the same test was refused, no mistake counted. Both debriefs show "IDS 룰 테스트 실패". |
| Leftover ssh processes | The containers run under `docker-init`; no ssh zombie after the checks (31 before, most of them ssh). Three remain whose parent is `entrypoint.sh` itself; harmless, left as they are. |
| A WAF apply racing the `refill` reader | Found by `test_acceptance` (759, `stale_version`). Fixed by a PostgreSQL advisory lock per round and engine. After the 19:21 replace: pvp check 19 of 19 (767), `test_acceptance` 8 of 8. |

## Tried and thrown away

| What | When | Why |
|---|---|---|
| The scenario engine, triage and debrief | removed 2026-11-19 | One kind of play remains: the live round. |
| The side-split lessons | removed 2026-11-21 | Same reason. |
| The periodic tick, hit points, the WAF JSON tuning and drift check, the generated client | removed 2026-11-21 (`docs/DECISIONS.md`) | Replaced by the restructure. |
| The ratchet (`metrics.json`, `bin/measure`) | removed 2026-11-19 | Time, effort and dependency counts are not criteria. |
| Replacing Django entirely | built, measured, dropped | It cost more lines than it saved. |
| Elasticsearch as the only store | 2026-09-22, before any code | Both event clocks are `keyword`, and the read clock leads ModSecurity's by 2.5 s median, 7.9 s p90, so 64% of WAF alerts would miss their 2 s window. |
| Asserting that no alert in a red team window is unmarked | | False: a window reaches a minute either side, so it holds whatever used the range just before. |
| Feeding window correlation the scorer's address | | It would measure the scorer instead of the defence. |
