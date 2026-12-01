# Now

What the cloud runs and what was checked on it, kept short; this is the one
place for the current state. Open work, each item once, is the order list
`~/.cache/fsl-work/user-orders.md` ("user-orders #n" below). Earlier deploys
are the table "Past deploys" in `docs/STATE.md`; rulings are in
`docs/DECISIONS.md`, the rules in force at its top; problems in
`docs/TROUBLESHOOTING.md`; the current design in `docs/ARCHITECTURE.md`;
detail in `git log`.

Updated: 2026-12-02 (UTC+9, about 08:35).

## What the cloud runs

Since 07:31 UTC+9 on 2026-12-02, `dev` with the review round 13 fixes: a
round starts from its problem's starting rules (the sensor's slot baseline
and stock WAF files when the posture names none), not what the last round on
the range left; the attack bot is told to send every value it writes through
`call.json`, a refused call is resent and its talk is kept off the debrief,
and bot events carry the timeline's UTC+9 `screen_time`; the traffic table
re-reads every 20 s; an ended round's rule panes give no steps; an engine
refusal shows no counters and names `local.rules`; the result page's next
round keeps problem, mode and bot level; a debrief alert line splits where a
version of its engine went live; the objective points note states the rule
once; the staff import refuses JSON that is not one problem. Same role
images as before (`cr-kali-bake9`, `cr-infra-bake6`, `cr-waf-bake8`,
`cr-target-bake5`). `bin/cloud up --replace --ref dev` exit 0 in 16 min after
a store backup
(`~/.cache/fsl-work/backup-safe/store-20261202T071426+0900.pgdump`);
`arm.sh` after. The platform stack is `cr-platform`; the pool is three board
slots and one corp slot.

Settings it runs with:

- One port. The site pane is `/site/<round>/<host>/` on 8000 under
  `Content-Security-Policy: sandbox allow-forms allow-same-origin; script-src 'none'; object-src 'none'; base-uri 'none'`
  (`docs/DECISIONS.md` 2026-11-28 "One port"). The platform's security
  group opens 22, 2222, 8000 and udp 51820-51919; the user forwards 8000,
  2222 and udp 51820-51919. Going down to TCP 8000 and UDP 51820 comes with
  the external opening, user-orders #27.
- The pvp time limit is 15 minutes and the judge waits 30 s, the code
  defaults: the VM sets neither `CR_PVP_TIME_LIMIT_SECONDS` nor
  `CR_JUDGE_AFTER_SECONDS`. Round reads run in the background
  (`CR_READ_IN_BACKGROUND: "1"` in `compose.yaml`).
- Sign-up needs an email and is accepted only from `CR_SIGNUP_FROM`
  internal ranges (`docs/DECISIONS.md` 2026-11-29 "Sign-up only from inside").
- The terminals run with `TZ='<+09>-9'`, so `date` shows `+09`.
- The guardrails (`docs/DECISIONS.md` 2026-11-28 "Six checks" and 2026-11-30
  "Seven more checks"). Each clone turns the hooks on once:
  `git config core.hooksPath .githooks`.

`main` holds the old product until gate 2 (user-orders #28).

## Checked on it

One board allocation (866), rounds 864 to 867, screenshots in
`~/.cache/fsl-work/pvp-check/fixes-r13/`:

1. Round 864 left sid 9000101 in `local.rules`, a `deny` in
   `board.com.conf` and `SecRuleEngine On`; round 865 started at IDS
   version 1 without them, the WAF files stock and `DetectionOnly`, and the
   live files held neither.
2. Round 867, a step 2 attack bot (Sonnet): no permission talk in its notes
   or closing; the launcher still logged 2 refusals (07:57, 08:02).
3. The traffic table read `/defence/traffic/` at 14, 34 and 54 s.
4. Round 867's next round link carried `problem=17&matchup=def_vs_bot&step=2`
   and the form opened with them chosen.
5. Round 866: free `curl` requests across WAF version 2 gave two lines,
   23 alerts with 1 blocked before and 17 with 17 blocked after.
6. The result note reads as one rule.
7. The bot's times (07:50:42, 07:56:47, 08:05:24) are timeline times in
   UTC+9; it wrote 출발지 IP.
8. Ended IDS and WAF panes show only "끝난 라운드라 ...".
9. A broken IDS rule's test names `/var/lib/suricata/rules/local.rules at
   line 15`.
10. A top-level array import shows the new refusal and sends nothing.
11. The counters read "차단한 정상 케이스" and so on.

Acceptance on the platform VM (`--only test_rule_changes,
test_apply_after_test, test_defence_shell, test_rule_test_isolation`): 14
passed in 893 s. `bin/verify --changed` lists every module; the rest wait
for the final check.

Every allocation opened was closed.

Left from this round: the debrief line before a WAF go-live can still count
one block from the go-live's own second (alert times are whole seconds; 1
of 23 in check 5); the next round form leaves the defender seat at 비워 두기;
the bot's two refused calls are not recorded with their command, so their
cause is unknown; one bot note wrote "declared case들".

## Open

Everything open is in the order list. The next two, in order:

1. External learners, user-orders #27.
2. Gate 2, the `release` skill's steps, tracked as user-orders #28: a live
   review round with no score finding and no broken finding, a docs review,
   then the change and its evidence to the user.

Written for a session that reaches the cloud through the user's VPN
(Keystone http://10.0.0.10:5000, platform VM http://192.168.2.247:8000) and
the Internet.
